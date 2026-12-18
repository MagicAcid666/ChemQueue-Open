"""Independent, account-bound uploads. The browser never chooses a staging path."""
import hashlib
import posixpath
import secrets
import threading

from transfer_remote import _TF_KEY, _tf_block, _tf_number, _tf_validate
from connection import RemoteError, Unreachable


_LOCK = threading.Lock()
_ERRORS = {
    'Invalid upload directory': '请选择本人拥有的可见目录，路径中不能包含隐藏或敏感目录。',
    'Invalid upload name': '请检查文件名。不能上传隐藏文件、密钥、凭据或含路径的文件名。',
    'Invalid upload size': '单个文件最大支持 1 GiB，请核对文件大小。',
    'Invalid upload chunk': '上传分块无效，每块最多 1 MiB。',
    'Invalid upload offset': '上传进度不一致，请重新选择文件。',
    'Invalid upload temporary file': '临时文件已变化，已停止上传。',
    'Upload destination exists': '目标目录中已存在同名文件或目录，未覆盖。请改名后重试。',
    'Upload verification failed': '上传校验失败，请核对原文件后重试。',
    'Upload incomplete': '文件尚未传完，请重试。',
    'Private key upload blocked': '检测到私钥内容，已停止上传。',
}


class _Upload:
    def __init__(self, app, body):
        self.user = body['user']
        self.account = app.accounts[self.user]
        self.demo = app.demo
        self.folder = body.get('folder', '')
        self.name = body.get('name', '')
        self.size = _tf_validate(self.folder, self.name, body.get('size', ''))
        self.token = secrets.token_hex(16)
        self.stamp = None
        self.path = posixpath.join(self.folder, self.name)
        self.lock = threading.Lock()
        self.received = 0
        self.digest = hashlib.sha256()
        self.tail = b''

    def call(self, op, **fields):
        return self.account.call(op, dict(fields, token=self.token, stamp=self.stamp,
                                          folder=self.folder, name=self.name, size=str(self.size)))

    def check_demo(self):
        demo = self.demo
        folder = demo._path(self.user, self.folder)
        if folder not in demo._dirs:
            raise ValueError('Invalid upload directory')
        self.path = posixpath.join(folder, self.name)
        if self.path in demo._files or self.path in demo._dirs:
            raise ValueError('Upload destination exists')

    def begin(self):
        if self.demo:
            with self.demo._lock:
                self.check_demo()
        else:
            result = self.call('uploadBegin')
            self.stamp = result['stamp']
            self.path = result['path']
        return dict(token=self.token)

    def chunk(self, body):
        data = body.get('data', '')
        raw = _tf_block(data)
        end = self.received + len(raw)
        if _tf_number(body.get('offset', '')) != self.received or end > self.size:
            raise ValueError('Invalid upload offset')
        # Check the boundary too, even when the browser sends very small blocks.
        sample = self.tail + raw
        if _TF_KEY.search(sample):
            raise ValueError('Private key upload blocked')
        if not self.demo:
            reply = self.call('uploadChunk', data=data, offset=str(self.received))
            if reply['received'] != end:
                raise ValueError('Invalid upload offset')
        self.tail = sample[-128:]
        self.digest.update(raw)
        self.received = end
        return dict(received=end)

    def finish(self):
        if self.received != self.size:
            raise ValueError('Upload incomplete')
        digest = self.digest.hexdigest()
        result = dict(path=self.path, size=self.size, sha256=digest)
        if self.demo:
            with self.demo._lock:
                self.check_demo()
                self.demo._files[self.path] = ('file', '', '')
                self.demo.__dict__.setdefault('_upload_sizes', {})[self.path] = self.size
        else:
            try:
                receipt=self.call('uploadFinish',sha256=digest)
            except (RemoteError,Unreachable,TimeoutError) as exc:
                if str(exc) in _ERRORS:
                    raise
                try:
                    receipt=self.call('uploadCheck',sha256=digest)
                except Exception:
                    raise exc
            if receipt != result:
                raise ValueError('Upload verification failed')
        return result

    def abort(self):
        if self.stamp:
            self.call('uploadAbort')
        return True


def _handle(services, op, body):
    app = services.app
    user = body.get('user')
    if user not in app.accounts:
        raise ValueError('请选择目标账号。')
    if op not in ('uploadBegin', 'uploadChunk', 'uploadFinish', 'uploadAbort'):
        raise ValueError('无效的上传操作。')
    with _LOCK:
        uploads = services.__dict__.setdefault('_uploads', {})
        if op == 'uploadBegin':
            if services.stopped.is_set():
                raise ValueError('正在退出，无法开始上传。')
            task = _Upload(app, body)
            uploads[task.token] = task
        else:
            task = uploads.get(body.get('token'))
            if task is None and op == 'uploadAbort':
                return True
            if not task or task.user != user:
                raise ValueError('上传已结束或账号不匹配。')

    # Serialize just this file. Separate accounts can continue to transfer.
    with task.lock:
        with _LOCK:
            if uploads.get(task.token) is not task:
                if op == 'uploadAbort':
                    return True
                raise ValueError('上传已结束。')
        try:
            if op == 'uploadBegin':
                return task.begin()
            if op == 'uploadChunk':
                return task.chunk(body)
            result = task.abort() if op == 'uploadAbort' else task.finish()
        except Exception as exc:
            if op != 'uploadAbort':
                try:
                    task.abort()
                except Exception:
                    pass  # Preserve the first failure, especially on disconnect.
            with _LOCK:
                uploads.pop(task.token, None)
            if op == 'uploadFinish':
                app.entry(user, 'upload', task.path, _ERRORS.get(str(exc), '上传未确认，请核对目录。'), False)
            raise
        with _LOCK:
            uploads.pop(task.token, None)
        if op == 'uploadFinish':
            app.entry(user, 'upload', task.path, '%d B · SHA-256 %s' % (task.size, result['sha256']), True)
        return result


def handle(services, op, b):
    try:
        return _handle(services, op, b)
    except Exception as exc:
        if str(exc) in _ERRORS:
            raise ValueError(_ERRORS[str(exc)]) from exc
        raise


def close(services, user=None):
    """Best-effort cancellation before logout or application shutdown."""
    with _LOCK:
        pending = list(getattr(services, '_uploads', {}).values())
    for task in pending:
        if user is None or task.user == user:
            try:
                handle(services, 'uploadAbort', dict(user=task.user, token=task.token))
            except Exception:
                pass
