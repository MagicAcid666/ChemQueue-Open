"""Read-only filesystem and result collection. Works on Python 2.6+."""
import base64
import hashlib
import zlib
import time
import stat
import os
import re
from collections import deque


_REPORT_VALUES = re.compile(
    br'^\s*(?:SCF Done|FINAL SINGLE POINT ENERGY|Step number|Frequencies\s+--|'
    br'Harmonic frequencies|VIBRATIONAL FREQUENCIES|Zero-point correction|Sum of electronic|'
    br'Thermal correction|Maximum Force|RMS\s+Force|Maximum Displacement|'
    br'RMS\s+Displacement|\d+:\s+[-0-9.]+\s+cm)', re.I)
_REPORT_NUMERIC = re.compile(br'^[\s+\-.\dEeDd*]+$')
_REPORT_CONTEXT = re.compile(
    br'\*\s*o\s+r\s+c\s+a\s*\*|--link1--|\b(?:entering gaussian system|link1:|'
    br'normal termination of gaussian|orca terminated normally|error termination|'
    br'aborting the run|optimization stopped|number of steps exceeded|'
    br'maximum number of optimization cycles|convergence failure|convergence criterion not met|'
    br'scf.*(?:not converged|did not converge)|no space left on device|disk quota exceeded|'
    br'erroneous write|write error in (?:ntrerr|fileio)|out of memory|insufficient memory|'
    br'not enough memory|galloc:|oom[_ -]kill|memory allocation failed|formbx had a problem|'
    br'error in internal coordinate|linear angle in bend|bend failed for angle|'
    br'error in link 0|qperr|syntax error|unrecognized keyword|unknown keyword|'
    br'invalid charge and multiplicity|combination of multiplicity.*impossible|'
    br'fileio operation on non-existent file|error opening file|no such file or directory|'
    br'segmentation (?:violation|fault))', re.I)


_REPORT_RUN = re.compile(br'^[ \t]*(?:entering gaussian system|\*[ \t]*o[ \t]+r[ \t]+c[ \t]+a[ \t]*\*)',re.I|re.M)
_REPORT_STAGE = re.compile(br'^\s*(?:--link1--|link1:|normal termination of gaussian|\**\s*orca terminated normally)',re.I|re.M)
_REPORT_TEARDOWN = re.compile(br'error termination|aborting the run|segmentation (?:violation|fault)',re.I)


def _report_prefix(data):
    # Keep run boundaries and failure causes even after long tables. Preserve
    # chronology so the local parser can ignore diagnostics from earlier runs.
    values, context = deque([], 220), deque([], 32)
    boundary = cause = None
    for i, line in enumerate(data.splitlines()):
        line = line[:320]
        if _REPORT_VALUES.match(line):
            values.append((i, line))
        elif not _REPORT_NUMERIC.match(line) and _REPORT_CONTEXT.search(line):
            context.append((i, line))
            if _REPORT_RUN.match(line) or _REPORT_STAGE.match(line):
                boundary, cause = (i,line), None
            elif not _REPORT_TEARDOWN.search(line):
                cause = (i,line)
    # Repeated shutdown diagnostics must not evict the cause or run boundary.
    markers = set(context)
    markers.update(x for x in (boundary,cause) if x)
    chosen = list(values)[-(220-len(markers)):] + list(markers)
    return b'\n'.join(s for i, s in sorted(chosen))


def _as_ascii(raw):
    return base64.b64encode(raw).decode('ascii')


def _report_path(path, require_log):
    path = _rf_path(path)
    name = os.path.basename(path)
    allowed = _rf_kind(name) == 'log'
    if not require_log:
        allowed = allowed or _RF_SCRIPT.search(name) or _RF_DATA.search(name) or name.lower().endswith('.com')
    if not allowed or _RF_PRIVATE.search(name) or not _rf_owned_dir(os.path.dirname(path)):
        raise ValueError('Select an owned output file')
    return path


def disk_report():
    items = []
    home = os.path.expanduser('~')
    for title, path in [('home', home), ('scratch', os.environ.get('GAUSS_SCRDIR')),
                       ('scratch', '/scratch'), ('tmp', os.environ.get('TMPDIR') or '/tmp')]:
        if not path or not os.path.isabs(path) or not os.path.isdir(path):
            continue
        if any(x['path'] == path for x in items):
            continue
        try:
            s = os.statvfs(path)
            size = s.f_frsize or s.f_bsize
            items.append(dict(name=title, path=path, total=s.f_blocks*size,
                              free=s.f_bavail*size, device=str(os.stat(path).st_dev)))
        except OSError:
            pass
    return items


