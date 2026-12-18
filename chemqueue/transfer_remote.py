"""One upload step in the single-request SSH worker. Python 2.6+, ASCII only."""
import base64
import binascii
import errno
import hashlib
import os
import re
import stat

# In the SSH program the file picker helpers are already in this namespace.
if '_rf_path' not in globals():
    from files_remote import _RF_PRIVATE, _rf_os, _rf_owned_dir, _rf_path, _rf_text


_TF_LIMIT = 1024 ** 3
_TF_BLOCK = 1024 ** 2
_TF_KEY = re.compile(br'-----BEGIN [^\r\n]{0,80}PRIVATE KEY-----|PuTTY-User-Key-File-', re.I)


def _tf_number(value):
    if not re.match(r'^(?:0|[1-9][0-9]{0,9})\Z', _rf_text(value)) or int(value) > _TF_LIMIT:
        raise ValueError('Invalid upload size')
    return int(value)


def _tf_folder(folder):
    path = _rf_text(folder).replace(os.sep, '/')
    if (not path or len(path.encode('utf-8')) > 4095 or re.search(r'[\\\x00-\x1f\x7f]', path)
            or (path.startswith('~') and path != '~' and not path.startswith('~/'))
            or any(p.startswith('.') or _RF_PRIVATE.search(p) for p in path.split('/'))):
        raise ValueError('Invalid upload directory')


def _tf_validate(folder, name, size):
    _tf_folder(folder)
    name = _rf_text(name)
    if (not name or name.startswith('.') or name.strip() != name
            or re.search(r'[/\\:\x00-\x1f\x7f]', name) or _RF_PRIVATE.search(name)
            or len(name.encode('utf-8')) > 255):
        raise ValueError('Invalid upload name')
    return _tf_number(size)


def _tf_block(text):
    try:
        encoded = _rf_text(text).encode('ascii')
        if not encoded or len(encoded) > ((_TF_BLOCK + 2) // 3) * 4:
            raise ValueError()
        raw = base64.b64decode(encoded)
        # validate=True is unavailable on older Python versions.
        if not raw or len(raw) > _TF_BLOCK or base64.b64encode(raw) != encoded:
            raise ValueError()
        return raw
    except (TypeError, ValueError, binascii.Error):
        raise ValueError('Invalid upload chunk')


def _tf_stamp(info):
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_nlink != 1 or (os.name == 'posix' and info.st_mode & 63)):
        raise ValueError('Invalid upload temporary file')
    return '%s-%s' % (info.st_dev, info.st_ino)


def _tf_digest(fd, size):
    os.fsync(fd)
    os.lseek(fd, 0, os.SEEK_SET)
    digest = hashlib.sha256()
    tail = b''
    while size:
        data = os.read(fd, min(size, _TF_BLOCK))
        if not data:
            raise ValueError('Upload verification failed')
        if _TF_KEY.search(tail + data):
            raise ValueError('Private key upload blocked')
        tail = (tail + data)[-128:]
        digest.update(data)
        size -= len(data)
    return digest.hexdigest()


