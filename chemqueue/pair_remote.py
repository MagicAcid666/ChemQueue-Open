"""Verify an archived ChemQueue pipeline before importing its stage energies."""
import base64
import hashlib
import json
import posixpath
import re
import threading

import batches
import dispatch
from connection import RemoteError
from transition import LIMIT


_GATE = threading.Lock()
_STAGES = ('opt', 'freq', 'sp')
_FOLDER = re.compile(r'LQ_[0-9a-f]{16}_([A-Za-z][A-Za-z0-9_]{0,14})')


def _receipt(s, b, *, allow_freq=False):
    """Resolve paths only from a matched receipt, never from a UI path."""
    db = s.ledger
    folder = b['folder']
    with db.lock, db.db:
        row = db.db.execute("""SELECT i.file,i.run,b.settings FROM batch_items i
            JOIN batches b ON b.id=i.batch
            WHERE i.batch=? AND i.folder=? AND i.state='accepted' AND i.moved IS NULL""",
            (b['batch'], folder)).fetchone()
        if not row or not row['run']:
            raise ValueError('请先在批次记录中核对原作业的入队回执和运行标识。')
        settings = json.loads(row['settings'])
        spec = json.loads(settings.get('pipeline') or '{}')
        if (spec.get('end') != 'sp' and not (allow_freq and spec.get('end') == 'freq')) or spec.get('target') not in ('min', 'ts'):
            raise ValueError('请选择包含优化、频率和单点的完整多步计算。')
        j = batches._job(s, b)
    identity = {k: j[k] for k in ('user', 'id', 'runKey')}
    if (settings.get('user') != j['user'] or j['user'] not in s.app.accounts
            or any(k in b and b[k] != v for k, v in identity.items())):
        raise ValueError('作业账号、编号或运行标识与所选记录不一致。')
    r = j['report']
    if (j['active'] or j['flag'] != 'normal' or r.get('status') != 'normal'
            or j.get('exitStatus') not in (None, 0)):
        raise ValueError('请先刷新队列，确认作业已离队且正常结束。')
    directory = j.get('workdir', '').rstrip('/')
    stem = _FOLDER.fullmatch(folder)[1]
    main = posixpath.join(directory, stem+'.log')
    if (not directory.startswith('/') or posixpath.normpath(directory) != directory
            or posixpath.basename(directory) != folder or r.get('sourceConflict')
            or r.get('path') != main or j.get('batchLog', main) != main):
        raise ValueError('主日志或作业目录与原批次不匹配，请核对来源。')
    return dict(job=identity, workdir=directory, stem=stem, target=spec['target'],
                stages=_STAGES if spec['end']=='sp' else _STAGES[:2],
                name=row['file'].rsplit('.', 1)[0].strip() or stem,
                main=main, stamp=r.get('stamp'), size=r.get('size'))


def _status(s, b, receipt):
    status = dispatch._status(s, b)
    if status['workdir'].rstrip('/') != receipt['workdir'] or status.get('job') != receipt['job']:
        raise ValueError('阶段进度与原批次的作业或目录不一致。')
    steps = status['steps']
    if ([(x['key'], x['state']) for x in steps] != [(k, 'OK') for k in (*receipt['stages'], 'archive')]
            or any(a['time'] > b['time'] for a, b in zip(steps, steps[1:]))):
        raise ValueError('需要全部计算阶段和归档依次通过，请核对阶段进度。')
    if b.get('manifest', status['manifestSha256']) != status['manifestSha256']:
        raise ValueError('归档清单与预览时不一致，请刷新阶段进度。')
    return status


def _read(s, account, path, digest):
    """Read one bounded stage log into memory, pinning identity on every block."""
    name = posixpath.basename(path)
    data = bytearray()
    stamp = size = None
    while True:
        if s.stopped.is_set():
            raise ValueError('程序正在退出，能量配对已停止。')
        try:
            part = account.call('resultPart', dict(path=path, offset=str(len(data))))
        except RemoteError as exc:
            raise ValueError(f'{name} 缺失或无法完整读取，请核对远程目录。') from exc
        if not data:
            stamp, size = part.get('stamp'), part.get('size')
            if type(size) is not int or not 0 < size <= LIMIT:
                raise ValueError(f'{name} 为空或超过 48 MiB，请核对文件大小。')
        if (not stamp or part.get('name') != name or part.get('offset') != len(data)
                or part.get('size') != size or part.get('stamp') != stamp):
            raise ValueError(f'{name} 的文件标识或数据块已变化，请重新读取。')
        try:
            chunk = base64.b64decode(part.get('data'), validate=True)
        except (ValueError, TypeError):
            raise ValueError(f'{name} 的数据块无效。') from None
        if not chunk or len(data)+len(chunk) > size:
            raise ValueError(f'{name} 的数据块缺失或超出文件长度。')
        data.extend(chunk)
        if len(data) == size:
            break
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f'{name} 的 SHA-256 与归档清单不一致，请核对文件是否被替换。')
    return bytes(data), (size, stamp)


def _verify_file(account, path, size, stamp):
    # Passing "log" (not a job name) makes jobFiles return this exact
    # .opt.log/.freq.log/.sp.log and the resolved path, including its inode.
    try:
        files = account.call('jobFiles', dict(log=path))['files']
    except RemoteError as exc:
        raise ValueError(f'无法再次核对 {posixpath.basename(path)}。') from exc
    if not any(f.get('kind') == 'log' and f.get('path') == path
               and f.get('size') == size and f.get('stamp') == stamp for f in files):
        raise ValueError(f'{posixpath.basename(path)} 的来源、大小或文件标识已变化，请重新读取。')


