"""Desktop services for the local PBS web API."""
import base64
from datetime import datetime
import json
import os
import posixpath
from pathlib import Path, PureWindowsPath
import re
import secrets
import threading
import time

import chem
import profiles
import folder_scope
import ester_local
import transfer
from connection import ROOT, HOSTS, AccessError, Unreachable
from files_remote import _RF_DATA, _RF_SCRIPT, _RF_PRIVATE
from mobile import Pairing
from state import Ledger, analyze, changed_file

try:
    import native
except ImportError:
    native=None


_RESULT_SUFFIX = re.compile(
    r'(?:^|\.)(?:txt|log|out|err|lis|lst|stdout|stderr|gout|orcaout|output)(?:[._-]\d+)?$',
    re.I | re.ASCII)
_PBS_RESULT = re.compile(r'\.[oe]\d+(?:\[\d*\])?(?:[-._][\w.-]+)?$',re.I)


def validate_result_name(name):
    if (not name or name.startswith('.') or _RF_PRIVATE.search(name) or re.search(r'[\x00-\x1f<>:/\\|?*"]',name)
        or len(name)>180 or PureWindowsPath(name).is_reserved() or name.rstrip(' .')!=name):
        raise ValueError('请选择支持的计算文件或结果日志。')
    # The final format takes precedence over any PBS job ID in the stem.
    if _RESULT_SUFFIX.search(name) or _RF_DATA.search(name) or name.upper() in ('OUTCAR','OSZICAR','REPORT'):
        return name
    # Mask Windows .com executables and unknown dotted suffixes on PBS logs.
    if name.lower().endswith('.com') or _RF_SCRIPT.search(name):
        return name+'.txt'
    match=_PBS_RESULT.search(name)
    if match:
        return name+'.txt' if '.' in match.group()[1:] else name
    raise ValueError('请选择支持的计算文件或结果日志。')


def _download_targets(base):
    suffix=base.name[-8:] if base.name.lower().endswith('.com.txt') else base.suffix
    stem=base.name[:len(base.name)-len(suffix)]
    for n in range(1001):
        yield base if not n else base.with_name('%s (%d)%s'%(stem,n,suffix))


def _finish_download(part,base):
    # Resolve collisions at commit time, including simultaneous downloads.
    for target in _download_targets(base):
        try:
            if os.name=='nt':
                part.rename(target)  # Windows refuses to replace an existing file.
            else:
                os.link(part,target)
        except FileExistsError:
            continue
        return target
    raise ValueError('下载目录中的同名文件过多，请更换目录或整理已有副本。')


def demo_read(path):
    name=path.split('/')[-1].split('.')[0]
    status='error' if name=='Failed_SCF' else 'normal' if name in ('TS_sample','Reactant_opt') else 'running'
    text=chem.demo_log(name,status)
    return dict(path=path,text=text,mtime=int(time.time()),size=len(text.encode()),clipped=False)


