"""Gaussian steps. Shared between local preview and the Python 2.6+ SSH worker."""
import hashlib
import json
import re


# Fixed Python code sent in a quoted here document. Its only inputs are the
# validated output name, the stage key, atom count and expected negative count.
_CQ_GUARD = r"""
import math
import re
import sys


def fail(reason):
    sys.stdout.write(reason)
    sys.exit(1)


def value(s):
    try:
        v = float(s.replace('D', 'E').replace('d', 'e'))
    except ValueError:
        fail('non-numeric-output')
    if math.isnan(v) or math.isinf(v):
        fail('non-finite-output')
    return v


def linear(points):
    origin = points[0]
    vectors = [[p[i] - origin[i] for i in range(3)] for p in points]
    axis = max(vectors, key=lambda a: sum(x*x for x in a))
    norm = sum(x*x for x in axis)
    if norm < 0.01:
        fail('invalid-geometry')
    for v in vectors:
        proj = sum(a*b for a,b in zip(axis,v)) / norm
        if sum((b - proj*a)**2 for a,b in zip(axis,v)) > 1e-8:
            return False
    return True


path, stage, natoms, imaginary = sys.argv[1:]
n = int(natoms)
freq = []
energy = done = atoms = False
ends = start = headers = border = 0
coords = None
positions = None
for raw in open(path, 'rb'):
    line = raw.decode('ascii','replace').expandtabs().strip()
    if not line:
        continue
    if line.startswith('Entering Gaussian System'):
        start += 1
    if line.startswith('Normal termination of Gaussian'):
        ends += 1
        continue
    if ends or start > 1:
        fail('extra-calculation')
    if re.search(r'Error termination|Optimization stopped|Convergence failure *--|Aborting the run|'
                 r'Number of steps exceeded|Segmentation (?:violation|fault)', line, re.I):
        fail('gaussian-error')
    if line.startswith('Optimization completed'):
        done = True
    match = re.match(r'NAtoms= *([0-9]+)(?: |$)', line)
    if match:
        if int(match.group(1)) != n:
            fail('atom-count-changed')
        atoms = True
    if line.startswith('SCF Done:'):
        m = re.match(r'SCF Done: *[^=]+= *([^ ]+)', line)
        if not m:
            fail('malformed-scf')
        value(m.group(1))
        energy = True
    if stage != 'freq':
        continue
    if line in ('Standard orientation:', 'Input orientation:', 'Z-Matrix orientation:'):
        coord = []
        border = 1
        continue
    if border:
        if line.startswith('-----'):
            border += 1
            if border == 4:
                if len(coord) != n:
                    fail('incomplete-geometry')
                positions = coord
                border = 0
        elif border == 3:
            fields = line.split()
            if (len(fields) not in (5,6) or fields[0] != str(len(coord)+1)
                    or not fields[1].isdigit() or int(fields[1]) == 0 or len(coord) >= n):
                fail('invalid-geometry')
            coord.append([value(v) for v in fields[-3:]])
        continue
    if line.startswith('Harmonic frequencies'):
        headers += 1
        coords = positions
    if re.match(r'Frequencies +--',line):
        if not headers:
            fail('missing-frequency-header')
        nums = re.match(r'Frequencies +-- +(.+)$',line)
        if not nums or not 1 <= len(nums.group(1).split()) <= 3:
            fail('malformed-frequencies')
        freq.extend(value(v) for v in nums.group(1).split())
        if len(freq) > 3*n:
            fail('excess-frequencies')
if ends != 1:
    fail('no-normal-termination')
if not (atoms and energy):
    fail('missing-atoms-or-energy')
detail = 'normal'
if stage == 'opt':
    if not done:
        fail('optimization-not-converged')
    detail = 'converged'
elif stage == 'freq':
    if headers != 1 or (n > 2 and not coords):
        fail('unverified-vibrations')
    expected = 3*n - (5 if n == 2 or linear(coords) else 6)
    if len(freq) != expected:
        fail('modes-%d-expected-%d' % (len(freq),expected))
    if 0 in freq:
        fail('zero-mode')
    count = sum(1 for v in freq if v < 0)
    if count != int(imaginary):
        fail('imaginary-%d-expected-%s' % (count,imaginary))
    detail = 'modes-%d-imaginary-%d' % (len(freq),count)
sys.stdout.write(detail)
"""

