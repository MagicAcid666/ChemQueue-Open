"""In-memory admission control for explicitly approved, signed batch requests.

The durable journal is still the sole authority for whether qsub may start.
Pending inputs and approval tokens never enter the database. Losing this process
requires an explicit, input-matched recovery before any more work can be sent.
"""
import hashlib
import json
import re
import secrets
import threading
import time
import batch
import batches
import folder_scope
import profiles

_INTERVAL = 60
_UNSEEN_GRACE = 300
_MAX_BYTES = 32*1024**2


def config(d):
    try:
        raw=d['schedule']
        value=json.loads(raw)
        if (len(raw)>12000 or not isinstance(value,dict)
                or set(value)!={'limit','burst','condition','predecessors'}
                or type(value['limit']) is not int or type(value['burst']) is not int
                or not 1<=value['burst']<=value['limit']<=50
                or value['condition'] not in ('normal','finished')):
            raise ValueError()
        previous=value['predecessors']
        if not isinstance(previous,list) or len(previous)>10:
            raise ValueError()
        seen=set()
        foreign=0
        for j in previous:
            if (not isinstance(j,dict) or set(j)!={'user','id','runKey'}
                    or j['user'] not in batch.ACCOUNT_RESOURCES
                    or not re.fullmatch('[a-zA-Z0-9_-]{0,80}',j['runKey'])
                    or (j['user'],j['id']) in seen):
                raise ValueError()
            profiles.job_key(j['user'],j['id'])
            seen.add((j['user'],j['id']))
            foreign+=int(j['user']!=d['user'])
        if foreign>1 or (foreign and value['condition']!='normal'):
            raise ValueError('cross')
        return value
    except (KeyError,ValueError,TypeError,RecursionError):
        raise ValueError('请核对调度条件。每轮份数不能超过并发上限，跨账号只接受一项正常结束的前序。') from None


def _linked(db,bid):
    # A recovery may itself be stopped and split. Walk both directions, once
    # per batch, so that siblings and their receipts share the original cap.
    return db.db.execute("""WITH RECURSIVE edges(src,dst) AS (
        SELECT batch,moved FROM batch_items WHERE moved IS NOT NULL
        UNION ALL SELECT parent.batch,child.batch FROM flow_receipts f
          JOIN batch_items parent ON parent.folder=f.origin
          JOIN batch_items child ON child.folder=f.folder
          WHERE child.state<>'unsent'
        ),linked(id) AS (
        SELECT CAST(? AS INTEGER)
        UNION SELECT e.dst FROM edges e JOIN linked l ON e.src=l.id
        UNION SELECT e.src FROM edges e JOIN linked l ON e.dst=l.id)
        SELECT * FROM batch_items WHERE batch IN (SELECT id FROM linked)""",(bid,)).fetchall()


def check_recovery(db,bid,old,new):
    if str(bid) in getattr(db,'dispatch_owned',set()):
        raise ValueError('此批次仍受调度管理。请先停止投递。')
    if old.get('schedule')!=new.get('schedule'):
        raise ValueError('恢复时请保留并发和前序设置。')
    for row in _linked(db,bid):
        if (str(row['batch']) in getattr(db,'dispatch_owned',set()) or
                batches._guarded(db,'run:'+str(row['batch']))):
            raise ValueError('关联批次仍受调度管理，请待其完成或停止投递。')
        if row['state']=='unknown':
            raise ValueError('原批次有回执待核对，已阻止恢复。')
        if row['state']=='accepted':
            if folder_scope.blocked_id(db,old['user'],row['job_id']):
                raise ValueError('原批次有作业在监控范围外，请先在文件夹监控中恢复对应目录。')
            record=db.db.execute('SELECT active,job FROM tasks WHERE u=? AND id=?',
                                 (old['user'],row['job_id'])).fetchone()
            job=json.loads(record['job']) if record else {}
            if (not record or record['active'] or not row['run'] or
                    job.get('runKey')!=row['run'] or not batches._matches(job,row['folder'])):
                raise ValueError('请先刷新并核实原批次已受理的作业均已离队。')


