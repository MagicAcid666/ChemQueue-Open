"""Fixed Gaussian scheduler templates, shared by local preview and Python 2.6+ worker."""
import hashlib
import os
import re


def _batch_script(params):
    """Only validated values can enter the submit script. Input data stays separate."""
    name = params['name']
    filename = params['input']
    exe = params['executable']
    if not re.match(r'^[A-Za-z][a-zA-Z0-9_]{0,14}\Z', name):
        raise ValueError('Invalid job name')
    if filename not in (name + '.gjf', name + '.com'):
        raise ValueError('Invalid input name')
    if not (exe == 'g16' or
            (len(exe) <= 250 and re.match(r'^/(?:[A-Za-z0-9_][A-Za-z0-9_.+-]*/)*g16\Z', exe))):
        raise ValueError('Invalid Gaussian executable')
    for k, maximum in [('cores', 1024), ('memory', 8192), ('hours', 999)]:
        if not re.match(r'^[1-9][0-9]{0,3}\Z', params[k]) or int(params[k]) > maximum:
            raise ValueError('Invalid job resources')
    queue = params.get('queue', '')
    if queue and not re.match(r'^[A-Za-z0-9][a-zA-Z0-9_-]{0,30}\Z', queue):
        raise ValueError('Invalid queue or partition')
    slurm = params.get('scheduler')=='slurm'
    if slurm:
        days,hours=divmod(int(params['hours']),24)
        limit=('%d-' % days if days else '')+'%02d:00:00' % hours
        lines=['#!/bin/bash','#SBATCH --job-name='+name,'#SBATCH --nodes=1',
               '#SBATCH --ntasks=1','#SBATCH --cpus-per-task='+params['cores'],
               '#SBATCH --mem='+params['memory']+'G','#SBATCH --time='+limit,
               '#SBATCH --output=slurm-%j.out','#SBATCH --error=slurm-%j.err']
        if queue:
            lines.append('#SBATCH --partition='+queue)
        work='$SLURM_SUBMIT_DIR'
        lines.extend(['','set -e','umask 077','cd -- "$SLURM_SUBMIT_DIR"'])
    else:
        work='$PBS_O_WORKDIR'
        lines = ['#!/bin/bash', '#PBS -S /bin/bash', '#PBS -N ' + name]
        if queue:
            lines.append('#PBS -q ' + queue)
        lines.extend([
            '#PBS -l nodes=1:ppn=%s,mem=%sgb,walltime=%02d:00:00' %
            (params['cores'], params['memory'], int(params['hours'])),
            '', 'set -e', 'umask 077', 'cd -- "' + work + '"',
            'export PATH="${PBS_O_PATH:-$PATH}"'
        ])
    setup = [
        'cq_reason=gaussian-not-found',
        'g16_bin="$(type -P %s)"' % exe,
        'cq_reason=gaussian-not-executable',
        'test -n "$g16_bin" && test -x "$g16_bin" || exit 127',
        'cq_g16_dir="${g16_bin%/*}"',
        'if [[ "$cq_g16_dir" = /*/g16 && -r "$cq_g16_dir/bsd/g16.profile" ]]; then',
        '  cq_reason=gaussian-profile',
        '  export g16root="${cq_g16_dir%/*}"',
        # g16.profile probes optional features; some probes return non-zero.
        '  set +e +C',
        '  source "$cq_g16_dir/bsd/g16.profile"',
        '  cq_profile_rc=$?',
        '  set -e',
        '  if [[ "$cq_profile_rc" != 0 && -z "$GAUSS_EXEDIR" ]]; then exit "$cq_profile_rc"; fi',
        'fi',
        'cq_reason=workdir-inaccessible',
        'cd -- "' + work + '"',
        'cq_reason=gaussian-not-executable',
        '[[ -f "$g16_bin" && -x "$g16_bin" ]]',
        'export GAUSS_EXEDIR="${GAUSS_EXEDIR:-${g16_bin%/*}}"',
        'cq_reason=invalid-gaussian-exedir',
        'IFS=: read -r -a cq_dirs <<< "$GAUSS_EXEDIR"',
        'cq_valid=no',
        'for cq_dir in "${cq_dirs[@]}"; do',
        '  if [[ -d "$cq_dir" && -x "$cq_dir" ]]; then cq_valid=yes; break; fi',
        'done',
        '[[ "$cq_valid" == yes ]]',
        'export GAUSS_SCRDIR="' + work + '/scratch"',
        'cq_reason=scratch-unavailable',
        'mkdir -m 700 -- "$GAUSS_SCRDIR"',
        'set -C'
    ]
    if params.get('pipeline'):
        # The SSH worker already includes pipeline_remote before this source.
        build = globals().get('_pipeline_body')
        if build is None:
            try:
                from .pipeline_remote import _pipeline_body as build
            except (ImportError, ValueError):
                from pipeline_remote import _pipeline_body as build
        # Some qsub filters rewrite backslashes and indentation. Keep the
        # Python verifier outside the spool and pin the complete runner here.
        runner = '\n'.join(['#!/bin/bash','set -e','umask 077','cd -- "' + work + '"'] +
                           build(params, setup))
        params['runner'] = runner
        digest = hashlib.sha256(runner.encode('ascii')).hexdigest()
        lines.extend([
            'if [[ ! -f pipeline-run.sh || -L pipeline-run.sh || '
            '"$(sha256sum -b -- pipeline-run.sh)" != "'+digest+' *pipeline-run.sh" ]]; then',
            '  set -C',
            '  echo "Error termination: ChemQueue runner checksum failed" > '+name+'.log',
            '  echo "opt	FAILED	$(date +%s)	runner-checksum" > pipeline-status.txt',
            '  exit 126',
            'fi',
            'exec /bin/bash ./pipeline-run.sh',
            ''
        ])
        return '\n'.join(lines)
    if 'stages' in params or 'runner' in params:
        raise ValueError('Unexpected pipeline inputs')
    # Only this single-step path lacks the pipeline runner's failure log.
    # Never replace an existing log or write into the wrong working directory.
    lines.remove('cd -- "' + work + '"')
    lines.extend([
        'cq_fail() {',
        '  cq_exit=$?',
        '  if [[ "$cq_exit" != 0 ]]; then',
        '    echo "Error termination: ChemQueue $cq_reason (exit $cq_exit)" >&2',
        '    if cd -- "' + work + '" && [[ ! -e '+name+'.log && ! -L '+name+'.log ]]; then',
        '      set -C',
        '      echo "Error termination: ChemQueue $cq_reason (exit $cq_exit)" > '+name+'.log',
        '    fi',
        '  fi',
        '  exit "$cq_exit"',
        '}',
        'trap cq_fail EXIT',
        'cq_reason=workdir-inaccessible',
        'cd -- "' + work + '"'
    ] + setup + [
        'cq_reason=gaussian-launch',
        '"$g16_bin" < ' + filename + ' > ' + name + '.log 2>&1',
        ''
    ])
    return '\n'.join(lines)


