"""Read-only Linux file picker and log viewer (also works on Python 2.7)."""

import heapq
import os
import re
import stat


_RF_MAX = 48 * 1024
_RF_LOG = re.compile(
    r"(?:^|\.)(?:out|log|txt|err|stdout|stderr|gout|orcaout|lis|lst|output)"
    r"(?:[._-]\d+)?$|\.[oe]\d+(?:\[\d*\])?(?:[-._][\w.-]+)?$"
    r"|^(?:OSZICAR|OUTCAR|REPORT)$", re.I)
_RF_SCRIPT = re.compile(r"(?:^|\.)(?:pbs|slurm|sbatch|sh|bash|csh|tcsh|ksh|job|qsub|run)$", re.I)
_RF_DATA = re.compile(
    r"\.(?:xyz|mol|mol2|sdf|chk|fchk|cub|cube|wfn|wfx|molden|gbw|hess|gjf|inp|pdb|csv|dat|trj|traj|engrad"
    r"|cif|smi|pqr|mae|fch|rwf|wfnx|comf|zmat|coord|car|cml|gro|dcd|xtc|trr|top|itp|prmtop|rst7"
    r"|json|tsv|npy|npz|h5|hdf5|md|pdf|png|jpg|jpeg|tiff?|zip|gz|tgz|bz2|tar|xz|7z)$", re.I)
_RF_PRIVATE = re.compile(
    r"(?:^|[._-])(?:id_rsa|id_ed25519|id_ecdsa|id_dsa|authorized_keys|known_hosts"
    r"|pem|key|p12|pfx|ppk|credentials?|passwords?|passwd|shadow|secrets?|tokens?"
    r"|private[_-]?key|api[_-]?key|cookies?)(?:[._-]|$)", re.I)


def _rf_text(value):
    if isinstance(value, bytes):
        return value.decode('utf-8')
    if not isinstance(value, type(u'')):
        raise ValueError('Expected a file path.')
    return value


def _rf_os(path):
    # SSH noninteractive sessions may use an ASCII locale.
    return path.encode('utf-8') if os.name == 'posix' else path


def _rf_visible(path):
    return (not re.search(r'[\x00-\x1f\x7f]', path) and
            not any(s.startswith('.') and s != '.' for s in path.split(os.sep)))


def _rf_path(path):
    path = _rf_text(path)
    home = _rf_text(os.path.expanduser(_rf_os(u'~')))
    if not path or path == '~':
        path = home
    elif path.startswith('~/'):
        path = os.path.join(home, path[2:].lstrip('/'))
    elif path.startswith('~'):
        raise ValueError('Only the current home directory is supported.')
    elif not os.path.isabs(path):
        path = os.path.join(home, path)
    if not _rf_visible(path):
        raise ValueError('Hidden paths and parent traversal are not allowed.')
    path = _rf_text(os.path.realpath(_rf_os(path)))
    if not _rf_visible(path):
        raise ValueError('Hidden paths are not allowed.')
    return path


def _rf_owned_dir(path):
    if not path or os.path.dirname(path) == path:
        return False
    try:
        info = os.lstat(_rf_os(path))
        return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
    except OSError:
        return False


def _rf_kind(name):
    if _RF_LOG.search(name):
        return 'log'
    if _RF_SCRIPT.search(name):
        return 'script'
    return 'file'


def _rf_entries(path, exact_name=None):
    for raw in (os.listdir(_rf_os(path)) if exact_name is None else [exact_name]):
        try:
            name = _rf_text(raw)
            if not _rf_visible(name) or _RF_PRIVATE.search(name):
                continue
            full = os.path.join(path, name)
            info = os.lstat(_rf_os(full))
        except (OSError, UnicodeError):
            continue
        isdir = stat.S_ISDIR(info.st_mode)
        if info.st_uid != os.getuid() or not (isdir or stat.S_ISREG(info.st_mode)):
            continue
        yield dict(name=name, path=full, dir=isdir, mtime=info.st_mtime,
                   size=None if isdir else info.st_size,
                   kind='dir' if isdir else _rf_kind(name))