class Services:
    def __init__(self,app):
        self.app=app
        self.cache={}
        self.latest_nodes={}
        self.fetch={u:threading.Lock() for u in HOSTS}
        self.last={u:0 for u in HOSTS}
        self.stopped=threading.Event()
        self.pair=Pairing(self._mobile_snapshots)
        self.ledger=Ledger(demo=bool(app.demo))
        self.desktop=False
        self.notified=set()
        self.remembered=set()
        self.starlogs=None
        from dispatch import Dispatcher
        self.dispatcher=Dispatcher(self)
        from waves import Wave
        self.wave=Wave(self)
        from ranged import Downloads
        self.ranges=Downloads(self)
        from review import Review
        self.review=Review(self)

    def start(self,desktop=False):
        self.desktop=desktop
        if self.app.demo or not HOSTS:
            return
        data=profiles.DATA/'local'
        data.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.ledger.db.close()
        self.ledger=Ledger(data/'history.sqlite3')
        if not self.ledger.prefs['folder']:
            downloads=profiles.DATA/'downloads'
            downloads.mkdir(exist_ok=True)
            self.ledger.save(folder=str(downloads))
        self.ledger.announce=self.push
        from starlogs import StarLogs
        self.starlogs=StarLogs(self)
        for u,a in self.app.accounts.items():
            profile=profiles.PROFILES[u]
            password=native.get_password(u) if native and native.vault_available() else ''
            if password:self.remembered.add(u)
            if profile['autoConnect']:
                if profile['authMode'] in ('key','keyBuiltin'):
                    a.auth=profile['authMode']
                elif password:
                    a.restore(password)
        self.starlogs.start()
        for u in HOSTS:
            threading.Thread(target=self.loop,args=(u,),daemon=True).start()

    def push(self,title,detail):
        try:
            if native and self.desktop:
                native.notify(title,detail)
        except Exception:
            pass

    def loop(self,u):
        while not self.stopped.wait(4):
            account=self.app.accounts[u]
            period=self.ledger.prefs['period']
            if not period or account.auth=='off' or time.time()-self.last[u]<period:
                continue
            try:
                self.snapshot(u,'timer')
                self.notified.discard(u)
            except Exception:
                if u not in self.notified:
                    self.ledger.alert(u+' · 暂未读到队列','请检查网络、主机密钥或登录状态。上一次快照保留在历史记录中。')
                    self.notified.add(u)

    def snapshot(self,u,mode='manual'):
        started=time.time()
        with self.fetch[u]:
            acct=self.app.accounts[u]
            if not self.app.demo and acct.auth=='off':
                raise AccessError('请先连接服务器。')
            last=self.last[u]
            if (mode!='dispatch' and u in self.cache and last==self.cache[u].get('observed') and
                (last>=int(started) and mode!='manual' or (mode=='timer' and time.time()-last<max(5,self.ledger.prefs['period']-3)) or
                 (mode=='auto' and time.time()-last<max(5,self.ledger.prefs['period']-5)))):
                return self._display_snapshot(u)
            self.last[u]=time.time()
            if self.app.demo:
                d=self.app.demo
                snap=d.call(u,'snapshot',{})
                snap['disks']=[dict(name='home',path='/demo/'+u,total=4200*2**30,free=1361*2**30),
                                dict(name='tmp',path='/tmp',total=250*2**30,free=98*2**30)]
                snap['reports']={}
                for j in snap['jobs']:
                    if j['state']=='running':
                        snap['reports'][j['id']]=demo_read(j['stdout'])
                    if j['name']=='Water_freq':
                        j['dependencies']='afterany:1001.pbs01'
                    if j['name']=='Ethane_NMR':
                        j['dependencies']='afterok:2001.pbs02'
            else:
                try:
                    request={'old':self.ledger.prior(u),**folder_scope.policy(self.ledger,u)}
                    snap=acct.call('snapshot',request)
                except Exception:
                    self.observe_nodes(u,[])
                    raise
            with self.ledger.lock:
                self.ledger.observe(u,snap)
                snap['monitorRevision']=self.ledger.prefs.get('monitorRevision',0)
                self.cache[u]=snap
                self.latest_nodes[u]=(snap['observed'],snap.get('nodes') or [])
                self.last[u]=snap['observed']
            if self.starlogs:
                self.starlogs.wake(u)
            return snap

    def _display_snapshot(self,u):
        # A failed poll must preserve the last successful queue observation.
        # Overlay standalone capacity readings only for display.
        snap=self.cache[u]
        latest=self.latest_nodes.get(u)
        if latest and latest[0]!=snap.get('observed'):
            return dict(snap,nodes=latest[1],nodesObserved=latest[0])
        return snap

    def _mobile_snapshots(self):
        with self.ledger.lock:
            return {u:self._display_snapshot(u) for u in self.cache}

    def observe_nodes(self,u,nodes):
        with self.ledger.lock:
            self.latest_nodes[u]=(time.time(),nodes)
            self.ledger.check_nodes(u,nodes)

    def download(self,u,path,folder=None,*,expected=None,check=None,commit=None):
        if self.app.demo:
            raise ValueError('离线演示不向磁盘写入模拟结果，请在真实连接中选择计算文件。')
        if folder is None:
            folder=self.ledger.prefs['folder']
        if not folder:
            raise ValueError('请先在设置中选择本地下载目录。')
        root=Path(folder)
        if not root.is_dir():
            raise ValueError('本地下载目录不存在。')
        original=path.rsplit('/',1)[-1]
        name=validate_result_name(original)
        base=root/name
        part=root/('.cq-'+secrets.token_hex(12)+'.part')
        count=0
        stamp=None
        account=self.app.accounts[u]
        out=part.open('xb')
        try:
            with out:
                while True:
                    if check:
                        check()
                    block=account.call('resultPart',dict(path=path,offset=str(count)))
                    if count==0:
                        stamp=block['stamp']
                        size=block['size']
                        if expected and (stamp!=expected['stamp'] or size!=expected['size']):
                            raise ValueError('远程文件已变化，已取消本次下载。')
                    if (stamp!=block['stamp'] or block['size']!=size or block['offset']!=count or
                        block['name']!=original):
                        raise ValueError('文件在下载过程中发生变化，请稍后重试。')
                    chunk=base64.b64decode(block['data'],validate=True)
                    out.write(chunk)
                    count+=len(chunk)
                    if count==size:
                        break
                    if count>size or not chunk or self.stopped.is_set():
                        raise ValueError('传输未完成。')
            target=(commit or _finish_download)(part,base)
            return dict(path=str(target),size=count)
        finally:
            if part.exists():
                part.unlink()

    def settings(self):
        return dict(self.ledger.prefs,vaultAvailable=bool(native and native.vault_available() and not self.app.demo),desktop=self.desktop,remembered=sorted(self.remembered),
                    startup=bool(not self.app.demo and native and native.startup_enabled()))

    def job_record(self,b):
        u=b.get('user')
        if u not in HOSTS or not b.get('id'):
            raise ValueError('请选择有效作业。')
        db=self.ledger
        with db.lock:
            row=db.db.execute('SELECT * FROM tasks WHERE u=? AND id=?',(u,b['id'])).fetchone()
            j=json.loads(row['job']) if row else {}
            if (not row or j.get('user')!=u or j.get('id')!=b['id']
                    or j.get('runKey','')!=b.get('runKey','')):
                raise ValueError('作业已变化，请刷新记录再操作。')
            j.update(active=bool(row['active']),project=row['project'],seen=row['seen'],
                     report=json.loads(row['report']),flag=row['flag'])
            if folder_scope.hidden(db,j):
                raise ValueError('此作业不在当前监控范围。请在「设置 → 文件夹监控」中调整目录并刷新。')
            return j

    def verify_output(self,job,record):
        """Check the original and latest ledger entries after the SSH read."""
        if self.app.demo:
            return
        for j in (job,self.job_record(job)):
            r=j.get('report') or {}
            if r.get('sourceConflict'):
                raise ValueError('日志归属存在冲突，请到远程文件核实。')
            if not r.get('path') or record.get('path')!=r['path']:
                continue
            old,new=r.get('stamp'),record.get('stamp')
            replaced=old and new and old.split('-',2)[:2]!=new.split('-',2)[:2]
            growing=(j['active'] and (record.get('size') or 0)>(r.get('size') or 0)
                     and (record.get('mtime') or 0)>=(r.get('mtime') or 0))
            if replaced or (changed_file(r,record) and not growing):
                raise ValueError('历史日志已变化，已保留原作业的分析记录。请到远程文件核实。')

    def job_files(self,j,*,automatic=False):
        r=j.get('report') or {}
        if r.get('sourceConflict'):
            raise ValueError('日志归属存在冲突，请在远程文件中核实作业目录后手动选择文件。')
        log=j.get('batchLog') or r.get('path') or ''
        folder=j.get('workdir') or posixpath.dirname(j.get('stdout') or '')
        if self.app.demo:
            log=log or j.get('stdout') or posixpath.join(folder,j['name']+'.log')
            return dict(files=[dict(path=path,name=posixpath.basename(path),kind=kind,stamp='demo',size=1024)
                               for path,kind in [(posixpath.splitext(log)[0]+'.gjf','input'),(log,'log')]])
        if not log and (not folder or j.get('group')):
            raise ValueError('没有匹配到这个作业的结果路径，请在远程文件中核对目录。')
        request=dict(log=log,folder=folder,name=j['name'])
        if automatic:
            with self.ledger.lock:
                scope=folder_scope.policy(self.ledger,j['user'])
                if scope:
                    if folder_scope.log_hidden(self.ledger,j):
                        raise ValueError('该日志不在当前监控范围内。')
                    # Re-resolve an approved directory alias at both ends of
                    # the transfer. The receipt always refers to the real file.
                    request.update(scope,log=folder_scope.report_path(r,scope,recheck=True),expectedPath=r['path'])
        data=self.app.accounts[j['user']].call('jobFiles',request)
        for f in data['files']:
            if f['kind']!='log':
                continue
            if (j.get('started') and f['mtime']+180<j['started']) or (
                    not j.get('active') and changed_file(r,f)):
                exc=ValueError('服务器日志与原作业记录不一致，可能已被后一次计算覆盖。请到远程文件核实。')
                exc.source_changed=True
                raise exc
        return data

    def read_input(self,j,path):
        f=next((f for f in self.job_files(j)['files'] if f['kind']=='input' and f['path']==path),None)
        if not f or not path.lower().endswith(('.gjf','.com')) or not 0<f['size']<=1024*1024:
            raise ValueError('请选择该作业对应、大小不超过 1 MiB 的 Gaussian 输入。')
        if self.app.demo:
            return ('%nprocshared=8\n%mem=8GB\n#p b3lyp/6-31g(d) opt freq\n\n'
                    'ChemQueue sample\n\n0 1\nC -0.650 0 0\nO 0.715 0.052 0\n'
                    'H -1.035 0.505 0.871\nH -1.021 0.526 -0.891\nH -0.986 -1.036 0.001\nH 1.053 0.948 0.176\n\n')
        part=self.app.accounts[j['user']].call('resultPart',dict(path=path,offset=0))
        raw=base64.b64decode(part['data'],validate=True)
        if (part['name']!=f['name'] or part['stamp']!=f['stamp'] or part['size']!=f['size']
                or part['offset'] or len(raw)!=f['size'] or b'\0' in raw):
            raise ValueError('输入文件已变化或不是文本，请核对原文件。')
        for codec in ('utf-8-sig','gb18030'):
            try:
                return raw.decode(codec)
            except UnicodeDecodeError:
                pass
        raise ValueError('无法按 UTF-8 或 GB18030 读取输入文件。')

    def handle(self,op,b):
        base=self.app
        db=self.ledger
        u=b.get('user')
        if not isinstance(op,str):
            raise ValueError('请求格式错误。')
        if u and op in ('queuePolicy','dispatchStage','dispatchStart','continueSubmit','prepareBatch','submitBatch','beginBatch'):
            profiles.queue_scheduler(u)
        if op in ('folderRules','folderPreview','folderApply'):
            return folder_scope.handle(self,op,b)
        if op in ('tidyPreview','tidyConfirm'):
            import tidy
            return tidy.handle(self,op,b)
        if op in ('backupCreate','backupPreview','backupRestore'):
            import backup
            return backup.handle(self,op,b)
        if op.startswith('traj'):
            import trajectory
            return trajectory.handle(self,op,b)
        if op.startswith('lineage'):
            import lineage
            return lineage.handle(self,op,b)
        if op.startswith('scan'):
            import scan
            return scan.handle(self,op,b)
        if op.startswith('sensitivity'):
            import sensitivity
            return sensitivity.handle(self,op,b)
        if op.startswith('preset'):
            import presets
            return presets.handle(self,op,b)
        if op in ('cfUpload','cfArchive','cfExample','cfPair','cfAnalyze'):
            import conform
            return conform.handle(self,op,b)
        if op in ('reviewPlan','reviewInspect','reviewUpdate','reviewStart','reviewLogs',
                  'reviewVerify','reviewStatus','reviewCancel','reviewFolder'):
            return self.review.handle(op,b)
        if op in ('queuePolicy','dispatchStage','dispatchStart','dispatchDrop','dispatchList',
                  'dispatchControl','pipelineStatus','handoffPreview'):
            return self.dispatcher.handle(op,b)
        if op in ('continuePreview','continueSubmit'):
            import continuation
            return continuation.handle(self,op,b)
        if op in ('wavePick','waveStart','waveStatus','waveView','waveFolder','waveCancel'):
            return self.wave.handle(op,b)
        if op in ('wpExample','wpPreview','wpStatus','wpStart','wpCancel','wpFolder','wpDraw','wpView'):
            return self.wave.path.handle(op,b)
        if op in ('prepareBatch','submitBatch','beginBatch','batchHistory','batchDetail','batchJob','batchResolve'):
            import batches
            return batches.handle(self,op,b)
        if op in ('pathUpload','pathRemote','pathSources','pathFlow','pathExample','pathCheck','pathDiscard'):
            import transition
            return transition.handle(self,op,b)
        if op in ('usageStats','usageJob'):
            import usage
            return usage.handle(self,op,b)
        if op=='timingStats':
            import timing
            return timing.handle(self,b)
        if op in ('energyArchive','energyUpload','energyRead','energyCompute','energyExample',
                  'energyPairRemote','energyPairList','energyPairUpload'):
            import energy
            return energy.handle(self,op,b)
        if op in ('matrixView','matrixSave','matrixSeed','matrixPreview','matrixCheck','matrixJob','matrixExample'):
            import matrix
            return matrix.handle(self,op,b)
        if op=='qualityRead':
            import quality
            return quality.handle(self,b)
        if op=='rescue':
            import rescue
            return rescue.handle(self,b)
        if op and op.startswith('pack'):
            import packjobs
            return packjobs.handle(self,op,b)
        if op in ('tsStatus','tsOpen','tsJobs','tsDetail','tsGaussian',
                  'tsPrepare','tsSubmit','tsCancel'):
            import tsflow_local
            write=op in ('tsSubmit','tsCancel')
            target=(b.get('name') or b.get('id') or '')[:160]
            try:
                result=tsflow_local.handle(op,b,demo=bool(base.demo))
            except Exception as exc:
                if write:
                    base.entry('TSFlow',op,target,str(exc)[:200],False)
                raise
            if write:
                base.entry('TSFlow',op,target,str(result.get('id',''))+' · '+str(result.get('status','')),True)
            return result
        if op in ('esOpen','esPick','esStructure','esInput','esStatus'):
            return ester_local.handle(op,b,demo=bool(base.demo))
        if op=='readStructure':
            name=b.get('name','').lower()
            content=b.get('content','')
            if name.endswith(('.com','.gjf')):
                return ester_local.parse_deck(content)
            if name.endswith(('.log','.out','.gout')):
                analysis=chem.analyze(content)
                if not analysis['coordinates']:
                    raise ValueError('在选定日志的可读范围中没有找到完整的三维坐标。')
                atoms=analysis['coordinates']
                result=[str(len(atoms)),'ChemQueue Cartesian coordinates (angstrom)']
                result.extend('%s %.10f %.10f %.10f'%tuple(a) for a in atoms)
                return dict(xyz='\n'.join(result)+'\n')
            raise ValueError('请使用 XYZ、Gaussian 笛卡尔输入或日志。')
        if op=='settings':
            return self.settings()
        if op=='prefs':
            options={}
            for k in ('dark','notify','starLogs'):
                if k in b:
                    options[k]=b[k]=='true'
            if 'period' in b:
                period=int(b['period'])
                if period not in (0,30,60,180):
                    raise ValueError('刷新间隔无效。')
                options['period']=period
            if 'pageSize' in b:
                if b['pageSize'] not in ('12','24','48','96','200'):
                    raise ValueError('请选择有效的每页任务数。')
                options['pageSize']=int(b['pageSize'])
            if 'stall' in b:
                t=int(b['stall'])
                if t<5 or t>1440:
                    raise ValueError('日志停滞阈值为 5 到 1440 分钟。')
                options['stall']=t
            if 'startup' in b and not base.demo and native:
                native.set_startup(b['startup']=='true')
            db.save(**options)
            if self.starlogs and options.get('starLogs'):
                self.starlogs.wake()
            return self.settings()
        if op=='folder':
            if not native or base.demo:
                raise ValueError('请在正式桌面版中设置下载目录。')
            chosen=native.choose_folder(db.prefs['folder'])
            if chosen:
                db.save(folder=chosen)
                if self.starlogs:
                    self.starlogs.wake()
            return db.prefs['folder']
        if op=='phone':
            if b.get('action')=='stop':
                self.pair.stop()
            if b.get('action')=='start':
                if base.demo:
                    raise ValueError('演示模式不会开放网络端口。')
                return self.pair.start(b.get('ip'))
            return self.pair.info()
        if op=='notices':
            messages=db.messages(b.get('read')=='true')
            messages['dispatch']=self.dispatcher.summary()
            return messages
        if op=='noticeJob':
            return db.notice_job(b.get('id',''))
        if op=='testNotice':
            db.alert('ChemQueue · 通知测试','本机通知中心已启用。')
            self.push('ChemQueue · 通知测试','任务监控已启用。')
            return True
        if op=='archive':
            return db.archive()
        if op=='trends':
            return db.trends(7 if b.get('days')=='7' else 1)
        if op=='project':
            members=json.loads(b.get('members','[]'))
            with db.lock:
                result=db.project(b['name'], b.get('goal',''), members)
                moved={(user,job_id) for user,job_id in members}
                for user,cache in list(self.cache.items()):
                    for j in cache.get('jobs',[]):
                        if (user,j['id']) in moved:
                            j['project']=b['name'].strip()
                return result
        if u not in HOSTS:
            raise ValueError('请选择服务器。')
        acct=base.accounts[u]
        if op=='probe' and not base.demo:
            return acct.call('probe',{})
        if op=='rediscoverLog':
            import logmatch
            return logmatch.rediscover(self,b)
        if op in ('rangePlan','rangeStart','rangePause','rangeList','rangeDiscard','rangeOpen',
                  'rangeLeave','rangeForget'):
            return self.ranges.handle(op,b)
        if op=='nodeAlert':
            if b.get('enabled')=='false':
                db.node_rule(u)
            elif b.get('enabled')=='true':
                c,g=b.get('cores',''),b.get('gib','')
                if (not re.fullmatch('[0-9]{1,4}',c) or not re.fullmatch('[0-9]{1,4}',g)
                        or not 1<=int(c)<=1024 or not 1<=int(g)<=8192):
                    raise ValueError('请核对整数核数和内存。')
                with db.lock:
                    db.node_rule(u,int(c),int(g))
                    when,nodes=self.latest_nodes.get(u,(0,[]))
                    if time.time()-when<=75:
                        db.check_nodes(u,nodes)
            else:
                raise ValueError('请选择开启或关闭资源提醒。')
            return db.prefs['nodeAlerts']
        if op=='star':
            with db.lock:
                job_id=b.get('id','')
                value=db.star(u,job_id,b.get('name',''),b.get('workdir',''),
                              b.get('submitted',''),b.get('value'))
                for j in self.cache.get(u,{}).get('jobs',[]):
                    if j['id']==job_id:
                        j['starred']=value
                        j.pop('restoredStar',None)
                if self.starlogs and value:
                    self.starlogs.wake(u)
                return value
        if op=='forget' and not base.demo and native:
            native.forget_password(u)
            self.remembered.discard(u)
            return True
        if op in ('login','logout') and not base.demo:
            self.ranges.pause_user(u)
            with self.fetch[u]:
                if op=='logout':
                    transfer.close(self,u)
                    acct.close()
                else:
                    password=b.pop('password','')
                    acct.login(b.get('mode'),password)
                    if b.get('remember')=='true' and acct.auth=='password' and native:
                        native.save_password(u,password)
                        self.remembered.add(u)
                with db.lock:
                    self.cache.pop(u,None)
                    self.latest_nodes.pop(u,None)
                self.last[u]=0
                return acct.auth
        if op=='snapshot':
            return self.snapshot(u,b.get('kind','manual'))
        if op in ('uploadBegin','uploadChunk','uploadFinish','uploadAbort'):
            return transfer.handle(self,op,b)
        if op=='analyze':
            path=b['path']
            job=self.job_record(dict(b,id=b['jobId'])) if b.get('jobId') else None
            if job and path not in (job['report'].get('path'),job.get('batchLog')):
                raise ValueError('作业与日志路径不匹配，请刷新后重试。')
            if job and _PBS_RESULT.search(path) and not _RESULT_SUFFIX.search(path):
                raise ValueError('这是 PBS 的排错输出。请在作业详情中重新识别计算日志，或到工作目录选择 .log。')
            record=demo_read(path) if base.demo else acct.call('analysis',{'path':path})
            if job:
                if record.get('path')!=path:
                    raise ValueError('作业与日志路径不匹配，请刷新后重试。')
                self.verify_output(job,record)
            result=analyze(record)
            with db.lock:
                if job:
                    self.verify_output(job,record)
                db.remember(u,record['path'],result,job)
            return result
        if op=='formchk':
            import checkpoint
            return checkpoint.convert(self,b)
        if op in ('download','downloadAs','esRemote','esRemoteAs','waveRemote','waveRemoteAs'):
            wave=op.startswith('waveRemote')
            if wave:
                if not re.search(r'\.(?:fchk|fch|cub|cube)\Z',b['path'],re.I):
                    raise ValueError('请选择格式化检查点或 Cube 文件。')
                if base.demo:
                    return self.wave.select(b['path'])
            es=op.startswith('esRemote')
            if es:
                if base.demo:
                    return dict(path='',message='离线演示，未下载或启动 Ester Studio。')
                if not re.search(r'\.(?:log|out|gjf|com|inp|xyz|fchk|mol|sdf|pdb|molden|hess)$',b['path'],re.I):
                    raise ValueError('此文件不能直接交给 Ester Studio，请尝试从分析页面发送结构。')
            folder=None
            if op.endswith('As'):
                if not native or base.demo:
                    raise ValueError('请在正式桌面版中选择本次下载目录。')
                validate_result_name(b['path'].rsplit('/',1)[-1])
                folder=native.choose_folder(db.prefs['folder'])
                if not folder:
                    return None
            try:
                result=self.download(u,b['path'],folder) if folder else self.download(u,b['path'])
            except OSError:
                raise ValueError('本地保存失败，请检查目录写入权限、路径长度和可用空间。') from None
            if wave:
                try:
                    return self.wave.select(result['path'])
                except (OSError,ValueError) as exc:
                    raise ValueError('文件已保存到 '+result['path']+'。'+str(exc)) from None
            if es:
                try:
                    opened=ester_local.open_result(Path(result['path']))
                    if isinstance(opened,dict):
                        opened['downloaded']=result['path']
                    return opened
                except ValueError as exc:
                    raise ValueError('文件已保存到 '+result['path']+'。'+str(exc)) from None
            return result
        raise ValueError('不支持的功能。')

