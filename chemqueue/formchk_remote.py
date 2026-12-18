"""Run the installed Gaussian formatter on a selected account-owned checkpoint."""
import errno
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time

if '_rf_path' not in globals():
    from files_remote import _rf_path, _rf_text, _rf_os, _rf_owned_dir, _RF_PRIVATE

_FORMCHK = next((os.path.join(p,'formchk') for p in os.environ.get('PATH','').split(os.pathsep)
                 if os.path.isabs(p) and os.path.isfile(os.path.join(p,'formchk'))
                 and os.access(os.path.join(p,'formchk'),os.X_OK)), '')


def _chk_names(request):
    path, name = request['path'], request['name']
    if (not path.startswith('/') or not path.lower().endswith('.chk')
            or not os.path.basename(path)[:-4] or _RF_PRIVATE.search(os.path.basename(path))
            or not name.lower().endswith('.fchk') or name.startswith('.')
            or name != name.strip() or _RF_PRIVATE.search(name) or len(name.encode('utf8')) > 255
            or re.search(r'[/\\\x00-\x1f\x7f:*?"<>|]', name)):
        raise ValueError('Invalid checkpoint name')


def _chk_signature(info):
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_nlink != 1 or info.st_size == 0):
        raise ValueError('Invalid checkpoint file')
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime)


def _chk_run(stage):
    # Both basenames are fixed. No argument is interpreted by a shell.
    devnull = open(os.devnull, 'r+b')
    try:
        p = subprocess.Popen([_FORMCHK, 'source.chk', 'result.fchk'], cwd=stage,
                             stdin=devnull, stdout=devnull, stderr=devnull, close_fds=True)
        deadline = time.time()+150
        while p.poll() is None:
            if time.time() >= deadline:
                p.kill()
                p.wait()
                raise ValueError('Checkpoint timeout')
            time.sleep(.15)
        if p.returncode:
            raise ValueError('Checkpoint conversion failed')
    finally:
        devnull.close()


def convert_checkpoint(request):
    global _write_started
    _chk_names(request)
    path = _rf_path(request['path'])
    folder = os.path.dirname(path)
    if path != request['path'] or not _rf_owned_dir(folder):
        raise ValueError('Invalid checkpoint file')
    if not os.path.isfile(_FORMCHK) or not os.access(_FORMCHK, os.X_OK):
        raise ValueError('Missing formchk')
    src = _rf_os(path)
    target = os.path.join(folder, request['name'])
    dest = _rf_os(target)
    if os.path.lexists(dest):
        raise ValueError('Checkpoint destination exists')
    try:
        before = _chk_signature(os.lstat(src))
        if before[2]!=int(request['size']) or abs(before[3]-float(request['mtime']))>.001:
            raise ValueError('Checkpoint changed')
        _write_started = True
        stage = tempfile.mkdtemp(prefix=_rf_os(u'.cq-format-'), dir=_rf_os(folder))
        alias = os.path.join(stage, _rf_os(u'source.chk'))
        output = os.path.join(stage, _rf_os(u'result.fchk'))
        try:
            # Some formatter builds open the checkpoint for writing. Give the
            # program only a private copy with a short, predictable basename.
            fd=os.open(src,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_NONBLOCK',0)|getattr(os,'O_BINARY',0))
            with os.fdopen(fd,'rb') as original:
                if _chk_signature(os.fstat(original.fileno()))!=before:
                    raise ValueError('Checkpoint changed')
                with open(alias,'wb') as duplicate:
                    shutil.copyfileobj(original,duplicate,1024*1024)
            if os.path.getsize(alias)!=before[2] or before!=_chk_signature(os.lstat(src)):
                raise ValueError('Checkpoint changed')
            _chk_run(stage)
            if before != _chk_signature(os.lstat(src)):
                raise ValueError('Checkpoint changed')
            if not os.path.lexists(output):
                raise ValueError('Checkpoint conversion failed')
            info = os.lstat(output)
            _chk_signature(info)
            with open(output,'rb') as stream:
                if b'Number of atoms' not in stream.read(8192):
                    raise ValueError('Checkpoint conversion failed')
            os.chmod(output,384)
            try:
                os.link(output,dest)
            except OSError as exc:
                if exc.errno==errno.EEXIST:
                    raise ValueError('Checkpoint destination exists')
                raise
            return dict(path=target, size=info.st_size)
        finally:
            for item in (alias,output):
                if os.path.lexists(item):
                    os.unlink(item)
            os.rmdir(stage)
    except OSError:
        raise ValueError('Cannot access checkpoint or destination')