def _rf_sort(entry):
    name = entry['name']
    parts = re.split(r'([0-9]+)', name.lower())
    return (not entry['dir'], [int(s) if i % 2 else s for i, s in enumerate(parts)], name)


def remote_browse(path, match_file=False):
    original = _rf_text(path)
    path = _rf_path(path)
    if not _rf_owned_dir(path):
        if match_file:
            parent, name = os.path.split(path)
            # A path lookup is limited to a single visible entry, with the
            # same ownership and file type checks as the directory listing.
            if (name and os.path.basename(original) == name and _rf_owned_dir(parent)):
                items = list(_rf_entries(parent, name))
                if items and not items[0]['dir']:
                    return dict(path=path, parent=parent, items=items, truncated=False)
            raise ValueError('Choose a visible file or directory owned by this account.')
        raise ValueError('Choose an existing directory owned by this account.')
    parent = os.path.dirname(path)
    if path == _rf_path('~') or not _rf_owned_dir(parent):
        parent = ''
    try:
        items = heapq.nsmallest(501, _rf_entries(path), key=_rf_sort)
    except OSError:
        raise ValueError('Cannot read this directory.')
    return dict(path=path, parent=parent, items=items[:500], truncated=len(items) > 500)


def _rf_read(path, limit=_RF_MAX, first=False):
    # Never block on a FIFO, follow a replaced link, or read before checking the fd.
    raw = _rf_os(path)
    info = os.lstat(raw)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
        raise ValueError('Only regular logs owned by this account can be viewed.')
    fd = os.open(raw, os.O_RDONLY | getattr(os, 'O_BINARY', 0) |
                 getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    try:
        cur = os.fstat(fd)
        if (not stat.S_ISREG(cur.st_mode) or cur.st_uid != os.getuid() or
                cur.st_nlink != 1 or cur.st_dev != info.st_dev or cur.st_ino != info.st_ino):
            raise ValueError('The file changed. Please reopen it.')
        head = os.read(fd, 4096)
        start = 0 if first else max(0, cur.st_size - limit)
        os.lseek(fd, start, os.SEEK_SET)
        data = os.read(fd, limit)
    finally:
        os.close(fd)
    sample = head + data
    if re.search(br'[\x00-\x06\x0e-\x1a\x1c-\x1f]', sample):
        raise ValueError('Binary files cannot be viewed.')
    if re.search(br'-----BEGIN [^\r\n]*PRIVATE KEY|PuTTY-User-Key-File-', sample, re.I):
        raise ValueError('Private keys cannot be viewed.')
    return data, cur, bool(start)


def remote_tail(path):
    path = _rf_path(path)
    name = os.path.basename(path)
    if _rf_kind(name) != 'log' or _RF_PRIVATE.search(name):
        raise ValueError('Choose a log or calculation output file.')
    if not _rf_owned_dir(os.path.dirname(path)):
        raise ValueError('Choose a log in a directory owned by this account.')
    try:
        data, info, clipped = _rf_read(path)
    except (IOError, OSError):
        raise ValueError('Log missing or unreadable. PBS may copy it after the job ends.')
    lines = data.splitlines(True)
    if len(lines) > 160:
        clipped = True
        data = b''.join(lines[-160:])
    # A byte-limited read may start part-way through a multibyte character.
    for encoding in ('utf-8-sig', 'gb18030'):
        for skip in range(4 if clipped and len(data) == _RF_MAX else 1):
            try:
                text = data[skip:].decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            continue
        break
    else:
        text = data.decode('utf-8', 'replace')
    encoded = text.encode('utf-8')
    if len(encoded) > _RF_MAX:
        text = encoded[-_RF_MAX:].decode('utf-8', 'ignore')
        clipped = True
    return dict(path=path, text=text, size=info.st_size, mtime=info.st_mtime,
                stamp='%s-%s-%s' % (info.st_dev, info.st_ino, info.st_mtime),
                truncated=clipped)