def _within_grace(db,job):
    # The first successful poll to mark this receipt absent stores its
    # timestamp in tasks.seen. Do not restart the clock on every retry.
    with db.lock:
        row=db.db.execute('SELECT seen,active FROM tasks WHERE u=? AND id=?',
                          (job['user'],job['id'])).fetchone()
        return not row or row['active'] or time.time()-row['seen']<_UNSEEN_GRACE


def _sources(services,settings):
    rows=[]
    for j in config(settings)['predecessors']:
        if not j['runKey'] and not services.app.demo:
            raise ValueError('前序记录缺少运行标识，请重新选择。')
        item=services.job_record(j)
        if item['report'].get('sourceConflict'):
            raise ValueError('前序作业存在日志归属冲突。')
        rows.append(item)
    return rows


def _status(services,b):
    db=services.ledger
    with db.lock,db.db:
        row=db.db.execute("""SELECT i.*,b.settings FROM batch_items i JOIN batches b ON i.batch=b.id
          WHERE batch=? AND folder=? AND state='accepted'""",(b.get('batch'),b.get('folder'))).fetchone()
        if not row:
            raise ValueError('未找到对应的入队回执。')
        settings=json.loads(row['settings'])
        if not settings.get('pipeline'):
            raise ValueError('请选择多步计算。')
        j=batches._job(services,b)
    end=json.loads(settings['pipeline'])['end']
    keys=['opt','freq']+(['sp'] if end=='sp' else [])+['archive']
    if services.app.demo:
        return dict(steps=[dict(key=k,state='WAIT',reason='',time=0) for k in keys],files=[],
                    demo=True,workdir=j['workdir'])
    result=services.app.accounts[j['user']].call('pipelineStatus',dict(workdir=j['workdir'],folder=row['folder']))
    steps=[dict(key=k,state='WAIT',reason='',time=0) for k in keys]
    previous_time=0
    for line in result['status'].splitlines():
        fields=line.split('\t')
        if len(fields)!=4 or fields[0] not in keys or fields[1] not in ('RUNNING','OK','FAILED') or not fields[2].isdigit():
            raise ValueError('进度文件格式异常，请核对远程目录。')
        i=keys.index(fields[0])
        step=steps[i]
        if (any(s['state']!='OK' for s in steps[:i]) or step['state'] in ('OK','FAILED')
                or step['state']==fields[1]=='RUNNING'):
            raise ValueError('阶段顺序不一致，请重新核对。')
        stamp=int(fields[2])
        if stamp<previous_time:
            raise ValueError('阶段时间顺序异常，请核对远程进度记录。')
        previous_time=stamp
        # The last event timestamp is also used for matrix checks. Keep the
        # original start separately, including during failed or reused steps.
        if fields[1]=='RUNNING':
            step['started']=stamp
            if fields[3]=='reused':
                step['reused']=True
        elif 'started' in step:
            step['duration']=stamp-step['started']
        if 'started' in steps[0]:
            step['elapsed']=stamp-steps[0]['started']
        step.update(state=fields[1],time=stamp,reason=fields[3][:128])
    files=[]
    for line in result['manifest'].splitlines():
        found=re.fullmatch('([a-f0-9]{64}) [ *]([A-Za-z0-9_][A-Za-z0-9_.+-]{0,135})',line)
        if not found:
            raise ValueError('归档清单格式有误，请检查文件。')
        files.append(dict(name=found[2],sha256=found[1]))
    if steps[-1]['state']=='OK':
        names={f['name'] for f in files}
        # Use the generated folder suffix. PBS may truncate or change the
        # display name and the optimization input may set a custom %Chk.
        stem=row['folder'].split('_',2)[2]
        expected={profiles.script_name(settings['user']),'pipeline-run.sh',stem+'.'+row['file'].rsplit('.',1)[1].lower(),stem+'.opt.log'}
        expected.update(stem+'.'+key+ext for key in keys[1:-1] for ext in ('.gjf','.log','.chk'))
        extra=names-expected
        if (len(names)!=len(files) or not expected<=names or len(extra)!=1 or
                not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_+.-]{0,119}\.chk',next(iter(extra)),re.I)):
            raise ValueError('进度显示已归档，但文件清单缺失或不完整。请核对原作业目录。')
    current=services.job_record(j)
    interrupted=not current['active'] and steps[-1]['state']!='OK' and not any(s['state']=='FAILED' for s in steps)
    continuationInfo={}
    if (keys[2]=='sp' and [s['state'] for s in steps[:2]]==['OK','OK']
            and (steps[2]['state']=='FAILED' or interrupted and steps[2]['state']=='RUNNING')):
        with db.lock:
            # Reading a matrix can precede the first new-version batch.
            # Keep it read-only, with no implied proof for legacy tasks.
            child=pinned=None
            if db.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='flow_receipts'").fetchone():
                child=db.db.execute("""SELECT i.batch FROM flow_receipts f JOIN batch_items i
                    ON f.folder=i.folder WHERE f.origin=? AND i.state<>'unsent'""",(row['folder'],)).fetchone()
                pinned=db.db.execute('SELECT 1 FROM flow_receipts WHERE folder=?',(row['folder'],)).fetchone()
        continuationInfo=dict(continueBatch=str(child[0]) if child else '',pinned=bool(pinned))
    return dict(steps=steps,files=files,workdir=j['workdir'],demo=False,interrupted=interrupted,
                continuation=settings.get('continuation'),active=bool(current['active']),
                **continuationInfo,
                job=dict(user=j['user'],id=j['id'],runKey=j['runKey']),
                manifestSha256=hashlib.sha256(result['manifest'].encode('ascii')).hexdigest(),
                statusSha256=hashlib.sha256(result['status'].encode('ascii')).hexdigest())