def report_text(path, limit=6*1024*1024):
    path = _report_path(path, True)
    raw, f, clipped = _rf_read(path, limit)
    header = b''
    if clipped and limit in (32768,6*1024*1024):
        # Keep ordinary monitoring cheap. Only a failed run warrants a deeper
        # read for diagnostics. Never stitch two different inodes together.
        failure = re.search(br'error termination|aborting the run|segmentation (?:violation|fault)',raw,re.I)
        terminal = re.search(br'normal termination of gaussian|orca terminated normally',raw,re.I)
        budget = 8*1024*1024 if failure else (2*1024*1024 if terminal else 256*1024)
        data = raw
        if budget>limit:
            data, f, _ = _rf_read(path, budget)
            border = data.find(b'\n', max(0,len(data)-limit)) + 1
            raw = (_report_prefix(data[:border]) + b'\n' + data[border:]) if border else data[-limit:]
        # Return bounded header metadata separately. Its sample coordinates
        # must never masquerade as the final optimized geometry.
        if len(data)==f.st_size:
            header=data[:65536]
            if _REPORT_RUN.search(data[len(header):]):
                header=b''
        elif not _REPORT_RUN.search(data):
            head, first, _ = _rf_read(path,65536,True)
            if (first.st_dev,first.st_ino,first.st_size,first.st_mtime)==(f.st_dev,f.st_ino,f.st_size,f.st_mtime):
                header=head
    result = dict(path=path, mtime=f.st_mtime, size=f.st_size, clipped=clipped,
                stamp='%s-%s-%s' % (f.st_dev, f.st_ino, f.st_mtime),
                packed=_as_ascii(zlib.compress(raw, 3)))
    if header:
        result['header']=_as_ascii(zlib.compress(header,3))
    return result


def result_part(request):
    path = _report_path(request['path'], False)
    ofs = int(request.get('offset', '0'))
    if ofs < 0:
        raise ValueError('Invalid offset')
    raw = _rf_os(path)
    before = os.lstat(raw)
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_uid != os.getuid():
        raise ValueError('Only owned regular files are supported')
    fd = os.open(raw, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    try:
        f = os.fstat(fd)
        if (not stat.S_ISREG(f.st_mode) or f.st_nlink != 1 or f.st_uid != os.getuid()
                or before.st_dev != f.st_dev or before.st_ino != f.st_ino):
            raise ValueError('The file changed')
        head = os.read(fd, 4096)
        if re.search(br'-----BEGIN [^\r\n]*PRIVATE KEY|PuTTY-User-Key-File-', head, re.I):
            raise ValueError('Private keys cannot be viewed.')
        os.lseek(fd, ofs, os.SEEK_SET)
        data = os.read(fd, 3*1024*1024)
        return dict(name=os.path.basename(path), offset=ofs, size=f.st_size,
                    stamp='%s-%s-%s' % (f.st_dev, f.st_ino, f.st_mtime), data=_as_ascii(data))
    finally:
        os.close(fd)


_DOWNLOAD_BYTES = 3 * 1024 * 1024
_DOWNLOAD_CHANGED = 'DOWNLOAD_SOURCE_CHANGED'


def _download_stamp(path, info):
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
            info.st_uid != os.getuid()):
        raise ValueError(_DOWNLOAD_CHANGED)
    # The old Python on a compute host may expose only floating-point times.
    mtime = getattr(info, 'st_mtime_ns', '%.9f' % info.st_mtime)
    ctime = getattr(info, 'st_ctime_ns', '%.9f' % info.st_ctime)
    key = '%s:%s:%s:%s:%s:%s:' % (info.st_dev, info.st_ino, info.st_uid,
                                   info.st_size, mtime, ctime)
    return hashlib.sha256(key.encode('ascii') + path.encode('utf-8')).hexdigest()