def _batch_write(path, text):
    raw = text.encode('utf-8')
    flags = os.O_CREAT | os.O_WRONLY | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(_rf_os(path), flags, 384)  # 0600
    fp = os.fdopen(fd, 'wb')
    try:
        fp.write(raw)
        fp.flush()
    finally:
        fp.close()


def upload_submit(user, request):
    """Upload into a new private directory. An identical request cannot resubmit."""
    import pwd
    if pwd.getpwuid(os.getuid()).pw_name != user:
        raise ValueError('Login account mismatch')
    canonical = dict(request)
    script = _batch_script(canonical)
    if script != request.get('script') or canonical.get('runner') != request.get('runner'):
        raise ValueError('Preview does not match submission script')
    content = request['content']
    if not content or len(content.encode('utf-8')) > 270336 or '\x00' in content:
        raise ValueError('Invalid Gaussian input')
    folder = request['folder']
    if not re.match(r'^LQ_[0-9a-f]{16}_[A-Za-z][a-zA-Z0-9_]{0,14}\Z', folder):
        raise ValueError('Invalid upload directory')
    parent = _rf_path(request['parent'])
    if not _rf_owned_dir(parent):
        raise ValueError('Choose an existing directory owned by this account.')
    handoff = None
    if 'continuation' in request:
        if not request.get('pipeline') or not isinstance(request['continuation'], dict):
            raise ValueError('Invalid continuation request')
        handoff = _resume_preflight(user, request, parent)
    workdir = os.path.join(parent, folder)
    inp = os.path.join(workdir, request['input'])
    slurm = request.get('scheduler')=='slurm'
    path = os.path.join(workdir, 'submit.slurm' if slurm else 'submit.pbs')
    try:
        os.mkdir(_rf_os(workdir), 448)  # 0700, no existing directories or symlinks
    except OSError:
        raise ValueError('Cannot create a new directory. Check quota and permissions.')
    if not _rf_owned_dir(workdir) or _rf_path(workdir) != workdir:
        raise ValueError('Invalid job directory')
    _batch_write(inp, content)
    for stage in request.get('stages', [])[1:]:
        _batch_write(os.path.join(workdir, stage['input']), stage['content'])
    if 'runner' in canonical:
        _batch_write(os.path.join(workdir, 'pipeline-run.sh'), canonical['runner'])
    _batch_write(path, script)
    if handoff:
        _resume_copy(user, request, workdir, handoff)
    job_id = slurm_submit(user,path) if slurm else pbs_submit(user,path)
    return dict(user=user, id=job_id, name=request['name'], workdir=workdir,
                path=path, input=request['input'],
                log=os.path.join(workdir, request['name'] + '.log'))