def _tf_step(req, root, folder, size):
    global _write_started
    op = req['op']
    dest = _rf_os(os.path.join(root, req['name']))
    part = _rf_os(os.path.join(root, '.cq-' + req['token'] + '.part'))
    path = os.path.join(folder, req['name'])
    flags = (os.O_RDWR | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
             | getattr(os, 'O_NONBLOCK', 0))
    if op == 'uploadBegin':
        if os.path.lexists(dest):
            raise ValueError('Upload destination exists')
        _write_started = True
        fd = os.open(part, flags | os.O_EXCL | os.O_CREAT, 384)  # 0600
        try:
            return dict(stamp=_tf_stamp(os.fstat(fd)), path=path)
        finally:
            os.close(fd)

    stamp = req['stamp']
    if op == 'uploadCheck':
        # A lost reply after publication must never cause a second upload.
        # Only the inode we created with uploadBegin can satisfy this check.
        if _tf_stamp(os.lstat(dest)) != stamp:
            raise ValueError('Upload receipt mismatch')
        fd = os.open(dest, flags)
        try:
            before = os.fstat(fd)
            if _tf_stamp(before) != stamp or before.st_size != size:
                raise ValueError('Upload receipt mismatch')
            digest = _tf_digest(fd, size)
            after = os.lstat(dest)
            if (_tf_stamp(after) != stamp or after.st_size != size or after.st_mtime != before.st_mtime
                    or digest != req['sha256']):
                raise ValueError('Upload receipt mismatch')
            return dict(path=path, size=size, sha256=digest)
        finally:
            os.close(fd)
    if _tf_stamp(os.lstat(part)) != stamp:
        raise ValueError('Invalid upload temporary file')
    fd = os.open(part, flags | os.O_APPEND)
    try:
        if os.name == 'posix' and op in ('uploadAbort','uploadFinish'):
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = os.fstat(fd)
        if _tf_stamp(info) != stamp:
            raise ValueError('Invalid upload temporary file')
        if op == 'uploadAbort':
            if _tf_stamp(os.lstat(part)) != stamp:
                raise ValueError('Invalid upload temporary file')
            _write_started = True
            if os.name != 'posix':
                os.close(fd)
                fd = None
            os.unlink(part)
            return True
        if op == 'uploadChunk':
            data = _tf_block(req['data'])
            if info.st_size != _tf_number(req['offset']) or info.st_size + len(data) > size:
                raise ValueError('Invalid upload offset')
            _write_started = True
            written = 0
            while written < len(data):
                n = os.write(fd, data[written:])
                if not n:
                    raise ValueError('Upload write failed')
                written += n
            return dict(received=info.st_size + written)
        if op != 'uploadFinish' or info.st_size != size:
            raise ValueError('Upload incomplete')
        digest = _tf_digest(fd, size)
        current = os.lstat(part)
        if digest != req['sha256'] or _tf_stamp(current) != stamp or current.st_size != size:
            raise ValueError('Upload verification failed')
        # link(2) publishes the verified inode only if the name is still free.
        # Do not fall back to rename, which replaces existing files on Linux.
        _write_started = True
        try:
            os.link(part, dest)
        except OSError as exc:
            if exc.errno == errno.EEXIST:
                raise ValueError('Upload destination exists')
            raise
    finally:
        if fd is not None:
            os.close(fd)
    os.unlink(part)
    return dict(path=path, size=size, sha256=digest)


def transfer_upload(request):
    size = _tf_validate(request['folder'], request['name'], request['size'])
    if not re.match(r'^[0-9a-f]{32}\Z', _rf_text(request['token'])):
        raise ValueError('Invalid upload token')
    folder = _rf_path(request['folder'])
    _tf_folder(folder)
    # The picker returns canonical directory names. Do not silently redirect a
    # write if one of those directories has since been replaced by a symlink.
    home = os.path.expanduser(_rf_os(u'~'))
    requested = os.path.join(home, os.path.expanduser(_rf_os(request['folder'])))
    if (os.path.normcase(os.path.normpath(requested)) != os.path.normcase(_rf_os(folder))
            or not _rf_owned_dir(folder)):
        raise ValueError('Invalid upload directory')
    if os.name != 'posix':
        return _tf_step(request, folder, folder, size)
    # Pin the directory for the whole operation even if a pathname changes.
    # Older Linux Python versions have no dir_fd keyword.
    flags = (os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
             | getattr(os, 'O_NONBLOCK', 0))
    fd = os.open(_rf_os(folder), flags)
    try:
        root = u'/proc/self/fd/%d' % fd
        current = os.fstat(fd)
        if (not stat.S_ISDIR(current.st_mode) or current.st_uid != os.getuid()
                or os.readlink(_rf_os(root)) != _rf_os(folder)):
            raise ValueError('Invalid upload directory')
        return _tf_step(request, root, folder, size)
    finally:
        os.close(fd)