def _download_check(path, stamp=None):
    try:
        # Do not silently resolve symlinks in a saved path, including its parents.
        if path != _report_path(path, False):
            raise ValueError(_DOWNLOAD_CHANGED)
        info = os.lstat(_rf_os(path))
        current = _download_stamp(path, info)
    except (ValueError, IOError, OSError):
        if stamp is not None:
            raise ValueError(_DOWNLOAD_CHANGED)
        raise ValueError('Select a visible regular calculation file owned by this account')
    if stamp is not None and current != stamp:
        raise ValueError(_DOWNLOAD_CHANGED)
    return info.st_size, current


def _download_read(fd, count):
    # A network filesystem may return short reads before EOF.
    chunks = []
    while count:
        chunk = os.read(fd, count)
        if not chunk:
            raise ValueError(_DOWNLOAD_CHANGED)
        chunks.append(chunk)
        count -= len(chunk)
    return b''.join(chunks)


def download_read(request):
    """Stat, one independently hashed range, or a streaming full-file hash."""
    op = request['op']
    path = _rf_text(request['path'])
    if (not os.path.isabs(path) or path != os.path.normpath(path)
            or path.startswith('//') or not _rf_visible(path)):
        raise ValueError('Invalid absolute download path')
    expected = None
    if op != 'downloadInfo':
        expected = _rf_text(request.get('stamp', ''))
        if not re.match(r'^[a-f0-9]{64}\Z', expected):
            raise ValueError('Invalid download stamp')
    size, stamp = _download_check(path, expected)
    result = dict(name=os.path.basename(path), path=path, size=size, stamp=stamp)
    if op == 'downloadBlock':
        offset = _rf_text(request.get('offset', ''))
        if not re.match(r'^(0|[1-9][0-9]{0,18})\Z', offset):
            raise ValueError('Invalid download offset')
        offset = int(offset)
        if offset % _DOWNLOAD_BYTES or offset >= max(size, 1):
            raise ValueError('Invalid download offset')
    elif op not in ('downloadInfo', 'downloadHash'):
        raise ValueError('Invalid download operation')
    try:
        fd = os.open(_rf_os(path), os.O_RDONLY | getattr(os, 'O_BINARY', 0) |
                     getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    except (IOError, OSError):
        _download_check(path, stamp)
        raise ValueError('Cannot open download file')
    try:
        if _download_stamp(path, os.fstat(fd)) != stamp:
            raise ValueError(_DOWNLOAD_CHANGED)
        head = _download_read(fd, min(size, 4096))
        if re.search(br'-----BEGIN [^\r\n]*PRIVATE KEY|PuTTY-User-Key-File-', head, re.I):
            raise ValueError('Private keys cannot be viewed.')
        if op == 'downloadBlock':
            os.lseek(fd, offset, os.SEEK_SET)
            data = _download_read(fd, min(size-offset, _DOWNLOAD_BYTES))
            result.update(offset=offset, data=_as_ascii(data),
                          sha256=hashlib.sha256(data).hexdigest())
        elif op == 'downloadHash':
            digest = hashlib.sha256(head)
            left = size-len(head)
            while left:
                block = _download_read(fd, min(left, 1024*1024))
                digest.update(block)
                left -= len(block)
            result['sha256'] = digest.hexdigest()
        if _download_stamp(path, os.fstat(fd)) != stamp:
            raise ValueError(_DOWNLOAD_CHANGED)
        _download_check(path, stamp)
        return result
    finally:
        os.close(fd)


def job_files(request):
    # The host application supplies the stored report path, never a browse
    # pattern. List only siblings with this calculation's exact file stem.
    log = request.get('log') or ''
    scope = None
    if request.get('include') or request.get('exclude'):
        scope = _MonitorScope(request.get('exclude', []), request.get('include', []))
    if 'expectedPath' in request and not log:
        raise ValueError('Missing monitored log')
    if log and (scope or 'expectedPath' in request):
        target = scope.resolve(log) if scope else _rf_path(log)
        if 'expectedPath' in request and target != request['expectedPath']:
            raise ValueError('Monitored log path changed')
        log = target
    if log:
        resolved = _report_path(log, True)
        if (scope or 'expectedPath' in request) and resolved != log:
            raise ValueError('Monitored log path changed')
        log = resolved
        folder, filename = os.path.split(log)
    else:
        folder = scope.resolve(request['folder']) if scope else _rf_path(request['folder'])
        filename = ''
    if not _rf_owned_dir(folder):
        raise ValueError('Choose an existing directory owned by this account.')
    stem = request.get('name') or ''
    match = re.match(r'^(.+)\.(?:log|out|gout|orcaout|output)$', filename, re.I)
    if match:
        stem = match.group(1)
    if not stem or '/' in stem or stem.startswith('.') or _RF_PRIVATE.search(stem):
        raise ValueError('Invalid calculation stem')
    primary = re.compile(r'\.(?:gjf|com|inp)$', re.I).sub('', stem)
    if not primary:
        raise ValueError('Invalid calculation stem')
    inputs = [stem] if primary != stem else [stem + ext for ext in ('.gjf','.com','.inp','.GJF','.COM','.INP')]
    candidates = [(s, 'input') for s in inputs]
    if filename:
        candidates.append((filename, 'log'))
    else:
        candidates.extend((stem + ext, 'log') for ext in ('.log','.out','.com.log','.gjf.log','.gout','.orcaout'))
    for root in sorted(set([primary, stem])):
        candidates.extend((root + ext, 'structure') for ext in ('.xyz','.XYZ','.mol','.mol2','.sdf','.pdb','.trj','.traj','.opt.xyz','_opt.xyz'))
    result = []
    for name, kind in candidates:
        path = os.path.join(folder, name)
        if not _rf_visible(path) or _RF_PRIVATE.search(name):
            continue
        try:
            f = os.lstat(_rf_os(path))
            if not stat.S_ISREG(f.st_mode) or f.st_nlink != 1 or f.st_uid != os.getuid():
                continue
            result.append(dict(name=name,path=path,kind=kind,size=f.st_size,
                               stamp='%s-%s-%s' % (f.st_dev, f.st_ino, f.st_mtime),mtime=f.st_mtime))
        except (OSError, UnicodeError):
            continue
    return dict(files=result)


def _monitor_roots(values):
    if not isinstance(values, (list, tuple)):
        raise ValueError('Invalid monitoring roots')
    for value in values:
        folder = _pbs_absolute(value)
        if not folder:
            raise ValueError('Invalid monitoring folder')
        try:
            target = _rf_path(folder)
        except (ValueError, OSError, IOError):
            target = None
        yield folder, target


class _MonitorScope(object):
    """Match both the path PBS named and the file that would actually be read."""

    def __init__(self, exclude, include):
        self.blocked = set()
        self.allowed = set()
        self.roots = []
        for folder, target in _monitor_roots(exclude):
            self.blocked.add(folder)
            if target:
                self.blocked.add(target)
        for folder, target in _monitor_roots(include):
            self.allowed.add(folder)
            if target and target != '/':
                self.roots.append((folder, target))
        self.roots.sort(key=lambda pair: -len(pair[0]))

    def root_for(self, path, target):
        # Match both halves of the SAME configured root, never a lexical
        # match from one rule and a symlink target from an unrelated one.
        path = _pbs_absolute(path)
        for folder, real in self.roots:
            if ((path == folder or path.startswith(folder + '/')) and
                    (target == real or target.startswith(real + '/'))):
                return folder, real
        raise ValueError('File outside monitoring scope')

    def resolve(self, path):
        if _pbs_hidden(path, self.blocked, self.allowed):
            raise ValueError('File outside monitoring scope')
        target = _rf_path(path)
        # A configured alias can have a different real root, but must not
        # permit arbitrary other names for that root. Fail closed if none
        # of the selected roots could be resolved.
        if _pbs_excluded(target, self.blocked):
            raise ValueError('File outside monitoring scope')
        if self.allowed:
            self.root_for(path, target)
        return target

    def previous(self, job):
        # Old reports store a canonical path. After a user opts into an
        # aliased root only, recover its logical name within this job's root
        # and prove that the name still points to the same log before reading.
        path = job['path']
        if not self.allowed or _pbs_excluded(path, self.allowed):
            return path, self.resolve(path)
        for folder, real in self.roots:
            if (folder == real or not _pbs_excluded(_pbs_folder(job), (folder,))
                    or not _pbs_excluded(path, (real,))):
                continue
            alias = folder + path[len(real):]
            if job.get('scopeRoot') == folder and job.get('scopePath'):
                alias = job['scopePath']
            if _pbs_excluded(alias, (folder,)) and self.resolve(alias) == path:
                return alias, path
        raise ValueError('Monitored log path changed')

    def bind(self, record, logical, target):
        if record.get('path') != target:
            raise ValueError('Monitored log path changed')
        if self.allowed:
            folder, real = self.root_for(logical, target)
            if folder != real:
                record.update(scopePath=_pbs_absolute(logical), scopeRoot=folder)
        return record

    def accepts(self, job):
        folder = _pbs_folder(job)
        if not folder:
            return not self.allowed
        try:
            self.resolve(folder)
            return True
        except (ValueError, OSError, IOError):
            return False


# A PBS label often identifies a queue entry, not the Gaussian input.
# Use only local, owned siblings and literal redirects. Never run a script.
_PBS_CAPTURE = re.compile(r'\.[oe](\d+)(?:\[\d*\])?(?:[-._][\w.-]+)?\Z', re.I)
_CALC_OUTPUT = re.compile(r'\.(?:log|gout|out|orcaout)\Z', re.I)
_CALC_INPUT = re.compile(r'\.(?:com|gjf|inp)\Z', re.I)
_CALC_HEADER = re.compile(
    r'^[ \t]*(?:Entering Gaussian System\b|Normal termination of Gaussian\b|'
    r'Error termination via Lnk1e\b|SCF Done:\s+E\(|FINAL SINGLE POINT ENERGY\b|'
    r'\*+\s*O\s+R\s+C\s+A\s*\*+|\**\s*ORCA TERMINATED NORMALLY\b)', re.M|re.I)
_RUN_PROGRAM = re.compile(r'^(?:[A-Za-z0-9_./+-]+/)?(?:g03|g09|g16|orca)(?=\s|<)', re.I)
_RUN_NAME = re.compile(r'^#PBS\s+.*?-N\s*=?\s*([^\s#]+)')
_RUN_VAR = re.compile(r'\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))')


def _log_word(word, variables):
    word = word.strip()
    if len(word) >= 2 and word[0] in ('"', "'") and word[-1] == word[0]:
        if word[0] == "'" and '$' in word:
            raise ValueError('Not a literal redirect')
        word = word[1:-1]
    def value(m):
        return variables.get(m.group(1) or m.group(2), '$')
    word = _RUN_VAR.sub(value, word)
    if word.startswith('./'):
        word = word[2:]
    if (not word or len(word)>255 or word.startswith(('.', '-')) or
            not re.match(r'^[\w.+() @,=-]+\Z', word, re.U) or _RF_PRIVATE.search(word)):
        raise ValueError('Not a visible sibling')
    return word


def _log_redirect(text, job):
    # Supported templates use a single literal assignment and/or file names.
    variables = {}
    named, command = False, None
    for raw in text.splitlines():
        line = raw.strip()
        directive = _RUN_NAME.match(line)
        if directive:
            if named or directive.group(1).strip('"\'') != job['name']:
                raise ValueError('Unrelated PBS script')
            named = True
        if not line or line.startswith('#'):
            continue
        line = re.sub(r'\s+#.*$', '', line)
        assign = re.match(r'^(?:export\s+)?([A-Za-z_]\w*)=(.*)$', line)
        if assign:
            key = assign.group(1)
            try:
                variables[key] = '$' if key in variables else _log_word(assign.group(2), {})
            except ValueError:
                variables[key] = '$'
            continue
        start = _RUN_PROGRAM.match(line)
        if not start:
            continue
        if command is not None:
            raise ValueError('Multiple calculations')
        args = re.sub(r'\s+2>&1\s*$', '', line[start.end():]).strip()
        if args.startswith('<'):
            args = args[1:].strip()
        if '>' not in args:
            raise ValueError('No explicit redirect')
        inp, out = args.split('>', 1)
        inp, out = _log_word(inp, variables), _log_word(out, variables)
        if not _CALC_INPUT.search(inp) or not _CALC_OUTPUT.search(out):
            raise ValueError('Unsupported redirect')
        command = inp, out
    return named, command


def _log_sibling(folder, real, name, scope):
    if not name or '/' in name or not _rf_visible(name) or _RF_PRIVATE.search(name):
        raise ValueError('Invalid calculation sibling')
    logical = os.path.join(folder, name)
    target = scope.resolve(logical) if scope else _rf_path(logical)
    if target != os.path.join(real, name):
        raise ValueError('Redirected calculation sibling')
    info = os.lstat(_rf_os(target))
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
        raise ValueError('Untrusted calculation sibling')
    return target, info


def _log_identity(info):
    return '%s-%s-%s' % (info.st_dev, info.st_ino, info.st_mtime)


def _capture_evidence(job, folder, real, scope):
    # A stored scheduler capture anchors the historical time window. Its
    # contents are not sent to the chemistry parser to infer success.
    output = job.get('stdout') or ''
    if job.get('path') and job['path']==job.get('stderr'):
        output = job['stderr']
    match = _PBS_CAPTURE.search(output)
    if (not match or match.group(1) != re.match(r'^\d+', _pbs_key(job['id'])).group() or
            os.path.dirname(output) != folder):
        raise ValueError('Unverified PBS capture')
    target, info = _log_sibling(folder, real, os.path.basename(output), scope)
    if job.get('path') and job['path'] not in (output, target):
        raise ValueError('Different PBS capture')
    if (job.get('stamp') and _log_identity(info) != job['stamp'] or
            job.get('size') is not None and job['size'] != info.st_size or
            job.get('mtime') and abs(job['mtime']-info.st_mtime)>0.001):
        raise ValueError('Replaced PBS capture')
    return info.st_mtime


def _folder_log_script(folder, real, names, job, scope, output, captured, started):
    # Some launchers keep all .gjf inputs in a separate directory. Verify
    # the binding syntactically, never follow the input path or run shell.
    scripts = [n for n in names if n.lower().endswith('.pbs') and _rf_visible(n)]
    stem = os.path.basename(folder)
    if (len(scripts)!=1 or output!=stem+'.log' or not captured or
            not re.match(r'^[\w@+.,=-]+\Z',stem,re.U) or not job.get('started')):
        raise ValueError('Unverified folder log')
    path, script = _log_sibling(folder,real,scripts[0],scope)
    if not 0 < script.st_size <= 32768 or script.st_mtime > started+3:
        raise ValueError('Unverified launch time')
    data,opened,clipped = _rf_read(path,32768)
    if clipped or _log_identity(script)!=_log_identity(opened):
        raise ValueError('Script changed')
    lines = [s.strip() for s in data.decode('utf-8').splitlines()]
    keys = []
    commands = []
    cwd = []
    for n,line in enumerate(lines):
        directive = _RUN_NAME.match(line)
        if directive and directive.group(1).strip('"\'') != job['name']:
            raise ValueError('Unrelated script')
        match = re.match(r'^(?:export\s+)?([A-Za-z_]\w*)=(.*)$',line)
        if match and match.group(2) in (stem,'"'+stem+'"',"'" + stem + "'"):
            keys.append((n,match.group(1)))
        if _RUN_PROGRAM.match(line):
            commands.append((n,line))
        if re.match(r'^cd\s',line):
            cwd.append((n,line))
    if len(commands)!=1 or len(cwd)!=1 or len(keys)!=1:
        raise ValueError('Ambiguous folder script')
    i,key = keys[0]
    k,cmd = commands[0]
    j,change = cwd[0]
    if not i<j<k or any(re.match(r'^(?:export\s+)?'+re.escape(key)+r'=',line) for line in lines[i+1:k]):
        raise ValueError('Ambiguous directory assignment')
    var = r'\$(?:'+re.escape(key)+r'|\{'+re.escape(key)+r'\})'
    pattern = r'[\w$./{}+-]+/'
    if not re.match(r'^cd\s+"'+pattern+var+r'"(?:\s*\|\|\s*exit(?:\s+\d+)?)?\s*$',change):
        raise ValueError('Unknown launch directory')
    if not re.match(r'^(?:[\w./+-]+/)?(?:g03|g09|g16)\s*<\s*"'+pattern+var+
                    r'\.(?:gjf|com)"\s*>\s*"'+var+r'\.log"(?:\s+2>&1)?\s*$',cmd):
        raise ValueError('Unverified directory redirect')
    return script


def _infer_calculation(job, scope, history=False):
    """Resolve an unrelated PBS name without guessing from the newest file."""
    if (job.get('group') or job.get('index') or job.get('batch') or job.get('sourceConflict') or
            job.get('noDiscovery') or job.get('state') in ('held','queued') or
            '[' in job['id'] or not (job.get('started') or job.get('submittedAt'))):
        raise ValueError('Insufficient job evidence')
    folder = (job.get('workdir') or '').rstrip('/')
    if not folder or not os.path.isabs(folder):
        raise ValueError('Missing working directory')
    real = scope.resolve(folder) if scope else _rf_path(folder)
    if not _rf_owned_dir(real):
        raise ValueError('Untrusted work directory')
    started = job.get('started') or job['submittedAt']
    finished = job.get('finishedAt')
    capture = None
    if job.get('path') and (history or _PBS_CAPTURE.search(job['path'])):
        if history and not (job.get('stamp') or (job.get('mtime') and job.get('size') is not None)):
            raise ValueError('Missing previous PBS capture')
        capture = _capture_evidence(job, folder, real, scope)
    elif (_PBS_CAPTURE.search(job.get('stdout') or '') and
          os.path.dirname(job['stdout'])==folder):
        try:
            capture = _capture_evidence(job, folder, real, scope)
        except (OSError, IOError) as exc:
            if exc.errno != 2:
                raise
    end = finished or capture or time.time()
    if history and not job.get('path'):
        # The first poll may have missed the PBS capture entirely. Require
        # explicit named script evidence below and bound by first departure.
        if not finished:
            if not job.get('seen'):
                raise ValueError('Missing departure time')
            end = min(end, job['seen']+180)
    if (started <= 0 or end < started-3 or (capture and capture < started-3)
            or (history and not job.get('started') and not (capture or finished))):
        raise ValueError('Inconsistent job times')

    named, command = False, None
    for script in ('run.pbs', 'submit.pbs'):
        try:
            target, info = _log_sibling(folder,real,script,scope)
        except OSError as exc:
            if exc.errno == 2:
                continue
            raise
        if info.st_size > 32768 or info.st_mtime > started+3:
            raise ValueError('Unrelated script')
        data, opened, clipped = _rf_read(target, 32768)
        if clipped or _log_identity(info) != _log_identity(opened):
            raise ValueError('Changed script')
        if command:
            raise ValueError('Multiple scripts')
        named, command = _log_redirect(data.decode('utf-8'), job)
    external = None
    if command:
        inp, out = command
    else:
        # Without an explicit redirect, require a single contemporaneous
        # calculation and one corresponding input. Do not scan subdirectories.
        if not (named or capture) or not job.get('started') or not job.get('workdir'):
            raise ValueError('Missing corroboration')
        if os.lstat(_rf_os(real)).st_size > 262144:
            raise ValueError('Large run directory')
        names = os.listdir(_rf_os(real))
        if len(names) > 512:
            raise ValueError('Large run directory')
        names = [_rf_text(n) for n in names]
        outputs = [n for n in names if _CALC_OUTPUT.search(n) and _rf_visible(n) and not _RF_PRIVATE.search(n)]
        if len(outputs)>16:
            raise ValueError('Too many logs')
        fresh = []
        for n in outputs:
            target, info = _log_sibling(folder,real,n,scope)
            if started-1 <= info.st_mtime <= end+2:
                fresh.append(n)
        if len(fresh)!=1:
            raise ValueError('Ambiguous calculation')
        out = fresh[0]
        base = _CALC_OUTPUT.sub('',out)
        inputs = [n for n in names if _CALC_INPUT.search(n) and (n==base or _CALC_INPUT.sub('',n)==base)]
        if not inputs:
            external = _folder_log_script(folder,real,names,job,scope,out,capture,started)
        elif len(inputs)!=1:
            raise ValueError('Ambiguous input')
        else:
            inp = inputs[0]
    if history and not job.get('path') and not (named and command):
        raise ValueError('Missing previous output and explicit script')
    if not job.get('started') and not (named and command and (capture or finished)):
        raise ValueError('Missing start time')
    if external is None:
        inpath, source = _log_sibling(folder,real,inp,scope)
    else:
        source = external
    target, info = _log_sibling(folder,real,out,scope)
    if not (source.st_size and info.st_size and started-1 <= info.st_mtime <= end+3 and
            source.st_mtime <= (job.get('started') or info.st_mtime)+3 and
            source.st_mtime <= info.st_mtime+1):
        raise ValueError('Calculation outside time window')
    if external is not None:
        if abs(info.st_mtime-capture)>3:
            raise ValueError('Folder log timing mismatch')
    elif not (named and command):
        if (not named and not capture or
                capture and abs(capture-info.st_mtime)>120 or
                not named and abs(source.st_mtime-(job.get('submittedAt') or started))>180):
            raise ValueError('Weak calculation evidence')
    tail = remote_tail(target)
    if tail.get('path') != target or tail.get('stamp') != _log_identity(info) or tail['size'] != info.st_size:
        raise ValueError('Log changed while reading')
    if not _CALC_HEADER.search(tail['text']):
        head, opened, _ = _rf_read(target,8192,True)
        if (_log_identity(info) != _log_identity(opened) or
                not _CALC_HEADER.search(head.decode('utf-8','replace'))):
            raise ValueError('Unrecognized calculation')
    if capture and _capture_evidence(job, folder, real, scope) != capture:
        raise ValueError('Changed PBS capture')
    if scope:
        scope.bind(tail,os.path.join(folder,out),target)
    tail['discovered'] = True
    return tail


def collect_reports(jobs, old, exclude=(), include=(), history=False):
    # All summaries are bounded and read from the logged-in user's own files.
    total = 0
    # Count all current PBS IDs first. Suppressing a report must never make
    # a current job look departed or read a prior run with the same ID.
    current = set(j['id'] for j in jobs)
    scope = _MonitorScope(exclude, include) if exclude or include else None
    if scope:
        jobs = [j for j in jobs if scope.accepts(j)]
        old = [j for j in old if scope.accepts(j)]
    batches = dict((j['id'], j) for j in old if j.get('batch'))
    reports = {}
    pool = [x for x in old if x['id'] not in current][:32] + jobs
    # Unknown commands in shared folders cannot be attributed by recency.
    occupied = {}
    for j in pool:
        if j.get('state') in ('queued', 'held'):
            continue
        folder = (j.get('workdir') or '').rstrip('/')
        occupied[folder] = occupied.get(folder,0)+1
    for j in pool:
        if total >= 3*1024*1024 or j.get('state') in ('queued', 'held'):
            continue
        try:
            source = j
            if (not j.get('path') and j['id'] in batches and j.get('workdir') and
                    j['workdir'].rstrip('/') == batches[j['id']]['workdir'].rstrip('/')):
                # The uploaded script writes this exact log, even if PBS has
                # changed the displayed job name or redirected its stdout.
                source = batches[j['id']]
            logical = source.get('path')
            tail = None
            if history:
                tail = _infer_calculation(j,scope,True)
                logical = tail.get('scopePath',tail['path'])
            elif (not source.get('batch') and logical and _PBS_CAPTURE.search(logical)):
                logical = ''
            path = logical
            if history:
                path = tail['path']
            elif logical and scope:
                logical, path = scope.previous(source)
            try:
                if not logical:
                    # job_log already resolved and checked each candidate.
                    current_job = j
                    if occupied.get((j.get('workdir') or '').rstrip('/'),0)>1:
                        current_job = dict(j, noDiscovery=True)
                    tail = job_log(current_job, scope)
                    path = tail['path']
                    logical = tail.get('scopePath', path)
                r = report_text(path, 32768)
                if tail and tail.get('discovered') and (
                        r.get('path') != path or tail.get('stamp') != r.get('stamp') or
                        tail.get('size') != r.get('size')):
                    continue
            except (OSError, IOError, ValueError):
                # A launcher failure may produce only the PBS output.
                if history or j['id'] not in batches or not j.get('stdout') or j['stdout'] == logical:
                    continue
                logical = j['stdout']
                path = scope.resolve(logical) if scope else logical
                r = report_text(path, 32768)
            if scope:
                scope.bind(r, logical, path)
            if j.get('started') and r['mtime'] + 180 < j['started']:
                continue
            total += len(r['packed'])+len(r.get('header',''))
            reports[j['id']] = r
        except Exception:
            pass
    return reports


def resolve_logs(request):
    old = request.get('old')
    if not isinstance(old,list) or len(old)>32 or len(set(j['id'] for j in old))!=len(old):
        raise ValueError('Invalid log check request')
    reports = collect_reports([],old,request.get('exclude',[]),request.get('include',[]),True)
    counts = {}
    for r in reports.values():
        counts[r['path']] = counts.get(r['path'],0)+1
    return dict((key,r) for key,r in reports.items() if counts[r['path']]==1)