_CQ_START = r"""
exec 4> pipeline-status.txt
cq_phase=opt
cq_reason=environment
cq_record(){
  echo "$cq_phase	$1	$(date +%s)	$2" >&4
  echo "[ChemQueue] $cq_phase $1 $2" >&3
}
cq_exit(){
  cq_rc=$?
  if [ "$cq_rc" -ne 0 ]; then
    set +e
    cq_record FAILED "$cq_reason"
    echo >&3
    echo "Error termination: ChemQueue $cq_phase $cq_reason (exit $cq_rc)" >&3
  fi
}
trap cq_exit EXIT
trap 'cq_reason=signal; exit 143' TERM HUP INT
"""

_CQ_RUN = r"""
cq_files(){
  local item digest
  for item in "$@"; do
    [[ -f "$item" && ! -L "$item" && -s "$item" ]] || return 1
    digest="$(sha256sum -b -- "$item")" || return 1
    echo "${digest:0:64}  $item"
  done
}
cq_reason=missing-submission-files
cq_scripts="$(cq_files submit.pbs pipeline-run.sh)"
cq_archive="$cq_scripts"
cq_start(){
  cq_phase=$1
  if [[ "$cq_phase" != opt ]]; then
    if [[ -n "$7" ]]; then cq_record RUNNING reused; else cq_record RUNNING started; fi
    cq_reason=missing-previous-checkpoint
    [[ -f "$6" && ! -L "$6" && -s "$6" ]]
    cq_reason=changed-previous-stage
    [[ -f "$cq_manifest" && ! -L "$cq_manifest" ]]
    [[ "$(cat -- "$cq_manifest")" = "$cq_snapshot" ]]
    [[ "$(cq_files "${cq_previous[@]}")" = "$cq_snapshot" ]]
  fi
  cq_reason=existing-stage-manifest
  cq_manifest="pipeline-$1.sha256"
  [[ ! -e "$cq_manifest" && ! -L "$cq_manifest" ]]
  cq_reason=invalid-input
  [[ "$(cq_files "$2")" = "$5  $2" ]]
}
cq_finish(){
  cq_reason=missing-checkpoint
  [[ -f "$4" && ! -L "$4" && -s "$4" ]]
  cq_reason=validation-failed
  cq_detail="$(cq_check "$3" "$cq_phase")" || {
    cq_reason="${cq_detail:-validation-failed}"
    exit 1
  }
  cq_reason=stage-manifest-failed
  cq_step="$(cq_files "$2" "$3" "$4")"
  [[ "${cq_step:0:64}" = "$5" ]]
  if [[ -n "$7" ]]; then
    cq_reason=changed-reused-files
    [[ "$cq_step" = "$5  $2
$7  $3
$8  $4" ]]
  fi
  cq_previous=(submit.pbs pipeline-run.sh "$2" "$3" "$4")
  cq_archive="$cq_archive
$cq_step"
  cq_snapshot="$cq_scripts
$cq_step"
  if [[ "$cq_phase" = freq && -n "$cq_sp_input" ]]; then
    cq_reason=invalid-sp-input
    [[ "$(cq_files "$cq_sp_input")" = "$cq_sp_hash  $cq_sp_input" ]]
    cq_previous+=("$cq_sp_input")
    cq_snapshot="$cq_snapshot
$cq_sp_hash  $cq_sp_input"
  fi
  cq_reason=stage-manifest-failed
  [[ ! -e "$cq_manifest" && ! -L "$cq_manifest" ]]
  echo "$cq_snapshot" > "$cq_manifest"
  cq_record OK "$cq_detail"
}
cq_reuse(){
  cq_start "$@"
  cq_reason=changed-reused-files
  [[ -f "$3" && ! -L "$3" && -s "$3" && -f "$4" && ! -L "$4" && -s "$4" ]]
  cq_finish "$@"
}
cq_run(){
  cq_start "$@"
  cq_reason=existing-output
  [[ ! -e "$3" && ! -L "$3" && ! -e "$4" && ! -L "$4" ]]
  cq_reason=gaussian-exit
  "$g16_bin" < "$2" > "$3" 2>&1 3>&- 4>&- || {
    cq_rc=$?
    cq_reason="gaussian-exit-$cq_rc"
    exit "$cq_rc"
  }
  cq_finish "$@"
}
"""


