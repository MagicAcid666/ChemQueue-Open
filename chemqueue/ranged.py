"""Manual resumable downloads. One-use previews, local journal, no remote writes."""
import base64
import hashlib
import posixpath
from pathlib import Path
import re
import secrets
import threading
import time

from connection import AccessError, RemoteError, HOSTS
import range_store as store


_SOURCE='远程文件已变化，请清理旧断点并从远程文件重新下载。'
_IO='本地保存失败，请核对目标盘空间、临时文件和目录权限。'


def _target(name,target):
    if target=='wave' and re.search(r'\.(?:cub|cube|fch|fchk)\Z',name,re.I):
        return
    if target=='es' and re.search(r'\.(?:log|out|gjf|com|inp|xyz|fchk|mol|sdf|pdb|molden|hess)\Z',name,re.I):
        return
    if target!='file':
        raise ValueError('所选文件不适用于该分析程序。')


def _public(item):
    return {k:item[k] for k in ('id','user','name','path','folder','target','size','state',
                                 'message','done','saved','sha256')}


def _validate(info,path):
    if (not isinstance(info,dict) or info.get('path')!=path or info.get('name')!=posixpath.basename(path)
            or type(info.get('size')) is not int or not 0<=info['size']<=2**53-1
            or not isinstance(info.get('stamp'),str) or not store.SHA.fullmatch(info['stamp'])):
        raise store.Changed('远程文件信息不完整，已停止下载。')


def _read(account,item,op='downloadInfo',**extra):
    if item['host']!=HOSTS.get(item['user']) or account.user!=item['user']:
        raise store.Changed('服务器或账号已改变，请使用原账号。')
    request=dict(path=item['path'],**extra)
    if op!='downloadInfo':
        request['stamp']=item['stamp']
    try:
        info=account.call(op,request)
    except RemoteError as exc:
        if 'DOWNLOAD_SOURCE_CHANGED' in str(exc):
            raise store.Changed(_SOURCE) from None
        raise ValueError('暂时无法读取源文件，请检查远程路径、文件归属和连接。') from None
    _validate(info,item['path'])
    if 'stamp' in item and (info['stamp']!=item['stamp'] or info['size']!=item['size']):
        raise store.Changed(_SOURCE)
    return info


def _block(account,item):
    pos=item['done']
    reply=_read(account,item,'downloadBlock',offset=str(pos))
    try:
        data=base64.b64decode(reply['data'],validate=True)
    except (TypeError,ValueError,KeyError):
        raise ValueError('收到不完整的下载块，已保留原进度。') from None
    digest=hashlib.sha256(data).hexdigest()
    if (type(reply.get('offset')) is not int or reply['offset']!=pos
            or len(data)!=min(store.BLOCK,item['size']-pos) or reply.get('sha256')!=digest):
        raise ValueError('下载块的位置、大小或 SHA-256 校验失败，已保留原进度。')
    return data,digest


