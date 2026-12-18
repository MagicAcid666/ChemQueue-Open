"""Read and copy verified SP handoffs inside the existing SSH worker (2.6+).

Only the original, journal-selected sibling directory is read. Checkpoints
stay on the cluster; no original script is executed or copied to the new job.
"""
import hashlib
import json
import os
import re
import stat


def _resume_admit(user, ref):
    """Check authoritative PBS answers, including jobs held or waiting."""
    limit = ref['limit']
    ids = ref['ids']
    if (type(limit) is not int or not 0 <= limit <= 50 or
            not isinstance(ids, list) or (not limit and ids)):
        raise ValueError('Invalid continuation admission settings')
    if ref.get('scheduler')=='slurm':
        active=slurm_present(user,ids+[ref['id']])
        if ref['id'] in active:
            raise ValueError('Original job is still in Slurm')
        if limit and len(active)>=limit:
            raise ValueError('Original batch concurrency limit reached')
        return
    keys = sorted(set(_pbs_key(i) for i in ids))
    origin = _pbs_key(ref['id'])
    # A group can include the failed job. Its absence is checked separately.
    occupied = 0
    for start in range(0, len(keys), 30):
        occupied += len(_pbs_fetch(user, keys[start:start+30]))
        if occupied >= limit:
            raise ValueError('Original batch concurrency limit reached')
    if _pbs_fetch(user, [origin]):
        raise ValueError('Original job is still in PBS')


def _resume_stamp(info):
    return (info.st_dev, info.st_ino, info.st_size,
            getattr(info, 'st_mtime_ns', info.st_mtime),
            getattr(info, 'st_ctime_ns', info.st_ctime))


def _resume_regular(info):
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_nlink != 1 or not info.st_size):
        raise ValueError('Expected nonempty owned workflow file without links')
    return _resume_stamp(info)


def _resume_stream(path, expected, dest=None):
    """Hash bounded chunks. When copying, hash the same bytes we write."""
    raw = _rf_os(path)
    stamp = _resume_regular(os.lstat(raw))
    binary = getattr(os, 'O_BINARY', 0)
    protect = getattr(os, 'O_NOFOLLOW', 0)
    source = os.open(raw, os.O_RDONLY | protect | binary | getattr(os, 'O_NONBLOCK', 0))
    output = None
    try:
        if _resume_regular(os.fstat(source)) != stamp:
            raise ValueError('Workflow file replaced before read')
        if dest is not None:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | binary | protect
            output = os.open(_rf_os(dest), flags, 384)
        digest = hashlib.sha256()
        left = stamp[2]
        while left:
            data = os.read(source, min(left, 1024 * 1024))
            if not data:
                raise ValueError('Short read of workflow file')
            digest.update(data)
            left -= len(data)
            if output is not None:
                pos = 0
                while pos < len(data):
                    n = os.write(output, data[pos:])
                    if not n:
                        raise ValueError('Checkpoint copy failed')
                    pos += n
        if (_resume_regular(os.fstat(source)) != stamp or
                digest.hexdigest() != expected):
            raise ValueError('Workflow SHA-256 mismatch: '+os.path.basename(path))
        if output is not None:
            os.fsync(output)
            if _resume_regular(os.fstat(output))[2] != stamp[2]:
                raise ValueError('Incomplete checkpoint copy')
        return stamp
    finally:
        os.close(source)
        if output is not None:
            os.close(output)


def _resume_status(status, target):
    """SP must be the first interrupted stage; do not resume failed archives."""
    want = [('opt','RUNNING'),('opt','OK'),('freq','RUNNING'),
            ('freq','OK'),('sp','RUNNING'),('sp','FAILED')]
    lines = [r.split('\t') for r in status.splitlines()]
    if (not status.endswith('\n') or len(lines) not in (5,6) or
            any(len(r) != 4 or tuple(r[:2]) != pair or
                not r[2].isdigit() or not r[3] for r,pair in zip(lines,want)) or
            any(int(a[2]) > int(b[2]) for a,b in zip(lines,lines[1:]))):
        raise ValueError('Expected failed or interrupted single point after verified frequency')
    # An abrupt scheduler timeout can omit the FAILED line. The desktop
    # also verifies the failed job receipt and local exit evidence.
    if (target not in ('min','ts') or lines[1][3] != 'converged' or
            (lines[0][3],lines[2][3]) not in (('setup','started'),('reused','reused')) or
            lines[4][3] != 'started' or
            not re.match(r'^modes-[1-9][0-9]{0,5}-imaginary-%d\Z' %
                         int(target == 'ts'),lines[3][3])):
        raise ValueError('Optimization or vibrational evidence does not match target')


def _resume_source_dir(ref):
    folder = ref['folder']
    match = re.match(r'^LQ_[0-9a-f]{16}_([A-Za-z][a-zA-Z0-9_]{0,14})\Z',folder)
    source = _rf_path(ref['workdir'])
    if (not match or source != ref['workdir'] or not _rf_owned_dir(source)
            or os.path.basename(source) != folder):
        raise ValueError('Invalid original workflow directory')
    name = match.group(1)
    if ref['input'] not in (name+'.gjf',name+'.com'):
        raise ValueError('Original input name differs from workflow')
    return source, name


def _resume_verify_stamps(ref, stamps):
    source, name = _resume_source_dir(ref)
    for f, before in stamps.items():
        now = _resume_regular(os.lstat(_rf_os(os.path.join(source,f))))
        if now != before:
            raise ValueError('Original workflow changed: '+f)
    for f in ('pipeline-sha256.txt','pipeline-sp.sha256'):
        if os.path.lexists(_rf_os(os.path.join(source,f))):
            raise ValueError('Single point is already recorded or archived')