def _pipeline_body(params, setup):
    """Rebuild all shell arguments from checked stage keys and local filenames."""
    name = params['name']
    spec = json.loads(params['pipeline'])
    if (not isinstance(spec, dict) or spec.get('target') not in ('min','ts')
            or spec.get('end') not in ('freq','sp')):
        raise ValueError('Invalid pipeline settings')
    expected = ['opt','freq'] + (['sp'] if spec['end']=='sp' else [])
    stages = params.get('stages')
    if not isinstance(stages, list) or len(stages) != len(expected):
        raise ValueError('Invalid pipeline stages')
    blocks = re.split(r'\n(?:[ \t]*\n)+',params['content'].strip())
    if len(blocks) not in (3,4):
        raise ValueError('Invalid optimization input')
    n = len(blocks[2].splitlines()) - 1
    if not 2 <= n < 10000:
        raise ValueError('Invalid atom count')
    imaginary = int(spec['target']=='ts')
    calls = []
    script = 'submit.slurm' if params.get('scheduler')=='slurm' else 'submit.pbs'
    files = [script,'pipeline-run.sh']
    old = ''
    reuse = 'continuation' in params
    if reuse:
        continuation = params['continuation']
        if (spec['end'] != 'sp' or not isinstance(continuation,dict)
                or not isinstance(continuation.get('hashes'),dict)
                or len(continuation['hashes']) != 6):
            raise ValueError('Invalid continuation')
        hashes = continuation['hashes']
    sp_input = sp_hash = ''
    for key,step in zip(expected,stages):
        stem = name+'.'+key
        inp = params['input'] if key=='opt' else stem+'.gjf'
        log = stem+'.log'
        data = step.get('content','')
        chk = step.get('chk','')
        if (step.get('key') != key or step.get('input') != inp or step.get('log') != log
                or step.get('previous') != old or not data or '\x00' in data
                or len(data.encode('utf-8')) > (270336 if key=='opt' else 4096)
                or not re.match(r'^[A-Za-z0-9_][a-zA-Z0-9_+.-]{0,119}\.chk\Z',chk,re.I)
                or (key=='opt' and params['content'] != data)
                or (key!='opt' and chk!=stem+'.chk') or chk in files):
            raise ValueError('Invalid checkpoint handoff')
        for directive,wanted in [('chk',[chk]),('oldchk',[old] if old else [])]:
            found = re.findall(r'^[ \t]*%'+directive+r'[ \t]*=[ \t]*(\S+)[ \t]*$',data,re.M|re.I)
            if found != wanted:
                raise ValueError('Mismatched checkpoint directive')
        digest = hashlib.sha256(data.encode('utf-8')).hexdigest()
        args = "%s %s %s %s %s '%s'" % (key,inp,log,chk,digest,old)
        if key=='sp':
            sp_input,sp_hash = inp,digest
        if reuse and key!='sp':
            if hashes.get(inp)!=digest:
                raise ValueError('Invalid reused stage hashes')
            for f in (log,chk):
                if not re.match(r'^[0-9a-f]{64}\Z',str(hashes.get(f,''))):
                    raise ValueError('Invalid reused stage hashes')
            calls.append('cq_reuse %s %s %s' % (args,hashes[log],hashes[chk]))
        else:
            calls.append('cq_run '+args)
        old = chk
        files.extend([inp,log,chk])
    start = 'cq_record RUNNING ' + ('reused' if reuse else 'setup')
    return ['set -C', 'exec 3> '+name+'.log', _CQ_START.strip(),start] + setup + [
        'cq_reason=core-limit',
        'ulimit -c 0',
        'cq_sp_input='+sp_input,
        'cq_sp_hash='+sp_hash,
        'cq_reason=missing-python',
        'cq_python="$(type -P python3 || type -P python)"',
        'cq_reason=missing-sha256sum',
        'type -P sha256sum >/dev/null',
        'cq_check(){',
        '  "$cq_python" -E -s -S -B - "$1" "$2" %d %d <<\'CHEMQUEUE_CHECK\'' % (n,imaginary),
        _CQ_GUARD.strip(),
        'CHEMQUEUE_CHECK',
        '}',
        _CQ_RUN.strip().replace('submit.pbs',script)
    ] + calls + [
        'cq_phase=archive',
        'cq_reason=archive-failed',
        'cq_record RUNNING hashing',
        '[[ "$(cq_files '+' '.join(files)+')" = "$cq_archive" ]]',
        '[[ ! -e pipeline-sha256.txt && ! -L pipeline-sha256.txt ]]',
        'echo "$cq_archive" > pipeline-sha256.txt',
        'cq_reason=final-log-failed',
        'cat -- '+log+' >&3',
        'cq_record OK pipeline-sha256.txt',
        ''
    ]
