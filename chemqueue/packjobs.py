"""One cancellable, read-only project download per desktop application."""
import base64
import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import secrets
import shutil
import threading

import chem
from state import unpack

_KINDS = {'input': '输入', 'log': '日志', 'structure': '结构'}
_GATE = threading.Lock()


class _Stopped(Exception):
    pass


def _name(value, limit=36):
    # Always used after a fixed, non-reserved prefix.
    value = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', '_', str(value))
    return value.strip(' .')[:limit].rstrip(' .') or '未命名'


def _csv(value):
    value = str(value)
    return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value


def _error(exc):
    if isinstance(exc, OSError):
        if exc.errno == 28:
            return '本机剩余空间不足。'
        return '本机文件读写失败，请检查下载目录、路径长度和可用空间。'
    return str(exc)[:240] or '文件读取失败。'


def _eligible(j, unknown):
    if j['active'] and j.get('state') != 'completed':
        return False
    return (j.get('flag') in ('error', 'normal') or j.get('state') == 'completed'
            or (unknown and j.get('flag') == 'unknown'))


class _Pack:
    def __init__(self, services, body):
        jobs = json.loads(body['jobs'])
        kinds = json.loads(body.get('types', '["input","log","structure"]'))
        if not isinstance(kinds, list) or not kinds or any(k not in _KINDS for k in kinds):
            raise ValueError('请选择要下载的文件类型。')
        if not isinstance(jobs, list) or not jobs:
            raise ValueError('请选择已结束的作业。')
        self.refs = []
        seen = set()
        for item in jobs:
            if not isinstance(item, dict) or not all(isinstance(item.get(k), str)
                                                     for k in ('user', 'id', 'runKey')):
                raise ValueError('所选作业信息无效。')
            ref = {k: item[k] for k in ('user','id','runKey')}
            key = (ref['user'], ref['id'])
            if key not in seen:
                self.refs.append(ref)
                seen.add(key)
        self.services = services
        self.demo = bool(services.app.demo)
        self.types = [k for k in _KINDS if k in kinds]
        self.unknown = body.get('includeUnknown') == 'true'
        self.cancel = threading.Event()
        self.lock = threading.RLock()
        self.root = None
        self.writer = None
        self.folder = ''
        self.project = body.get('project') or '全部项目'
        if not self.demo:
            folder = services.ledger.prefs.get('folder')
            if not folder or not Path(folder).is_absolute() or not Path(folder).is_dir():
                raise ValueError('请在设置中选择可用的本地下载目录。')
            self.root = Path(folder).resolve(strict=True)
        self.state = dict(token=secrets.token_hex(12), running=True, cancelled=False,
                          total=len(self.refs), done=0, current='', folder='', saved=0,
                          transferred=0, failed=0, missing=0, rows=[], demo=self.demo,
                          problem='', project=self.project)

    def check(self):
        if self.cancel.is_set() or self.services.stopped.is_set():
            raise _Stopped()

    def current_job(self, ref):
        job = self.services.job_record(ref)
        if not _eligible(job,self.unknown):
            raise ValueError('作业尚未结束，或需要勾选“包含待核实”。')
        if job['report'].get('sourceConflict'):
            raise ValueError('计算日志已被替换，请先在远程文件中核对。')
        return job

    def snapshot(self):
        with self.lock:
            return dict(self.state, rows=list(self.state['rows']), stopping=self.cancel.is_set())

    def add(self, job, status, kind='', remote='', path='', size=0, digest='', note=''):
        local = str(path.relative_to(self.folder)) if path else ''
        if self.writer:
            row = [job.get('project',''), job['user'], job['id'], job.get('name',''),
                   job.get('flag',''), status, _KINDS.get(kind,''), remote, local, size, digest, note]
            self.writer.writerow([_csv(v) for v in row])
            self.stream.flush()
        with self.lock:
            s = self.state
            key = {'已保存':'saved', '已生成':'saved', '演示':'saved',
                   '未匹配':'missing', '失败':'failed'}.get(status)
            if key:
                s[key] += 1
            s['rows'].append(dict(user=job['user'], id=job['id'], name=job.get('name',''),
                                  status=status, kind=_KINDS.get(kind,''), path=local, note=note))
            del s['rows'][:-100]

    def download(self, job, entry, dest, generated=None):
        """Validate the listing against each block before committing the file."""
        from engine import validate_result_name, _finish_download
        name = entry['name']
        local = validate_result_name(name)
        if dest.parent != self.folder or dest.resolve(strict=True) != dest:
            raise ValueError('归档子目录已改变。')
        if generated is None and (entry['path'].rsplit('/',1)[-1] != name or not entry.get('stamp')):
            raise ValueError('远程文件信息不完整。')
        if entry['size'] > shutil.disk_usage(dest).free:
            raise ValueError('本机剩余空间不足，已跳过此文件。')
        # Keep room for the full extension and Windows collision counter.
        max_name = max(46,min(90,245-len(str(dest))))
        if len(local) > max_name:
            local = local[:max_name-39] + '…' + local[-38:]
            local = validate_result_name(local)
        part = dest/('.cq-' + secrets.token_hex(12) + '.part')
        size = 0
        sha = hashlib.sha256()
        out = part.open('xb')
        try:
            with out:
                while True:
                    self.check()
                    if generated is not None:
                        raw = generated
                    else:
                        self.current_job(job)
                        reply = self.services.app.accounts[job['user']].call(
                            'resultPart', dict(path=entry['path'], offset=str(size)))
                        self.check()
                        if (reply['name'] != name or reply['stamp'] != entry['stamp']
                                or reply['size'] != entry['size'] or reply['offset'] != size):
                            raise ValueError('文件已变化，请重新归档。')
                        raw = base64.b64decode(reply['data'], validate=True)
                    size += len(raw)
                    if size > entry['size'] or (size < entry['size'] and not raw):
                        raise ValueError('文件传输不完整。')
                    out.write(raw)
                    sha.update(raw)
                    if generated is None:
                        with self.lock:
                            self.state['transferred'] += len(raw)
                    if size == entry['size']:
                        break
            if 'expectedHash' in entry:
                import pair_remote
                if sha.hexdigest()!=entry['expectedHash']:
                    raise ValueError('阶段日志 SHA-256 与服务器归档清单不一致，已取消保存。')
                pair_remote.verify_archive_log(self.services,job,entry)
            # A poll may have restored a running job or reused its PBS number.
            # Only lock the local commit, never the preceding remote read.
            with self.services.ledger.lock:
                self.check()
                self.current_job(job)
                path = _finish_download(part, dest/local)
        finally:
            part.unlink(missing_ok=True)
        self.add(job, '已生成' if generated is not None else '已保存', entry['kind'],
                 entry['path'], path, size, sha.hexdigest(),
                 '日志中最后一组完整坐标，未核实收敛。' if generated is not None else
                 '已核对多步归档清单 SHA-256。' if 'expectedHash' in entry else '')
        return path

    def derive_xyz(self, job, logs, downloaded, dest):
        """Only infer geometry from the job's primary log or an unambiguous log."""
        report_path = (job.get('report') or {}).get('path')
        entry = next((e for p in (job.get('batchLog'), report_path) for e in logs if e['path']==p), None)
        if not entry and len(logs)==1:
            entry = logs[0]
        if not entry:
            return False
        remote = entry['path']
        if remote in downloaded:
            with downloaded[remote].open('rb') as stream:
                stream.seek(max(0, entry['size']-6*1024*1024))
                data = stream.read().decode('utf8', 'replace')
        elif 'log' not in self.types:
            self.current_job(job)
            record = self.services.app.accounts[job['user']].call('analysis', {'path':remote})
            self.check()
            if (record.get('path') != remote or record.get('size') != entry['size'] or
                    not entry.get('stamp') or record.get('stamp') != entry['stamp'] or
                    ('mtime' in entry and record.get('mtime') != entry['mtime'])):
                raise ValueError('计算日志已变化。')
            data = unpack(record)
        else:
            return False
        atoms = chem.analyze(data).get('coordinates')
        if not atoms:
            return False
        lines = [str(len(atoms)), 'ChemQueue | last complete log geometry (angstrom) | verify convergence']
        lines.extend('%s %.10f %.10f %.10f' % tuple(atom) for atom in atoms)
        raw = ('\n'.join(lines)+'\n').encode('utf8')
        self.download(job,dict(name='last-log.xyz',kind='structure',size=len(raw),path=remote),dest,raw)
        return True

    def one(self, ref, n):
        job = self.current_job(ref)
        if self.demo:
            for kind in self.types:
                self.add(job,'演示',kind,note='仅演示流程，未下载。')
            return
        entries = self.services.job_files(job)['files']
        if 'log' in self.types:
            import pair_remote
            try:
                entries=entries+pair_remote.archive_logs(self.services,job)
            except Exception as exc:
                self.add(job,'失败','log',note='多步阶段日志未归档。'+_error(exc))
        self.check()
        dest = self.folder/('%03d-%s-%s-%s' % (n, _name(job['user'],12), _name(job['id'],26), _name(job['name'],30)))
        dest.mkdir()
        downloaded = {}
        for kind in self.types:
            matches = [e for e in entries if e['kind']==kind]
            self.check()
            if kind=='structure' and not matches:
                try:
                    if self.derive_xyz(job,[e for e in entries if e['kind']=='log'],downloaded,dest):
                        continue
                except _Stopped:
                    raise
                except Exception as exc:
                    self.add(job,'失败',kind,note=_error(exc))
                    continue
            if not matches:
                self.add(job,'未匹配',kind,note='未找到对应文件或可用坐标。' if kind=='structure' else '未找到对应文件。')
            for entry in matches:
                self.check()
                path = entry['path']
                if path in downloaded:
                    continue
                with self.lock:
                    self.state['current'] = job['id']+' · '+entry['name']
                try:
                    if 'expectedHash' in entry:
                        self.current_job(job)
                        files=self.services.app.accounts[job['user']].call('jobFiles',dict(log=path))['files']
                        info=next((f for f in files if f.get('path')==path and f.get('kind')=='log'
                                   and f.get('name')==entry['name'] and f.get('stamp') and f.get('size')),None)
                        if not info:
                            raise ValueError('多步阶段日志缺失或来源无法核对。')
                        entry=dict(entry,stamp=info['stamp'],size=info['size'])
                    downloaded[path] = self.download(job,entry,dest)
                except _Stopped:
                    raise
                except Exception as exc:
                    self.add(job,'失败',kind,path,note=_error(exc))

    def process(self):
        for n,ref in enumerate(self.refs,1):
            self.check()
            with self.lock:
                self.state['current'] = ref['user']+' · '+ref['id']
            try:
                self.one(ref,n)
            except _Stopped:
                self.add(ref,'已停止',note='已完成文件已保留。')
                raise
            except Exception as exc:
                self.add(ref,'失败',note=_error(exc))
            with self.lock:
                self.state['done']=n

    def run(self):
        try:
            self.check()
            if self.demo:
                self.process()
                return
            stem = datetime.now().strftime('ChemQueue-%Y%m%d-%H%M%S-') + _name(self.project)
            self.folder = self.root/(stem+'-'+secrets.token_hex(3))
            self.folder.mkdir()
            if self.folder.resolve(strict=True) != self.folder:
                raise ValueError('归档目录已改变。')
            with self.lock:
                self.state['folder']=str(self.folder)
            with (self.folder/'归档清单.csv').open('x', encoding='utf-8-sig', newline='') as self.stream:
                self.writer=csv.writer(self.stream)
                self.writer.writerow(['项目','账号','作业 ID','名称','状态','归档结果','类型','来源','本地文件','字节','SHA-256','备注'])
                self.process()
        except _Stopped:
            with self.lock:
                self.state['cancelled']=True
        except Exception as exc:
            with self.lock:
                self.state['problem']=_error(exc)
        finally:
            with self.lock:
                self.state.update(running=False, current='')


def handle(services,op,b):
    with _GATE:
        pack=getattr(services,'project_pack',None)
        if op=='packStart':
            if pack and pack.snapshot()['running']:
                raise ValueError('已有归档正在运行。')
            pack=_Pack(services,b)
            worker=threading.Thread(target=pack.run, name='ChemQueueArchive', daemon=False)
            worker.start()
            services.project_pack=pack
        elif op=='packStop':
            if not pack or b.get('token')!=pack.state['token']:
                raise ValueError('归档任务已变化，请重新打开。')
            if pack.snapshot()['running']:
                pack.cancel.set()
        elif op!='packState':
            raise ValueError('无效的归档操作。')
        return pack.snapshot() if pack else dict(running=False)

