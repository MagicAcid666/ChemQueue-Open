"""A background, per-account copy of the exact log of a starred, departed job."""
import json
import folder_scope
from pathlib import Path
import threading
import time

from connection import AccessError, RemoteError, Unreachable


_REPLACED='同一路径的远程日志已被替换，已暂停自动下载。请到远程文件中核对。'


class _Cancelled(Exception):
    pass


def _identity(job):
    return tuple(job.get(k) for k in ('user','id','runKey','submitted','name','workdir'))


def _source(job):
    r=job.get('report') or {}
    path=r.get('path') or ''
    if (job['active'] or job.get('restoredStar') or not job.get('starred') or not path.lower().endswith('.log')
            or not path.startswith('/') or not r.get('mtime') or not r.get('size')
            or (job.get('batchLog') and job['batchLog'] not in (path,r.get('scopePath')))):
        return None
    source=(path,r['size'],r['mtime'])
    return source+(r['stamp'],) if r.get('stamp') else source


def _saved(job):
    info=job.get('autoLog') or {}
    previous=tuple(info.get('source',()))
    current=_source(job)
    # Older successful receipts have only the path, length and modification time.
    return bool(info.get('saved') and current and
                (previous==current or (len(previous)==3 and previous==current[:3])))


class StarLogs:
    def __init__(self,services):
        self.s=services
        self.db=services.ledger
        self.events={u:threading.Event() for u in services.app.accounts}
        self.connection_failures={}
        self.threads=[]

    def start(self):
        if self.s.app.demo:
            return
        for u in self.events:
            t=threading.Thread(target=self._worker,args=(u,),daemon=True,name='StarLogs-'+u)
            t.start()
            self.threads.append(t)

    def wake(self,u=None):
        for key,event in self.events.items():
            if u is None or u==key:
                event.set()

    def stop(self):
        self.wake()
        for t in self.threads:
            t.join(timeout=1)

    def _worker(self,u):
        event=self.events[u]
        while not self.s.stopped.is_set():
            event.wait()
            event.clear()
            if self.s.stopped.wait(2):
                return
            try:
                self.process(u)
            except Exception:
                # Never make a failed local copy break queue collection.
                if not self.s.stopped.is_set():
                    try:
                        self.db.alert('星标日志检查失败',u+' · 请核对本机磁盘与下载设置，下次刷新会重试。')
                    except Exception:
                        pass

    def _enabled(self,u):
        return (not self.s.stopped.is_set() and not self.s.app.demo
                and self.db.prefs.get('starLogs',True) and self.s.app.accounts[u].auth!='off')

    def _current(self,job,root):
        # Re-read the database after every network round trip. Unstarring,
        # PBS id reuse, a refreshed report or a settings change cancels publication.
        if not self._enabled(job['user']) or root!=self.db.prefs.get('folder'):
            raise _Cancelled()
        try:
            j=self.s.job_record(job)
        except ValueError:
            raise _Cancelled()
        # A job may reappear and depart again between blocks without the
        # file changing. Its previous 90-second observation no longer counts.
        if (folder_scope.log_hidden(self.db,j) or _identity(j)!=_identity(job) or _source(j)!=_source(job)
                or j['flag']!=job['flag'] or j.get('autoLog')!=job.get('autoLog')
                or bool(j['report'].get('sourceConflict'))!=bool(job['report'].get('sourceConflict'))
                or _saved(j)):
            raise _Cancelled()
        return j

    def _metadata(self,j):
        if j['report'].get('sourceConflict'):
            raise ValueError(_REPLACED)
        path,size,mtime=_source(j)[:3]
        original=j['report'].get('stamp')
        data=self.s.job_files(j,automatic=True)
        f=next((x for x in data['files'] if x['kind']=='log' and x['path']==path),None)
        if (not f or f['size']!=size or abs(f['mtime']-mtime)>.001 or not f.get('stamp')
                or (original and original!=f['stamp'])):
            raise ValueError('远程日志已变化或无法核对，请手动检查文件。')
        return f

    def _unique(self,j):
        path=_source(j)[0]
        with self.db.lock:
            for row in self.db.db.execute(
                    'SELECT job,report FROM tasks WHERE u=? AND id<>? AND (instr(report,?) OR instr(job,?))',
                    (j['user'],j['id'],json.dumps(path),json.dumps(path))):
                other=json.loads(row['job'])
                if path in (other.get('batchLog'),other.get('stdout'),json.loads(row['report']).get('path')):
                    raise ValueError('多个作业共用同一日志路径，已暂停自动下载，请手动核对。')

    def _mark(self,j,info):
        # Store the receipt on this run, independent of the star toggle or app restart.
        db=self.db.db
        args=(j['user'],j['id'])
        row=db.execute('SELECT job FROM tasks WHERE u=? AND id=?',args).fetchone()
        data=json.loads(row[0])
        data['autoLog']=info
        db.execute('UPDATE tasks SET job=? WHERE u=? AND id=?',(json.dumps(data),)+args)

    def _alert(self,title,detail,job=None):
        with self.db.lock:
            if job and folder_scope.log_hidden(self.db,job):
                return
            self.db.alert(title,detail,job)
        if self.db.prefs['notify'] and self.db.announce:
            try:
                self.db.announce(title,detail)
            except Exception:
                pass

    def _notify(self,j,title,text):
        self._alert(title,'%s · %s · %s\n%s'%(j['user'],folder_scope.task_name(j),j['id'],text),j)

    def _connection_failure(self,u,snapshot,exc):
        if self.s.stopped.is_set() or not self.db.prefs.get('starLogs',True):
            return
        # A request starting after explicit logout has no session to use.
        # A failed password reconnect also turns auth off, but needs an alert.
        if self.s.app.accounts[u].auth=='off' and str(exc)=='请先连接服务器。':
            return
        kind='network' if isinstance(exc,Unreachable) else 'access'
        previous=self.connection_failures.get(u)
        self.connection_failures[u]=(snapshot,kind)
        if previous and previous[1]==kind and self.s.app.accounts[u].auth!='off':
            return
        action=('队列恢复刷新后将重试。' if kind=='network'
                else '请检查登录状态并重新连接，队列恢复刷新后将重试。')
        self._alert(u+' · 星标日志下载暂停',str(exc)+' '+action)

    def _copy(self,job,root):
        from engine import _finish_download
        check=lambda:self._current(job,root)
        current=check()
        self._unique(current)
        f=self._metadata(current)
        check()
        parent=Path(root)
        if not root or not parent.is_dir() or not parent.is_absolute():
            raise ValueError('请在设置里选择有效的结果下载目录。')
        dest=parent
        for piece in ('星标日志',job['user']):
            child=dest/piece
            child.mkdir(exist_ok=True)
            if child.resolve()!=dest.resolve()/piece:
                raise ValueError('星标日志目录已重定向，请检查下载设置。')
            dest=child

        def commit(part,base):
            # Catch a source still growing, even on a single-block download.
            if self._metadata(current)['stamp']!=f['stamp']:
                raise ValueError('日志尚未稳定，请核对文件。')
            with self.db.lock,self.db.db:
                j=check()
                self._unique(j)
                target=_finish_download(part,base)
                self._mark(j,dict(saved=str(target),time=int(time.time()),source=_source(j)))
                return target

        result=self.s.download(job['user'],f['path'],dest,expected=f,check=check,commit=commit)
        title='星标日志已下载' if job['flag']!='unknown' else '星标日志已下载 · 结束状态待核实'
        self._notify(job,title,result['path'])

    def process(self,u):
        if not self._enabled(u):
            return
        with self.db.lock:
            # Only a successful queue poll replaces the snapshot. Changes to
            # preferences or stars can also wake this worker during an outage.
            snapshot=self.s.cache.get(u)
            failure=self.connection_failures.get(u)
            if failure and (failure[0] is snapshot or (snapshot or {}).get('scopePending')):
                return
            rows=list(self.db.db.execute(
                """SELECT job,report,flag FROM tasks WHERE u=? AND active=0 AND instr(job,'"starred"')>0
                   ORDER BY seen DESC""",(u,)))
        for row in rows:
            if not self._enabled(u):
                break
            job=json.loads(row['job'])
            job.update(report=json.loads(row['report']),active=False,flag=row['flag'])
            if folder_scope.log_hidden(self.db,job):
                continue
            info=job.get('autoLog') or {}
            source=_source(job)
            if not source or _saved(job):
                continue
            if tuple(info.get('source',()))!=source:
                info={}
            conflict=job['report'].get('sourceConflict')
            if info.get('mismatch') or conflict and info.get('error')==_REPLACED:
                continue
            if not conflict and info.get('next',0)>time.time():
                continue
            if job['flag'] not in ('normal','error','unknown'):
                continue
            # A missing PBS entry can be transient. An ambiguous log must
            # remain unchanged across two successful, separate account polls.
            if job['flag']=='unknown' and not conflict:
                if (snapshot or {}).get('scopePending') or self.s.cache.get(u) is not snapshot:
                    continue
                first=info.get('observed')
                now=(snapshot or {}).get('observed')
                if not now:
                    continue
                if not first:
                    try:
                        with self.db.lock,self.db.db:
                            j=self._current(job,self.db.prefs.get('folder'))
                            self._mark(j,dict(observed=now,source=_source(j)))
                    except _Cancelled:
                        pass
                    continue
                if now-first<90:
                    continue
            root=self.db.prefs.get('folder')
            try:
                self._copy(job,root)
                self.connection_failures.pop(u,None)
            except _Cancelled:
                continue
            except AccessError as exc:
                with self.db.lock:
                    if not folder_scope.log_hidden(self.db,job):
                        self._connection_failure(u,snapshot,exc)
                break
            except Exception as exc:
                reason=(str(exc) if isinstance(exc,(ValueError,RemoteError))
                        else '请检查网络、磁盘空间和目录权限。')
                try:
                    with self.db.lock,self.db.db:
                        j=self._current(job,root)
                        n=info.get('attempts',0)+1
                        mismatch=getattr(exc,'source_changed',False)
                        self._mark(j,dict(error=reason,attempts=n,next=time.time()+min(1800,30*2**min(6,n-1)),
                                          mismatch=mismatch,
                                          observed=info.get('observed'),source=_source(j)))
                    if info.get('error')!=reason:
                        self._notify(j,'星标日志下载失败',reason if conflict or mismatch else reason+' 后续刷新将重试。')
                except _Cancelled:
                    continue