class Dispatcher:
    def __init__(self,services):
        self.s=services
        self.lock=threading.RLock()
        self.admission={u:threading.RLock() for u in batch.ACCOUNT_RESOURCES}
        self.drafts={}
        self.runs={}
        self.events={}
        self.threads={}
        self.auto=True

    def close(self):
        with self.lock:
            for event in self.events.values():
                event.set()
            self.drafts.clear()
            for r in self.runs.values():
                if r['state'] in ('active','paused','handoff'):
                    self._retire(r,'stopped','退出程序，未投递项需手动恢复。')
        for t in list(self.threads.values()):
            if t is not threading.current_thread():
                t.join(timeout=1)

    def _wake(self,user):
        if not self.auto:
            return
        with self.lock:
            if user not in self.events:
                event=self.events[user]=threading.Event()
                t=self.threads[user]=threading.Thread(target=self._loop,args=(user,event),
                                                      daemon=True,name='Dispatch-'+user)
                t.start()
            self.events[user].set()

    def _loop(self,user,event):
        while not self.s.stopped.is_set():
            event.wait(2)
            event.clear()
            with self.lock:
                ids=[bid for bid,r in self.runs.items() if r['user']==user and
                     r['state']=='active' and r['due']<=time.monotonic()]
            for bid in ids:
                self.tick(bid)

    def _prune(self):
        now=time.monotonic()
        for key in list(self.drafts):
            if now-self.drafts[key]['at']>300:
                del self.drafts[key]

    def stage(self,b):
        data={k:v for k,v in b.items() if k in batch._FIELDS+('confirm','pipeline','schedule','resume')}
        plan=batch.verified(data)
        if not plan.get('schedule'):
            raise ValueError('未指定调度范围。')
        with self.lock:
            self._prune()
            key=b.get('draft')
            if not key:
                if len(self.drafts)>=8:
                    raise ValueError('请等待前面的批次准备完毕。')
                key=secrets.token_hex(20)
                self.drafts[key]=dict(at=time.monotonic(),items={})
            group=self.drafts.get(key)
            if not group or len(group['items'])>=50:
                raise ValueError('暂存已过期或超出 50 份，请重新预览。')
            size=sum(len(item['content'].encode('utf8')) for r in self.runs.values() for item in r['waiting'])
            size+=sum(len(item['content'].encode('utf8')) for g in self.drafts.values() for item in g['items'].values())
            if size+len(data['content'].encode('utf8'))>_MAX_BYTES:
                raise ValueError('本机会话待投递输入超过 32 MiB，请稍后再试。')
            if plan['folder'] in group['items']:
                raise ValueError('输入已暂存。')
            group['items'][plan['folder']]=data
            return dict(draft=key)

    def start(self,b):
        db=self.s.ledger
        with self.lock,db.lock:
            self._prune()
            group=self.drafts.get(b.get('draft'))
            if self.s.stopped.is_set() or not group or not group['items']:
                raise ValueError('本次确认已失效，请检查批次记录。')
            items=list(group['items'].values())
            if sum(r['state'] in ('active','paused','handoff') for r in self.runs.values())>=16:
                raise ValueError('正在管理 16 批任务，请先完成或停止部分批次。')
            for item in items:
                folder_scope.check_dispatch(self.s,batch.verified(item))
            user=items[0]['user']
            cfg=config(items[0])
            parents=_sources(self.s,items[0])
            bid=batches._begin(db,b,list(group['items']))['batch']
            inherited=[dict(user=user,id=i['job_id'],runKey=i['run'],folder=i['folder'])
                       for i in _linked(db,bid) if i['state']=='accepted'] if items[0].get('resume') else []
            del self.drafts[b['draft']]
            if not hasattr(db,'dispatch_owned'):
                db.dispatch_owned=set()
            db.dispatch_owned.add(bid)
            for i in items:
                i['batch']=bid
            r=dict(id=bid,user=user,project=items[0]['project'],first=items[0]['file'],total=len(items),
                   files=[i['file'] for i in items],settings={k:items[0][k] for k in ('schedule','user','parent')},
                   policy=cfg,waiting=items,state='active',message='等待首次队列核验',busy=False,due=0,
                   submitted=[],inherited=inherited,
                   parents=[dict(user=j['user'],id=j['id'],name=j['name'],flag=j['flag']) for j in parents],
                   bridge='',approval='',ts=int(time.time()),updated=0,seen=set(),departed=set(),inflight=False)
            self.runs[bid]=r
        self._wake(user)
        return dict(batch=bid)

    @staticmethod
    def _pending(r):
        # The head item stays in memory until its receipt has been checked.
        return len(r['waiting'])-int(r['inflight']) if r['state'] in ('active','paused','handoff') else 0

    def summary(self):
        with self.lock:
            active=[r for r in self.runs.values() if r['state'] in ('active','paused','handoff') or r['inflight']]
            inflight=sum(r['inflight'] for r in active)
            return dict(total=len(active),pending=sum(self._pending(r) for r in active),inflight=inflight,
                        paused=sum(r['state']=='paused' for r in active),
                        handoff=sum(r['state']=='handoff' for r in active))

    def info(self,r):
        out={k:r[k] for k in ('id','user','first','total','project','policy','state','message','busy',
                              'ts','updated','parents','files','inflight')}
        out['parent']=r['settings']['parent']
        out['pending']=self._pending(r)
        out['accepted']=len(r['submitted'])
        out['occupied']=len(r['submitted'])+len(r['inherited'])-len(r['departed'])
        out['inherited']=sum(j['id'] not in r['departed'] for j in r['inherited'])
        out['seconds']=max(0,int(r['due']-time.monotonic()))
        if r['state']=='handoff':
            out['bridge']=r['bridge']
        return out

    def _retire(self,r,state,msg):
        r.update(state=state,message=msg)
        if not r['busy']:
            self._release(r)

    def _release(self,r):
        if r['state'] not in ('active','handoff','paused'):
            with self.s.ledger.lock:
                self.s.ledger.dispatch_owned.discard(r['id'])
                batches._release(self.s.ledger,'run:'+r['id'])
            r['waiting'].clear()

    def control(self,b):
        action=b.get('action')
        with self.lock:
            r=self.runs.get(b.get('batch'))
            if not r or r['state'] not in ('active','paused','handoff'):
                raise ValueError('此批次已停止，请查看批次记录。')
            if action=='stop':
                self._retire(r,'stopped','已停止后续投递。已交给调度器 的作业不受影响。')
            elif action=='pause' and r['state']=='active':
                r.update(state='paused',message='已暂停，已发出的请求会继续。')
            elif r['busy']:
                raise ValueError('本轮仍在处理中，请稍候。')
            elif action=='resume' and r['state']=='paused':
                r.update(state='active',due=0,message='等待重新检查')
            elif action=='check' and r['state']=='active':
                r.update(due=0,message='即将检查队列')
            elif action=='handoff' and r['state']=='handoff' and r['bridge'] and r['bridge']==b.get('bridge'):
                r.update(state='active',due=0,approval=r['bridge'],message='已确认跨账号交接，等待重新核验')
            else:
                raise ValueError('状态已改变，请刷新后重新确认。')
            response=self.info(r)
        self._wake(r['user'])
        return response


    def _valid(self,r):
        return r['state']=='active' and not self.s.stopped.is_set()

    def _note(self,r,text):
        with self.lock:
            if self._valid(r):
                r['message']=text

    def _check(self,r):
        user=r['user']
        settings=r['settings']
        cfg=r['policy']
        for u in sorted({user}|{p['user'] for p in cfg['predecessors']}):
            self.s.snapshot(u,'dispatch')
        parents=_sources(self.s,settings)
        missing={}
        foreign=None
        with self.lock:
            r['parents']=[dict(user=j['user'],id=j['id'],name=j['name'],flag=j['flag']) for j in parents]
        for p in parents:
            if p['active']:
                self._note(r,'等待前序作业离队 · '+p['id'])
                return 0
            if cfg['condition']=='normal':
                if (p['flag']!='normal' or p.get('exitStatus') not in (None,0)
                    or p['report'].get('status')!='normal'):
                    reason='前序未确认正常结束，后续不投递 · '+p['id']
                    if p['flag']=='error' or p.get('exitStatus') not in (None,0):
                        with self.lock:
                            if self._valid(r):
                                r.update(state='paused',message=reason)
                                self._alert(r,'前序异常，已暂停调度')
                    else:
                        self._note(r,reason)
                    return 0
            missing.setdefault(p['user'],[]).append(p['id'])
            if p['user']!=user:
                foreign=p
        occupied=0
        departed=set()
        # An approved continuation shares its original dispatcher's remaining slots.
        members=r['inherited']+r['submitted']
        seen_folders={j['folder'] for j in members}
        extra=[]
        with self.s.ledger.lock:
            for row in _linked(self.s.ledger,r['id']):
                if row['state']=='unknown':
                    raise ValueError('关联批次有回执待核对，请先核对未知项。')
                if row['state']=='accepted' and row['folder'] not in seen_folders:
                    if not row['run']:
                        raise ValueError('关联作业缺少运行标识，请核对回执。')
                    extra.append(dict(user=user,id=row['job_id'],runKey=row['run'],folder=row['folder']))
                    seen_folders.add(row['folder'])
        if extra:
            with self.lock:
                r['inherited'].extend(extra)
            members.extend(extra)
        for j in members:
            job=self.s.job_record(j)
            if not batches._matches(job,j['folder']):
                raise ValueError('作业目录与原批次不匹配。')
            if job['active']:
                occupied+=1
                r['seen'].add(job['id'])
                with self.lock:
                    r['departed'].discard(job['id'])
            elif job['id'] not in r['departed']:
                if (job['id'] not in r['seen'] and not (job.get('timing') or {}).get('at')
                        and (job['flag'] not in ('normal','error') or job['report'].get('sourceConflict'))
                        and _within_grace(self.s.ledger,job)):
                    self._note(r,'回执已收到，但未见在队记录或结束日志。等待 5 分钟后按编号核验调度器 · '+job['id'])
                    return 0
                missing.setdefault(user,[]).append(job['id'])
                departed.add(job['id'])
        if not self.s.app.demo:
            for u,ids in missing.items():
                keys=sorted(set(ids))
                for offset in range(0,len(keys),60):
                    if self.s.app.accounts[u].call('dispatchAbsent',dict(ids=keys[offset:offset+60])) is not True:
                        self._note(r,'队列与单项核验暂不一致，将稍后再查。')
                        return 0
        with self.lock:
            if not self._valid(r):
                return 0
            r['departed'].update(departed)
            if foreign:
                digest=hashlib.sha256(json.dumps([r['id'],user,settings['parent'],foreign['user'],foreign['id'],foreign.get('runKey',''),
                    foreign['report'].get('path'),foreign['report'].get('size'),foreign['report'].get('stamp'),
                    foreign['report'].get('mtime'),r['files']],sort_keys=True).encode()).hexdigest()
                if r['approval']!=digest:
                    r.update(state='handoff',bridge=digest,message='前序已完成，需核对本地输入与目标账号')
                    self._alert(r,'等待跨账号交接确认')
                    return 0
            if occupied>=cfg['limit']:
                r['message']='已达本批在队上限，等待名额释放。'
            return max(0,min(cfg['burst'],cfg['limit']-occupied,len(r['waiting'])))

    def _alert(self,r,what):
        try:
            detail=r['user']+' · 批次 #'+r['id']+' · '+r['first']
            self.s.ledger.alert(what,detail)
            if self.s.ledger.prefs.get('notify'):
                self.s.push(what,detail)
        except Exception:
            pass

    def tick(self,bid):
        with self.lock:
            r=self.runs.get(str(bid))
            if not r or r['busy']:
                return
        with self.admission[r['user']]:
            self._tick(bid)

    def _tick(self,bid):
        with self.lock:
            r=self.runs.get(str(bid))
            if not r or not self._valid(r) or r['busy']:
                return
            r.update(busy=True,message='正在刷新并核实作业身份')
        try:
            try:
                count=self._check(r)
            except Exception as exc:
                self._note(r,'暂缓投递 · '+str(exc)[:200])
                return
            for _ in range(count):
                with self.lock:
                    if not self._valid(r):
                        return
                    item=r['waiting'][0]
                    r.update(inflight=True,message='投递中 · '+item['file'])
                try:
                    if self.s.stopped.is_set():
                        return
                    result=batches._submit(self.s,item,managed=True)
                    with self.s.ledger.lock:
                        row=self.s.ledger.db.execute('SELECT folder,run FROM batch_items WHERE batch=? AND job_id=?',
                                                     (r['id'],result['id'])).fetchone()
                    if not row or not row['run']:
                        raise ValueError('作业回执有待核对。')
                    with self.lock:
                        r['submitted'].append(dict(user=r['user'],id=result['id'],runKey=row['run'],folder=row['folder']))
                        r['waiting'].pop(0)
                        r['inflight']=False
                        if not r['waiting']:
                            self._retire(r,'done','本批已全部投递，计算进度请查看作业。')
                            self._alert(r,'调度已全部投递')
                            return
                        if self._valid(r):
                            r['message']='本轮已投递，下一轮会重新检查名额。'
                except Exception as exc:
                    with self.lock:
                        self._retire(r,'error','投递已停止，请核对批次回执 · '+str(exc)[:210])
                        self._alert(r,'调度中断，请核对回执')
                    return
                finally:
                    with self.lock:
                        r['inflight']=False
        finally:
            with self.lock:
                r.update(busy=False,updated=int(time.time()),due=time.monotonic()+_INTERVAL)
                self._release(r)

    def handle(self,op,b):
        batches._init(self.s.ledger)
        if op=='queuePolicy':
            user=b.get('user')
            if user not in self.s.app.accounts:
                raise ValueError('请选择目标账号。')
            if self.s.app.demo:
                return dict(flavor='模拟 PBS',version='演示',defaultQueue='batch',maxRunning=None,
                    maxQueued=None,arrayLimit=None,arraySlots=None,serverRead=True,queuesRead=True,truncated=False,
                    queues=[dict(name='batch',enabled=True,started=True,walltime='72:00:00',type='Execution',
                                 maxRunning=None,maxQueued=None)])
            return self.s.app.accounts[user].call(op,{})
        if op=='pipelineStatus':
            return _status(self.s,b)
        if op=='dispatchStage':
            return self.stage(b)
        if op=='dispatchStart':
            return self.start(b)
        if op=='dispatchControl':
            return self.control(b)
        with self.lock:
            self._prune()
            if op=='handoffPreview':
                r=self.runs.get(b.get('batch'))
                if not r or r['state']!='handoff' or r['bridge']!=b.get('bridge'):
                    raise ValueError('交接记录已变化，请刷新调度页。')
                index=int(b.get('index','-1'))
                if not 0<=index<len(r['waiting']):
                    raise ValueError('未找到待交接的输入。')
                plan=batch.verified(r['waiting'][index],managed=True)
                return dict(file=plan['file'],folder=plan['folder'],user=plan['user'],
                            parent=plan['parent'],content=plan['content'],stages=plan.get('stages',[]))
            if op=='dispatchDrop':
                self.drafts.pop(b.get('draft'),None)
                return True
            if op=='dispatchList':
                return dict(rows=[self.info(r) for r in reversed(list(self.runs.values()))],dispatch=self.summary())
        raise ValueError('未识别的调度操作。')