def _absent(account, receipt):
    if account.call('dispatchAbsent', dict(ids=[receipt['job']['id']])) is not True:
        raise ValueError('PBS 仍显示此作业，请刷新队列并确认离队。')


def archive_logs(s,job):
    """Enumerate only receipt-bound, fully archived stages, never guessed siblings."""
    folder=posixpath.basename((job.get('workdir') or '').rstrip('/'))
    if not _FOLDER.fullmatch(folder):
        return []
    db=s.ledger
    with db.lock:
        if not db.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='batch_items'").fetchone():
            return []
        row=db.db.execute("""SELECT i.batch,b.settings FROM batch_items i JOIN batches b ON i.batch=b.id
            WHERE i.folder=? AND i.job_id=? AND b.u=? AND i.state='accepted' AND i.moved IS NULL""",
            (folder,job['id'],job['user'])).fetchone()
    if not row or not json.loads(row['settings']).get('pipeline'):
        return []
    b={k:job[k] for k in ('user','id','runKey')}
    b.update(folder=folder,batch=str(row['batch']))
    receipt=_receipt(s,b,allow_freq=True)
    account=s.app.accounts[job['user']]
    _absent(account,receipt)
    status=_status(s,b,receipt)
    hashes={f['name']:f['sha256'] for f in status['files']}
    return [dict(name=name,path=posixpath.join(receipt['workdir'],name),kind='log',
                 expectedHash=hashes[name],receipt=dict(b,manifest=status['manifestSha256']))
            for name in (receipt['stem']+'.'+stage+'.log' for stage in receipt['stages'])]


def verify_archive_log(s,job,entry):
    """Revalidate the original receipt, manifest and file before local publication."""
    b=entry['receipt']
    receipt=_receipt(s,b,allow_freq=True)
    if any(receipt['job'][key]!=job[key] for key in receipt['job']):
        raise ValueError('作业来源已变化。')
    _status(s,b,receipt)
    _verify_file(s.app.accounts[job['user']],entry['path'],entry['size'],entry['stamp'])


def read_conformer(s,b):
    """Only select a geometry stage by its role, never accept a path from the caller."""
    if (s.app.demo or not _FOLDER.fullmatch(b.get('folder',''))
            or not re.fullmatch('[1-9][0-9]{0,18}',b.get('batch',''))
            or not re.fullmatch('[a-f0-9]{64}',b.get('manifest','')) or b.get('stage') not in ('freq','opt')):
        raise ValueError('请核对多步配对的来源、阶段和归档清单。')
    batches._init(s.ledger)
    receipt=_receipt(s,b)
    account=s.app.accounts[receipt['job']['user']]
    _absent(account,receipt)
    status=_status(s,b,receipt)
    name=receipt['stem']+'.'+b['stage']+'.log'
    digest={f['name']:f['sha256'] for f in status['files']}[name]
    if digest!=b.get('sha256'):
        raise ValueError('原始阶段日志的指纹与当前方案不一致。')
    path=posixpath.join(receipt['workdir'],name)
    raw,(size,stamp)=_read(s,account,path,digest)
    _verify_file(account,path,size,stamp)
    if receipt['stamp'] and receipt['size'] is not None:
        _verify_file(account,receipt['main'],receipt['size'],receipt['stamp'])
    if _status(s,b,receipt)!=status or _receipt(s,b)!=receipt:
        raise ValueError('读取期间阶段记录发生变化，请重新核对。')
    _absent(account,receipt)
    return name,raw


def load(services, b):
    """Read opt/freq/sp from one run and return a source with no log contents."""
    import energy_pair
    if (services.app.demo or not _FOLDER.fullmatch(b.get('folder', ''))
            or not re.fullmatch('[1-9][0-9]{0,18}', b.get('batch', ''))):
        raise ValueError('请选择已完成的真实多步作业。')
    if not _GATE.acquire(False):
        raise ValueError('正在核对另一份多步计算，请稍后再试。')
    try:
        batches._init(services.ledger)
        receipt = _receipt(services, b)
        account = services.app.accounts[receipt['job']['user']]
        _absent(account, receipt)
        status = _status(services, b, receipt)
        hashes = {f['name']: f['sha256'] for f in status['files']}
        directory = receipt['workdir']
        names = {key: receipt['stem']+'.'+key+'.log' for key in _STAGES}
        logs, metadata = [], {}
        for name in names.values():
            path = posixpath.join(directory, name)
            raw, metadata[path] = _read(services, account, path, hashes[name])
            logs.append(raw)
        source = energy_pair.combine(receipt['name'], *logs, receipt['target'])
        if receipt['stamp'] and receipt['size'] is not None:
            metadata[receipt['main']] = (receipt['size'], receipt['stamp'])
        for path, (size, stamp) in metadata.items():
            _verify_file(account, path, size, stamp)
        if status != _status(services, b, receipt):
            raise ValueError('核对过程中阶段记录或归档清单已变更。')
        _absent(account, receipt)
        if services.stopped.is_set() or _receipt(services, b) != receipt:
            raise ValueError('读取期间作业记录已变化，请重新打开批次核对。')
        for key, name in names.items():
            source['pair'][key]['name'] = name
        source['pair']['remote'] = dict(batch=b['batch'], folder=b['folder'],
                                        workdir=directory, manifest=status['manifestSha256'])
        source.update(job=receipt['job'], origin='多步配对')
        return source
    finally:
        _GATE.release()