def _resume_inspect(user, ref):
    import pwd
    if pwd.getpwuid(os.getuid()).pw_name != user:
        raise ValueError('Login account mismatch')
    source, name = _resume_source_dir(ref)
    _resume_admit(user, ref)
    proof = {}
    stamps = {}
    contents = {}
    hashes = {}
    copies = []
    size = 0

    def text_file(f, limit=8192):
        try:
            data, info, clipped = _rf_read(os.path.join(source,f),limit)
        except (OSError,IOError):
            raise ValueError('Missing workflow evidence: '+f)
        if clipped:
            raise ValueError('Workflow evidence too long: '+f)
        stamps[f] = _resume_regular(info)
        proof[f] = hashlib.sha256(data).hexdigest()
        return data.decode('utf-8')

    status = text_file('pipeline-status.txt')
    _resume_status(status, ref['target'])
    _resume_verify_stamps(ref, stamps)
    script_name = 'submit.slurm' if ref.get('scheduler')=='slurm' else 'submit.pbs'
    script = text_file(script_name,65536)
    text_file('pipeline-run.sh',262144)
    if proof['pipeline-run.sh']+' *pipeline-run.sh' not in script:
        raise ValueError('Workflow runner does not match original submit script')
    contents['opt'] = text_file(ref['input'],270336)
    contents['freq'] = text_file(name+'.freq.gjf',4096)
    contents['sp'] = text_file(name+'.sp.gjf',4096)
    checkpoints = re.findall(r'^[ \t]*%chk[ \t]*=[ \t]*(\S+)[ \t]*$',
                             contents['opt'],re.I|re.M)
    if (len(checkpoints) != 1 or not re.match(
            r'^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,119}\.chk\Z',checkpoints[0],re.I)
            or checkpoints[0].lower() in ((name+'.freq.chk').lower(),(name+'.sp.chk').lower())):
        raise ValueError('Invalid original checkpoint name')
    for stage in ('opt','freq'):
        prefix = name+'.'+stage
        inp = ref['input'] if stage == 'opt' else prefix+'.gjf'
        chk = checkpoints[0] if stage == 'opt' else prefix+'.chk'
        log = prefix+'.log'
        group = [inp,log,chk]
        files = [script_name,'pipeline-run.sh'] + group
        if stage == 'freq':
            files.append(name+'.sp.gjf')
        manifest = text_file('pipeline-'+stage+'.sha256')
        rows = manifest.splitlines()
        if not manifest.endswith('\n') or len(rows) != len(files):
            raise ValueError('Incomplete workflow stage digest: '+stage)
        for f, row in zip(files,rows):
            if (not re.match(r'^[0-9a-f]{64}  ',row) or row[66:] != f or
                    (f in proof and proof[f] != row[:64])):
                raise ValueError('Workflow SHA-256 mismatch: '+f)
            if f in (log,chk):
                stamps[f] = _resume_stream(os.path.join(source,f),row[:64])
                size += stamps[f][2]
                copies.append(f)
                proof[f] = row[:64]
            if f in group:
                hashes[f] = proof[f]
    _resume_verify_stamps(ref, stamps)
    data = dict(contents=contents,hashes=hashes,proof=proof,status=status,bytes=size)
    return data, stamps, copies


def resume_source(user, request):
    result = _resume_inspect(user, request)[0]
    _resume_admit(user, request)
    return result


def _resume_preflight(user, request, parent):
    """Verify pinned bytes before the existing uploader can create a folder."""
    ref = request['continuation']
    ref['scheduler']=request.get('scheduler','pbs')
    source, name = _resume_source_dir(ref)
    if (parent != os.path.dirname(source) or request['folder'] == ref['folder'] or
            request['name'] != name or request['input'] != ref['input']):
        raise ValueError('Expected new sibling of original workflow')
    spec = json.loads(request['pipeline'])
    if spec['target'] != ref['target'] or spec['end'] != 'sp':
        raise ValueError('Changed continuation target')
    result, stamps, copies = _resume_inspect(user,ref)
    if result['hashes'] != ref['hashes'] or result['proof'] != ref['proof']:
        raise ValueError('Original workflow changed after preview')
    for step in request['stages'][:2]:
        if result['contents'][step['key']] != step['content']:
            raise ValueError('Changes to a reused input are not allowed')
    return stamps, copies


def _resume_copy(user, request, workdir, verified):
    ref = request['continuation']
    ref['scheduler']=request.get('scheduler','pbs')
    stamps, copies = verified
    written = {}
    for f in copies:
        src = os.path.join(ref['workdir'],f)
        dst = os.path.join(workdir,f)
        if _resume_stream(src,ref['hashes'][f],dst) != stamps[f]:
            raise ValueError('Original workflow changed during copy')
        written[f] = _resume_regular(os.lstat(_rf_os(dst)))
    script_name = 'submit.slurm' if ref.get('scheduler')=='slurm' else 'submit.pbs'
    inputs = [(script_name,request['script']),('pipeline-run.sh',request['runner'])]
    inputs.extend((step['input'],step['content']) for step in request['stages'])
    for f,text in inputs:
        path = os.path.join(workdir,f)
        written[f] = _resume_stream(path,hashlib.sha256(text.encode('utf-8')).hexdigest())
    # The PBS script checks copied hashes again on the execution node.
    _resume_admit(user,ref)
    _resume_verify_stamps(ref,stamps)
    if _rf_path(workdir) != workdir or not _rf_owned_dir(workdir):
        raise ValueError('New workflow directory changed during copy')
    for f, stamp in written.items():
        if _resume_regular(os.lstat(_rf_os(os.path.join(workdir,f)))) != stamp:
            raise ValueError('Continuation file changed before submit: '+f)