class Downloads:
    def __init__(self,services):
        self.s=services
        self.lock=threading.RLock()
        self.epoch={u:0 for u in HOSTS}
        self.pending={}
        self.active={}

    def pause_user(self,user):
        with self.lock:
            self.epoch[user]+=1
            count=0
            for job in self.active.values():
                if job['user']==user:
                    job['reason']='账号已切换或退出，请回到原账号继续。'
                    job['cancel'].set()
                    count+=1
            return count

    def close(self):
        with self.lock:
            tasks=list(self.active.values())
            for task in tasks:
                task['cancel'].set()
            self.pending.clear()
        for task in tasks:
            task['thread'].join(1.0)

    def _show(self,item):
        row=_public(item)
        task=self.active.get(item['id'])
        if task and row['state']!='running':
            row.update(state='running',message='正在保存下载记录…',stopping=True)
        elif task:
            row['message']=('正在暂停，等待当前读取结束…' if task['cancel'].is_set()
                            else task['phase'])
            row['stopping']=task['cancel'].is_set()
        elif row['state']=='running':
            row.update(state='paused',message='上次传输中断，已保留经过校验的完整块。')
        return row

    def _plan(self,user,b):
        import engine
        db=self.s.ledger
        account=self.s.app.accounts[user]
        with self.lock:
            epoch=self.epoch[user]
        if 'id' in b:
            if set(b)-{'op','id','user'}:
                raise ValueError('续传不能更改原文件或保存目录。')
            item=store.load(db,user,b['id'])
            target=item['target']
        else:
            if set(b)-{'op','user','path','target','where'}:
                raise ValueError('请使用默认目录或本机目录选择器。')
            path=b.get('path','')
            if (not path.startswith('/') or path.startswith('//') or posixpath.normpath(path)!=path
                    or len(path)>4096 or re.search(r'[\x00-\x1f\x7f]',path)):
                raise ValueError('请从远程文件中选择有效的文件。')
            name=engine.validate_result_name(posixpath.basename(path))
            target=b.get('target','file')
            _target(posixpath.basename(path),target)
            folder=db.prefs['folder']
            if b.get('where')=='choose':
                if not engine.native:
                    raise ValueError('请在桌面版中选择目录。')
                folder=engine.native.choose_folder(folder)
                if not folder:
                    return None
            elif b.get('where')!='default':
                raise ValueError('请选择下载目录。')
            folder,identity=store.directory(folder)
            item=next((r for r in store.rows(db,user) if r['path']==path and
                       r['rootId']==identity and r['state']!='complete'),None)
            if not item:
                item=dict(user=user,host=HOSTS[user],path=path,name=name,folder=folder,rootId=identity,
                          id=secrets.token_hex(16),done=0,state='new',message='',saved='',sha256='')
        key=item['id']
        with self.lock:
            if key in self.active:
                raise ValueError('这份文件正在下载，请查看下载中心。')
        if item['state']=='complete':
            raise ValueError('下载已完成，请查看下载中心。')
        if item['state']=='blocked':
            raise ValueError(item['message'])
        _target(posixpath.basename(item['path']),target)
        item['target']=target
        recovered=store.moved_file(item)
        if recovered is None:
            info=_read(account,item)
            item.update(size=info['size'],stamp=info['stamp'])
            if 'fileId' in item:
                store.verify_path(item,store.part(item))
        free,needed=store.space(item)
        confirm=secrets.token_hex(24)
        now=time.monotonic()
        with self.lock:
            if epoch!=self.epoch[user] or self.s.stopped.is_set():
                raise ValueError('连接状态已变化，请重新预览。')
            self.pending={k:v for k,v in self.pending.items() if now-v[0]<600}
            if len(self.pending)>=32:
                self.pending.pop(next(iter(self.pending)))
            if free>=needed:
                self.pending[confirm]=(now,epoch,item)
        return dict(_public(item),free=free,needed=needed,confirm=confirm if free>=needed else '',
                    resume='revision' in item,recover=bool(recovered),blockSize=store.BLOCK)

    def _start(self,user,token):
        db=self.s.ledger
        with self.lock:
            draft=self.pending.pop(token,None)
            if (not draft or draft[2]['user']!=user or self.s.stopped.is_set()
                    or draft[1]!=self.epoch[user] or time.monotonic()-draft[0]>=600):
                raise ValueError('下载预览已失效或账号已切换，请重新核对。')
            item=draft[2]
            key=item['id']
            if key in self.active:
                raise ValueError('已经在下载，请勿重复操作。')
            if sum(x['user']==user for x in self.active.values())>=2:
                raise ValueError('当前账号正在下载两份文件，请等待或暂停其中一份。')
            store.check_space(item)
            item.update(state='running',message='')
            if 'revision' in item:
                with store.change(db,item):
                    store.store(db,item)
            else:
                store.create(db,item)
            task=dict(user=user,cancel=threading.Event(),phase='核对原文件与本地断点…',reason='已暂停，可稍后继续。')
            worker=threading.Thread(target=self._run,args=(db,item,task),daemon=True)
            task['thread']=worker
            self.active[key]=task
            result=self._show(item)
            try:
                worker.start()
            except Exception:
                self.active.pop(key,None)
                raise
            return result

    def _run(self,db,item,task):
        try:
            self._transfer(db,item,task)
        finally:
            with self.lock:
                self.active.pop(item['id'],None)

    def _transfer(self,db,item,task):
        user=item['user']
        account=self.s.app.accounts[user]
        def check():
            if self.s.stopped.is_set() or task['cancel'].is_set():
                raise ValueError(task['reason'])
        def phase(message):
            task['phase']=message
            check()
        message=''
        try:
            check()
            moved=store.moved_file(item)
            if moved is not None:
                phase('正在复核已保存的文件并恢复记录…')
                store.recover(db,item,moved,check)
            else:
                _read(account,item)
                store.recheck(db,item,check)
                while item['done']<item['size']:
                    phase('正在下载并逐块校验…')
                    store.check_space(item)
                    data,digest=_block(account,item)
                    check()
                    store.append(db,item,data,digest)
                phase('正在计算远程文件 SHA-256…')
                remote=_read(account,item,'downloadHash').get('sha256')
                if not isinstance(remote,str) or not store.SHA.fullmatch(remote):
                    raise ValueError('未取得完整的远程文件摘要，请重新核对。')
                phase('正在独立复核本机文件…')
                stamp=store.verify_file(item,store.part(item),remote,check)
                check()
                _read(account,item)
                with self.lock:
                    check()
                    store.publish(db,item,remote,stamp)
        except store.Superseded:
            return
        except Exception as exc:
            blocked=isinstance(exc,store.Changed)
            if blocked:
                # A pause may race with the response to an in-flight read.
                # Never advertise a checkpoint as resumable after invalidation.
                message=str(exc)[:240]
            elif self.s.stopped.is_set() or task['cancel'].is_set():
                message='传输已暂停，重开后可继续。' if self.s.stopped.is_set() else task['reason']
            elif isinstance(exc,AccessError):
                message='下载连接中断，请连接原账号后继续。'
            elif isinstance(exc,ValueError):
                message=str(exc)[:240]
            elif isinstance(exc,OSError):
                message=_IO
            else:
                message='传输中断，请检查磁盘和连接后继续。'
            try:
                with store.change(db,item):
                    item.update(state='blocked' if blocked else 'paused',message=message)
                    store.store(db,item)
            except Exception:
                # Disk-full or abrupt shutdown: only durable blocks count.
                return
        if not self.s.stopped.is_set() and not task['cancel'].is_set():
            try:
                db.alert(user+(' · 下载暂停' if message else ' · 下载完成'),
                         item['name']+' · '+(message or 'SHA-256 校验通过'))
            except Exception:
                pass

    def _open(self,item):
        from engine import ester_local
        if item['state']!='complete' or item['target'] not in ('wave','es'):
            raise ValueError('仅可打开已校验完成的分析文件。')
        path=Path(item['saved'])
        name=path.name
        if (item['target']=='es' and item['path'].lower().endswith('.com')
                and name.lower().endswith('.com.txt')):
            name=name[:-4]
        _target(name,item['target'])
        store.verify_file(item,path,item['sha256'],lambda:None)
        if item['target']=='wave':
            return self.s.wave.select(str(path))
        return ester_local.open_result(path)

    def handle(self,op,b):
        user=b.get('user')
        if user not in HOSTS:
            raise ValueError('请选择原下载账号。')
        if self.s.app.demo:
            if op=='rangeList':
                return dict(rows=[])
            raise ValueError('离线演示不下载远程文件。')
        db=self.s.ledger
        store.setup(db)
        try:
            if op=='rangePlan':
                return self._plan(user,b)
            if op=='rangeStart' and set(b)<={'op','user','confirm'}:
                return self._start(user,b.get('confirm',''))
            if op=='rangeLeave':
                return self.pause_user(user)
            with self.lock:
                if op=='rangeList':
                    return dict(rows=[self._show(x) for x in store.rows(db,user)])
                key=b.get('id','')
                item=store.load(db,user,key)
                task=self.active.get(key)
                if op=='rangePause':
                    if task:
                        task['cancel'].set()
                    return self._show(item)
                if task:
                    raise ValueError('下载尚未停止，请稍后再试。')
                if op in ('rangeDiscard','rangeForget'):
                    if b.get('confirm')!=key:
                        raise ValueError('请再次确认要清理的下载任务。')
                    if op=='rangeForget':
                        with store.change(db,item):
                            db.db.execute('DELETE FROM download_blocks WHERE id=?',(key,))
                            db.db.execute('DELETE FROM downloads WHERE id=?',(key,))
                    else:
                        store.discard(db,item)
                    return True
            if op=='rangeOpen':
                return self._open(item)
            raise ValueError('请选择下载操作。')
        except FileNotFoundError:
            raise ValueError('下载目录或临时文件不存在，请检查磁盘或移除记录。') from None
        except OSError:
            raise ValueError(_IO) from None

