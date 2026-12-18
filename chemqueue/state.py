"""Project, results and telemetry store. No SSH passwords or raw logs in SQLite."""
import base64
from collections import Counter
import json
import math
import re
import secrets
import sqlite3
import threading
import time
import zlib

import chem
import folder_scope
import timing

FIELDS = ('status','energy','zpe','zpeTotal','enthalpy','gibbs','imaginary','steps',
          'diagnosis','oscillating','hasFreq','program','energyKind','route','composition',
          'mtime','size','clipped','path','maxSteps','quality','stamp','sourceConflict')
DEFAULT = dict(dark=False, notify=True, starLogs=True, stall=90, folder='', period=60, pageSize=12)
EVENTS = {'normal':'日志显示正常结束','error':'日志显示异常终止','unknown':'已离开队列，结果待核实',
          'stall':'日志长时间未更新','oscillating':'能量可能振荡'}


def unpack(record):
    if 'text' in record:
        return record['text']
    b = zlib.decompressobj().decompress(base64.b64decode(record['packed'], validate=True), 7*1024*1024)
    for encoding in ('utf-8-sig', 'gb18030'):
        try:
            return b.decode(encoding)
        except UnicodeError:
            pass
    return b.decode('utf8', 'replace')


def analyze(record):
    text=unpack(record)
    values = chem.analyze(text)
    values['composition']=composition(values)
    if record.get('clipped') and record.get('header') and (not values.get('route') or not values['composition']):
        head=chem.analyze(unpack({'packed':record['header']}))
        if not (head.get('program') and values.get('program') and head['program']!=values['program']):
            values['composition']=values['composition'] or composition(head)
            values['route']=values.get('route') or head.get('route','')
    values.update({k:record.get(k) for k in ('path','mtime','clipped','size','stamp')})
    try:
        import quality
        values['quality']=quality.extract(text,values)
    except Exception:
        # A missing or malformed optional diagnostic must not lose the job summary.
        values['quality']=None
    return values


def changed_file(previous,current):
    return (previous.get('path')==current.get('path') and (
        bool(previous.get('stamp') and current.get('stamp') and previous['stamp']!=current['stamp'])
        or (previous.get('mtime') and current.get('mtime') and abs(previous['mtime']-current['mtime'])>1)
        or (previous.get('size') is not None and current.get('size') is not None
            and previous['size']!=current['size'])))


def composition(record):
    atoms=Counter(a[0] for a in (record.get('coordinates') or []))
    if not atoms or 'X' in atoms:
        return ''
    return ' '.join(k+str(atoms[k]) for k in sorted(atoms))


def brief(record):
    out={k: record.get(k) for k in FIELDS}
    out['composition']=out.get('composition') or composition(record)
    return out


def auto_name(j):
    folder = j.get('workdir') or j.get('stdout','').rsplit('/',1)[0]
    name = folder.rstrip('/').rsplit('/',1)[-1] or '未分组'
    return (name + (' · '+j['group'] if j.get('group') else ''))[:80]


def capacity_match(nodes,cores,gib):
    """Return fitting nodes, [] for definitely unavailable, None for an incomplete sample."""
    fit=[]
    uncertain=not nodes
    for n in nodes:
        if n.get('status') in ('busy','down'):
            continue
        free=n.get('free')
        if (n.get('status') not in ('idle','partial') or free is None or
                not (0<=free<=(n.get('total') or 0)) or not n.get('total')):
            uncertain=True
            continue
        if free<cores:
            continue
        ram,total,physical=(n.get(k) for k in ('memFree','memTotal','physical'))
        if (ram is None or ram<0 or not physical or physical<=0 or total is None or total<physical):
            uncertain=True
            continue
        available=min(physical,ram-(total-physical))
        if available>=1024*gib:
            fit.append(n)
    return None if uncertain and not fit else fit


class Ledger:
    def __init__(self, path=':memory:', demo=False):
        self.db = sqlite3.connect(str(path),check_same_thread=False,timeout=8)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.demo = demo
        self.retry_offset = {}
        self.star_rechecks = {}
        self.scope_updates = {}
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS saves(k TEXT PRIMARY KEY,v TEXT);
            CREATE TABLE IF NOT EXISTS tasks(u TEXT,id TEXT,seen INTEGER,active INTEGER,
              project TEXT,job TEXT,report TEXT,flag TEXT,PRIMARY KEY(u,id));
            CREATE TABLE IF NOT EXISTS projects(name TEXT PRIMARY KEY,goal INTEGER);
            CREATE TABLE IF NOT EXISTS points(u TEXT,t INTEGER,free INTEGER,capacity INTEGER,
              jobs INTEGER,used REAL,PRIMARY KEY(u,t));
            CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,ts INTEGER,title TEXT,detail TEXT,seen INTEGER);
            CREATE TABLE IF NOT EXISTS notice_jobs(message INTEGER PRIMARY KEY,u TEXT,job_id TEXT,run TEXT);
            CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,entry TEXT);
        """)
        row=self.db.execute("SELECT v FROM saves WHERE k='settings'").fetchone()
        self.prefs=dict(DEFAULT,**(json.loads(row[0]) if row else {}))
        self.prefs.setdefault('nodeAlerts',{})
        self.prefs.setdefault('monitorFolders',{u:[] for u in folder_scope.HOSTS})
        self.prefs.setdefault('monitorIncludes',{u:[] for u in folder_scope.HOSTS})
        self.prefs.setdefault('monitorModes',{u:'exclude' for u in folder_scope.HOSTS})
        self.prefs.setdefault('monitorRevision',0)
        self.announce=None
        if demo:
            self.seed()

    def seed(self):
        now=int(time.time())
        for u,total in [('Alpha',320),('Beta',224)]:
            for i in range(1,337):
                f=0.52+0.21*math.sin(i/7)+0.15*math.cos(i/15+len(u))
                self.db.execute("INSERT INTO points VALUES(?,?,?,?,?,?)",
                    (u,now-i*1800,int(total*f),total,int((1-f)*21),round((1-f)*184,1)))
        for n,phase in enumerate(('normal','normal','error')):
            name=('TS_sample','Reactant_opt','Failed_SCF')[n]
            path='/demo/Alpha/'+name+'.log'
            j=dict(user='Alpha',id='%d.pbs01'%(501+n),name=name,state='completed',
                   workdir='/demo/Alpha',stdout=path,elapsed='08:23:30',cores=16)
            r=brief(analyze(dict(text=chem.demo_log(name,phase),clipped=False)))
            r.update(path=path,mtime=now-3600)
            self.db.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?)",
                      ('Alpha',j['id'],now-3600,0,'示例反应路径',json.dumps(j),json.dumps(r),phase))
        self.db.execute("INSERT INTO projects VALUES('示例反应路径',5)")
        self.db.commit()

    def save(self, **changes):
        with self.lock:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO saves VALUES('settings',?)",(json.dumps(dict(self.prefs,**changes)),))
            self.prefs.update(changes)

    def record(self, entry):
        with self.lock,self.db:
            self.db.execute("INSERT INTO audit(entry) VALUES(?)",(json.dumps(entry),))
            self.db.execute("DELETE FROM audit WHERE id <= (SELECT max(id) FROM audit)-500")

    def history(self):
        with self.lock:
            return [json.loads(r[0]) for r in self.db.execute("SELECT entry FROM audit ORDER BY id DESC LIMIT 500")]

    def alert(self,title,detail,job=None):
        with self.lock,self.db:
            if job and folder_scope.hidden(self,job):
                return
            mid=self.db.execute("""INSERT INTO messages(id,ts,title,detail,seen)
                SELECT 1+max(ifnull((SELECT max(id) FROM messages),0),
                       ifnull((SELECT CAST(v AS INTEGER) FROM saves WHERE k='notice/highwater/v1'),0)),
                       ?,?,?,0""",
                                (int(time.time()),title,detail)).lastrowid
            if job:
                self.db.execute("INSERT INTO notice_jobs VALUES(?,?,?,?)",
                                (mid,job['user'],job['id'],job.get('runKey','')))
            self.db.execute("DELETE FROM messages WHERE id IN (SELECT id FROM messages ORDER BY id DESC LIMIT -1 OFFSET 300)")
            self.db.execute("DELETE FROM notice_jobs WHERE message NOT IN (SELECT id FROM messages)")

    def _notice_account(self,msg):
        # An orphaned job link cannot establish membership in a selected
        # directory. Keep independent capacity and application notices visible.
        link=self.db.execute('SELECT u FROM notice_jobs WHERE message=?',(msg['id'],)).fetchone()
        if link:
            return link['u']
        if msg['title'] in EVENTS.values():
            return msg['detail'].partition(' · ')[0]
        return None

    def _notice_record(self, msg):
        # Old alerts predate structured links. Only allow an exact account,
        # name and full ID match to a record that also predates this version.
        link=self.db.execute('SELECT * FROM notice_jobs WHERE message=?',(msg['id'],)).fetchone()
        if link:
            user,job_id,run=link['u'],link['job_id'],link['run']
        elif msg['title'] in EVENTS.values():
            user,sep,rest=msg['detail'].partition(' · ')
            name,sep2,tail=rest.rpartition(' · ')
            job_id,run=tail.partition(' ')[0],''
            if not (sep and sep2 and user and name and job_id):
                return None
        else:
            return None
        row=self.db.execute('SELECT * FROM tasks WHERE u=? AND id=?',(user,job_id)).fetchone()
        if not row:
            return None
        j=json.loads(row['job'])
        if j.get('runKey','')!=run or j.get('user')!=user or j.get('id')!=job_id:
            return None
        if not link:
            if j.get('name')!=name:
                return None
            for fmt in ('%a %b %d %H:%M:%S %Y','%Y-%m-%d %H:%M:%S'):
                try:
                    submitted=time.mktime(time.strptime(j.get('submitted') or '',fmt))
                except (ValueError,OverflowError):
                    continue
                if submitted>msg['ts']:
                    return None
                break
        j.update(active=bool(row['active']),project=row['project'],seen=row['seen'],
                 report=json.loads(row['report']),flag=row['flag'])
        return j

    def notice_job(self, mid):
        with self.lock:
            msg=self.db.execute('SELECT * FROM messages WHERE id=?',(mid,)).fetchone()
            job=self._notice_record(msg) if msg else None
            if not job or folder_scope.hidden(self,job):
                raise ValueError('未找到与此通知匹配的原作业，记录可能已更新。')
            return job

    def messages(self,read=False):
        with self.lock,self.db:
            filtered=folder_scope.filtered(self)
            rows=[]
            for r in self.db.execute('SELECT * FROM messages ORDER BY id DESC LIMIT 300'):
                msg=dict(r)
                job=self._notice_record(msg) if filtered or read else None
                if job and folder_scope.hidden(self,job):
                    continue
                # A recycled PBS id can invalidate an old link. Never surface
                # the previous run's notice by associating it with the new run.
                if filtered and not job and folder_scope.roots(self,self._notice_account(msg)):
                    continue
                rows.append(msg)
                if read:
                    msg['seen']=1
                    if job:
                        prefix='%s · %s · %s'%(job['user'],job.get('name',''),job['id'])
                        if msg['detail'].startswith(prefix):
                            msg['displayDetail']=('%s · %s · %s'%(job['user'],folder_scope.task_name(job),job['id'])
                                                  +msg['detail'][len(prefix):])
                        msg['target']='active' if job['active'] else 'archive'
                        # Display the current result on an old departure alert without
                        # changing the original event, read flag or job identity.
                        if (not job['active'] and msg['title']==EVENTS['unknown']
                                and job['flag'] in ('normal','error')
                                and (job['report'].get('path') or '').lower().endswith('.log')
                                and not job['report'].get('sourceConflict')):
                            msg['displayTitle']=EVENTS[job['flag']]+' · 已核实'
                    elif msg['title'].endswith(' · 资源已满足'):
                        rule=re.match(r'^(\d+) 核 / (\d+) GiB', msg['detail'])
                        if rule:
                            msg.update(target='capacity',cores=int(rule[1]),gib=int(rule[2]))
            if read:
                self.db.executemany('UPDATE messages SET seen=1 WHERE id=? AND seen=0',[(r['id'],) for r in rows])
            return dict(rows=rows,count=sum(not r['seen'] for r in rows))

    def node_rule(self,user,cores=None,gib=None):
        with self.lock:
            rules=dict(self.prefs['nodeAlerts'])
            if cores is None:
                rules.pop(user,None)
            else:
                rule=rules.get(user,{})
                if (rule.get('cores'),rule.get('gib'))==(cores,gib):
                    return
                rules[user]=dict(cores=cores,gib=gib,ready=False)
            self.save(nodeAlerts=rules)

    def check_nodes(self,user,nodes):
        with self.lock:
            rules=dict(self.prefs['nodeAlerts'])
            rule=rules.get(user)
            if not rule:
                return
            cores,gib=rule['cores'],rule['gib']
            fit=capacity_match(nodes,cores,gib)
            if fit is None or bool(fit)==rule['ready']:
                return
            rules[user]=dict(rule,ready=bool(fit))
            self.save(nodeAlerts=rules)
            if not fit:
                return
            best=max(fit,key=lambda n:n['free'])
            title=user+' · 资源已满足'
            detail='%d 核 / %d GiB · %d 台节点符合估算，%s 空闲 %d 核。以实际调度为准。'%(
                cores,gib,len(fit),best.get('name') or '单机最多',best['free'])
            self.alert(title,detail)
        if self.announce and self.prefs['notify'] and not self.demo:
            self.announce(title,detail)

    def _folder_label(self,job):
        # Legacy implicit labels can still have a saved matrix. Never attach
        # a new task to an explicit project just because a basename matches.
        label=auto_name(job)
        if self.db.execute('SELECT 1 FROM projects WHERE name=?',(label,)).fetchone():
            return '未归类'
        return label

    def _reserve_project(self,name):
        if not self.db.execute('SELECT 1 FROM projects WHERE name=?',(name,)).fetchone():
            # Disambiguate legacy automatic labels before promoting a name.
            self.db.execute("UPDATE tasks SET project='未归类' WHERE project=?",(name,))
            self.db.execute('INSERT INTO projects VALUES(?,0)',(name,))

    def project(self, name, goal, members):
        name=name.strip()
        if not name or len(name)>80 or any(ord(c)<32 for c in name):
            raise ValueError('请输入 1–80 个字符的项目名称。')
        with self.lock,self.db:
            if folder_scope.filtered(self):
                existing=self.db.execute('SELECT u,job,report FROM tasks WHERE project=?',(name,))
                first=existing.fetchone()
                if first and folder_scope.hidden_row(self,first) and all(folder_scope.hidden_row(self,r) for r in existing):
                    raise ValueError('已有同名项目在监控范围外，请换一个名称或先在文件夹监控中恢复该项目。')
            if name in ('未归类','全部项目'):
                raise ValueError('该名称为系统分组，请换一个项目名称。')
            self._reserve_project(name)
            if goal!='':
                if not goal.isdecimal() or int(goal)>1000000:
                    raise ValueError('计划任务数需要为 0 至 1000000 的整数。')
                self.db.execute('INSERT OR REPLACE INTO projects VALUES(?,?)',(name,int(goal)))
            if not isinstance(members,list):
                raise ValueError('任务列表无效。')
            for u,i in members:
                if folder_scope.blocked_id(self,u,i):
                    raise ValueError('作业目录不在监控范围内，请刷新后再选。')
                changed=self.db.execute('UPDATE tasks SET project=? WHERE u=? AND id=?',(name,u,i))
                if changed.rowcount!=1:
                    raise ValueError('所选作业记录已变化，请刷新后重新选择。')
        return True

    def star(self, user, job_id, name, workdir, submitted, value):
        """Keep the star with the local job record when it leaves PBS."""
        if not job_id or value not in ('true', 'false'):
            raise ValueError('无效的关注设置。')
        with self.lock,self.db:
            row=self.db.execute('SELECT job,active,flag,seen,report FROM tasks WHERE u=? AND id=?',
                                (user,job_id)).fetchone()
            job=json.loads(row['job']) if row else {}
            if not row or folder_scope.blocked_id(self,user,job_id) or any((job.get(k) or '')!=v for k,v in (
                    ('name', name), ('workdir', workdir), ('submitted', submitted))):
                raise ValueError('任务记录已变化，请刷新后再试。')
            job['starred']=value=='true'
            job.pop('restoredStar',None)
            if job['starred'] and (job.get('autoLog') or {}).get('error'):
                job.pop('autoLog',None)
            key=(user,job_id,job.get('runKey',''))
            self.star_rechecks.pop(key,None)
            # A late star may need fresh evidence. Never rebind a completed
            # result or an unverified restored record to a newly found file.
            if (job['starred'] and not row['active'] and row['flag']=='unknown'
                    and row['seen']<=int(time.time())-1800 and not job.get('restoredHistory')
                    and not (job.get('autoLog') or {}).get('saved')):
                r=json.loads(row['report'])
                if not r.get('sourceConflict') and (r.get('stamp') or (job.get('batchLog') and not r.get('path'))):
                    self.star_rechecks[key]=time.monotonic()+1800
            self.db.execute('UPDATE tasks SET job=? WHERE u=? AND id=?',
                            (json.dumps(job),user,job_id))
            return job['starred']

    def archive(self):
        with self.lock:
            goals=dict(self.db.execute("SELECT name,goal FROM projects ORDER BY name COLLATE NOCASE"))
            named=list(goals)
            rows=[]
            blocked=set()
            for r in self.db.execute('SELECT * FROM tasks ORDER BY seen DESC, u, id DESC'):
                j=json.loads(r['job'])
                j.update(active=bool(r['active']),project=r['project'],seen=r['seen'],report=json.loads(r['report']),flag=r['flag'])
                if folder_scope.hidden(self,j):
                    blocked.add(j['project'])
                    continue
                goals.setdefault(j['project'],0)
                rows.append(j)
            for project in blocked.difference(r['project'] for r in rows):
                goals.pop(project,None)
            result=dict(goals=goals,rows=rows)
            if goals.keys()-set(named):
                result['named']=[k for k in named if k in goals]
            return result

    def _poll_rows(self,u,now):
        cutoff=now-1800
        self.star_rechecks={k:v for k,v in self.star_rechecks.items() if v>time.monotonic()}
        yield from self.db.execute('SELECT * FROM tasks WHERE u=? AND (active=1 OR seen>?) ORDER BY seen DESC,id',(u,cutoff))
        for user,i,key in self.star_rechecks:
            if user!=u:
                continue
            r=self.db.execute("SELECT * FROM tasks WHERE u=? AND id=? AND active=0 AND flag='unknown' AND seen<=?",(u,i,cutoff)).fetchone()
            if r:
                j=json.loads(r['job'])
                if j.get('starred') and j.get('runKey','')==key:
                    yield r

    def prior(self,u):
        with self.lock:
            result,pending=[],[]
            for r in self._poll_rows(u,int(time.time())):
                if not r['active'] and r['flag']!='unknown':
                    continue
                j=json.loads(r['job'])
                report=json.loads(r['report'])
                if j.get('restoredHistory') or folder_scope.hidden(self,dict(j,report=report)):
                    continue
                path=j.get('batchLog') or report.get('path') or ''
                alias={}
                if report.get('scopePath') and report.get('scopeRoot') and report.get('path') and (
                        not j.get('batchLog') or j['batchLog'] in (report['scopePath'],report['path'])):
                    path=report['path']
                    alias=dict(scopePath=report['scopePath'],scopeRoot=report['scopeRoot'])
                if path or j.get('state') not in ('held','queued'):
                    target=result if r['active'] else pending
                    target.append(dict(id=j['id'],path=path,active=bool(r['active']),batch=bool(j.get('batchLog')),started=j.get('started'),
                        finishedAt=j.get('finishedAt'),submittedAt=j.get('submittedAt'),seen=r['seen'],
                        stamp=report.get('stamp'),size=report.get('size'),mtime=report.get('mtime'),
                        sourceConflict=bool(report.get('sourceConflict')),
                        name=j['name'],workdir=j.get('workdir',''),stdout=j.get('stdout',''),
                        group=j.get('group',''),index=j.get('index',''),**alias))
            # The worker checks at most 32 departed jobs per poll. Rotate
            # retries so a batch of missing logs cannot block every later job.
            start=self.retry_offset.get(u,0) if len(pending)>32 else 0
            if start>=len(pending):
                start=0
            self.retry_offset[u]=start+32 if start+32<len(pending) else 0
            return result+(pending[start:]+pending[:start])[:32]

    def remember(self,u,path,report,job=None):
        with self.lock,self.db:
            if job:
                row=self.db.execute('SELECT * FROM tasks WHERE u=? AND id=?',(u,job['id'])).fetchone()
                if not row or json.loads(row['job']).get('runKey','')!=job.get('runKey',''):
                    raise ValueError('作业记录已更新，请刷新后再打开。')
            else:
                matches=[r for r in self.db.execute('SELECT * FROM tasks WHERE u=? AND instr(report,?)>0',
                         (u,json.dumps(path))) if json.loads(r['report']).get('path')==path]
                row=matches[0] if len(matches)==1 else None
            if row:
                if folder_scope.hidden_row(self,row):
                    return
                previous=json.loads(row['report'])
                if path not in (previous.get('path'),json.loads(row['job']).get('batchLog')):
                    return
                if not self.demo and (previous.get('sourceConflict') or
                        (not row['active'] and row['flag'] in ('normal','error') and changed_file(previous,report))):
                    if job:
                        raise ValueError('历史日志已变化，已保留原作业的分析记录。')
                    return
                flag=row['flag']
                if not row['active'] and report.get('status') in ('normal','error'):
                    flag=report['status']
                saved=brief(report)
                if previous.get('scopePath') and previous.get('path')==path and not changed_file(previous,report):
                    saved.update(scopePath=previous['scopePath'],scopeRoot=previous.get('scopeRoot'))
                if not saved.get('stamp') and previous.get('path')==path and not changed_file(previous,report):
                    saved['stamp']=previous.get('stamp')
                self.db.execute('UPDATE tasks SET report=?,flag=? WHERE u=? AND id=?',
                    (json.dumps(saved),flag,u,row['id']))

    def register(self,r,project=''):
        j=dict(user=r['user'],id=r['id'],name=r['name'],workdir=r.get('workdir',''),
               stdout=r.get('log',''),state='queued',rawState='Q',elapsed='',runKey=secrets.token_hex(12))
        if r.get('log'):
            # Batch directories are unique. This path is known before the first
            # poll, even when the job starts and finishes between two polls.
            j['batchLog']=r['log']
        with self.lock,self.db:
            if project and project not in ("未归类","全部项目"):
                self._reserve_project(project)
            # A new PBS submission may recycle an archived number. A live
            # snapshot can arrive before registration and must be kept.
            self.db.execute('''INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(u,id) DO UPDATE SET seen=excluded.seen,active=1,
                project=excluded.project,job=excluded.job,report=excluded.report,flag=excluded.flag
                WHERE tasks.active=0''',
                (j['user'],j['id'],int(time.time()),1,project or self._folder_label(j),json.dumps(j),'{}','queued'))
            if project:
                self.db.execute('UPDATE tasks SET project=? WHERE u=? AND id=?',(project,j['user'],j['id']))

    def trends(self,days):
        with self.lock:
            rows=list(self.db.execute('SELECT * FROM points WHERE t>=? ORDER BY t',
                    (int(time.time())-86400*days,)))
            return [dict(r) for r in rows]

    def observe(self,u,snap):
        now=int(time.time())
        clock=snap.get('serverTime',now)
        jobs=snap['jobs']
        reported=snap.pop('reports',{})
        notices=[]
        def note(j,flag,report):
            detail=report.get('diagnosis','') if flag in ('error','oscillating') else ''
            if flag=='unknown' and report.get('sourceConflict'):
                detail='同一路径的日志已被替换，请到远程文件中核对。'
            notices.append((EVENTS[flag],'%s · %s · %s %s'%(u,folder_scope.task_name(j),j['id'],detail or ''),j))
        with self.lock,self.db:
            scope=folder_scope.policy(self,u)
            skipped={}
            updates={}
            if scope:
                # Suppress before state transitions, statistics and alerts.
                # Exclusion cannot be interpreted as evidence of departure.
                skipped={j['id']:folder_scope._pbs_folder(j) for j in jobs
                         if folder_scope._pbs_hidden(folder_scope._pbs_folder(j),**scope)}
                jobs=snap['jobs']=[j for j in jobs if j['id'] not in skipped]
                reported={i:r for i,r in reported.items() if i not in skipped
                          and not folder_scope._pbs_hidden(folder_scope.report_path(r,scope),**scope)}
            prior={}
            for r in self._poll_rows(u,now):
                if r['id'] in skipped:
                    if r['active']:
                        key=(r['id'],json.loads(r['job']).get('runKey',''))
                        updates[key]=skipped[r['id']]
                elif not folder_scope.hidden_row(self,r,stored_only=True):
                    prior[r['id']]=r
            def read(i,old):
                r=json.loads(old['report']) if old else {}
                val=reported.get(i)
                if val:
                    # Losing access to the calculation must not turn a previously
                    # identified chemistry log into a scheduler diagnostic.
                    if ((r.get('path') or '').lower().endswith(('.log','.gout','.orcaout','.out'))
                            and re.search(r'\.[oe]\d+(?:\[\d*\])?(?:[-._][\w.-]+)?$',val['path'],re.I)
                            and not val['path'].lower().endswith(('.log','.gout','.orcaout','.out'))):
                        return r
                    # Replacement at the same path can hide behind an identical length and mtime.
                    if (r.get('path')==val['path'] and r.get('stamp') and val.get('stamp')
                            and r['stamp'].split('-',2)[:2]!=val['stamp'].split('-',2)[:2]):
                        r['sourceConflict']=True
                        return r
                    if r.get('sourceConflict'):
                        return r
                    if (r.get('path'),r.get('mtime'),r.get('size'),r.get('stamp'))!=(val['path'],val['mtime'],val.get('size'),val.get('stamp')):
                        try:
                            short_result=brief(analyze(val))
                            if (short_result['clipped'] and r.get('path')==val['path']
                                    and (val.get('size') or 0)>(r.get('size') or 0)
                                    and (val.get('mtime') or 0)>=(r.get('mtime') or 0)):
                                for k in ('energy','zpe','zpeTotal','gibbs','enthalpy'):
                                    if short_result.get(k) is None:
                                        short_result[k]=r.get(k)
                                if not val.get('header') and not re.search(
                                        r'(?im)^\s*(?:Entering Gaussian System|\*\s*O\s+R\s+C\s+A\s*\*|--Link1--|Link1:)',unpack(val)):
                                    for k in ('route','composition'):
                                        short_result[k]=short_result.get(k) or r.get(k,'')
                            r=short_result
                        except Exception:
                            pass
                    if val.get('scopePath') and val.get('scopeRoot') and r.get('path')==val['path']:
                        r.update(scopePath=val['scopePath'],scopeRoot=val['scopeRoot'])
                return r
            for j in jobs:
                i=j['id']
                old=prior.pop(i,None)
                if not old and j.get('submitted'):
                    archived=self.db.execute('SELECT * FROM tasks WHERE u=? AND id=?',(u,i)).fetchone()
                    if archived and not folder_scope.hidden_row(self,archived,stored_only=True) and json.loads(archived['job']).get('submitted')==j['submitted']:
                        old=archived
                j.pop('starred',None)
                if old:
                    previous=json.loads(old['job'])
                    folder=previous.get('workdir','').rstrip('/')
                    # PBS can shorten or replace the requested name. The unique
                    # batch directory and full PBS id still identify the run.
                    if previous.get('restoredHistory') and not (previous.get('submitted') and j.get('submitted')):
                        old=None
                    elif (previous.get('submitted') and j.get('submitted')
                            and previous['submitted']!=j['submitted']):
                        old=None
                    elif previous.get('batchLog') and folder and (
                            j.get('workdir','').rstrip('/')==folder or
                            (not j.get('workdir') and j.get('stdout','').startswith(folder+'/'))):
                        j['batchLog']=previous['batchLog']
                        j['workdir']=folder
                    elif (previous.get('name')!=j['name'] or (previous.get('batchLog') and j.get('workdir'))
                          or (folder and j.get('workdir') and folder!=j['workdir'].rstrip('/'))):
                        old=None
                    if old:
                        for field in ('submitted','workdir'):
                            if not j.get(field) and previous.get(field):
                                j[field]=previous[field]
                        if previous.get('starred'):
                            j['starred']=True
                            if previous.get('restoredStar'):
                                j['restoredStar']=True
                        if previous.get('retryOf'):
                            j['retryOf']=previous['retryOf']
                        if (previous.get('autoLog') or {}).get('saved'):
                            j['autoLog']=previous['autoLog']
                j['runKey']=previous.get('runKey','') if old else secrets.token_hex(12)
                timing.observe(j,previous if old else None,clock,self.prefs['period'])
                report=read(i,old)
                flag=j['state']
                # A conflicting report preserves earlier evidence only. Use
                # the scheduler state until departure, then require review.
                if flag not in ('queued','held') and not report.get('sourceConflict'):
                    if report.get('status') in ('normal','error') and (i in reported or (old and old['flag']==report['status'])):
                        flag=report['status']
                    elif flag=='running' and report.get('mtime') and clock-report['mtime']>=60*self.prefs['stall'] and i in reported:
                        flag='stall'
                    elif flag=='running' and report.get('oscillating'):
                        flag='oscillating'
                if flag in EVENTS and (not old or old['flag']!=flag):
                    note(j,flag,report)
                project=old['project'] if old else ('示例反应路径' if self.demo and u=='Alpha' else self._folder_label(j))
                self.db.execute('INSERT OR REPLACE INTO tasks VALUES(?,?,?,?,?,?,?,?)',
                    (u,i,now,1,project,json.dumps(j),json.dumps(report),flag))
                j.update(project=project,flag=flag,report=report)
            for i,old in prior.items():
                if not old['active'] and (i not in reported or old['flag']!='unknown'):
                    continue
                j=json.loads(old['job'])
                key=(u,i,j.get('runKey',''))
                if not old['active'] and key in self.star_rechecks:
                    prev=json.loads(old['report'])
                    new=reported[i]
                    self.star_rechecks.pop(key,None)
                    if prev.get('path') and (new.get('path')!=prev['path'] or not new.get('stamp') or
                            (new.get('size') or 0)<(prev.get('size') or 0) or
                            (new.get('mtime') or 0)<(prev.get('mtime') or 0) or
                            (new.get('size')==prev.get('size') and new.get('stamp')!=prev.get('stamp'))):
                        continue
                r=read(i,old)
                flag=r.get('status')
                if r.get('sourceConflict') or flag not in ('normal','error'):
                    flag='unknown'
                if old['flag']!=flag:
                    note(j,flag,r)
                final=(snap.get('accounting') or {}).get(i)
                if final and old['active'] and j.get('scheduler')=='slurm':
                    j.update(finishedAt=final.get('finishedAt'),exitStatus=final.get('exitStatus'),
                             rawState=final['state'],state='completed')
                    for key in ('elapsed','cpuTime','requestedMemory','usageMeta','cores'):
                        if key in final:j[key]=final[key]
                    if final.get('elapsed') and j.get('timing'):
                        j['timing']['wall']=timing._wall(j['elapsed'])
                        j['timing']['at']=final['finishedAt']
                    if final.get('started'):
                        j['started']=final['started']
                timing.depart(j,clock)
                # A first observation of departure after an outage or a long
                # exclusion must still get a full late-log retry window. Later
                # polls must never extend that window indefinitely.
                seen=now if old['active'] and flag=='unknown' else old['seen']
                self.db.execute('UPDATE tasks SET active=0,flag=?,report=?,job=?,seen=? WHERE u=? AND id=?',
                                (flag,json.dumps(r),json.dumps(j),seen,u,i))
            nodes=[n for n in snap.get('nodes',[]) if n['status'] not in ('down','unknown')]
            # qstat can succeed while pbsnodes is unavailable. Preserve the
            # personal trends and leave a gap only for the unknown node data.
            mem=[j.get('memory') for j in jobs if j['state']=='running']
            free=sum(n['free'] or 0 for n in nodes) if nodes else None
            capacity=sum(n['total'] or 0 for n in nodes) if nodes else None
            self.db.execute('INSERT OR REPLACE INTO points VALUES(?,?,?,?,?,?)',
                (u,now//60*60,free,capacity,len(jobs),None if None in mem else round(sum(mem)/1024,2)))
            self.db.execute('DELETE FROM points WHERE t<?',(now-8*86400,))
            self.scope_updates[u]=updates
        for title,detail,job in notices:
            self.alert(title,detail,job)
        self.check_nodes(u,snap.get('nodes') or [])
        if notices and self.announce and self.prefs['notify'] and not self.demo:
            if len(notices)>1:
                self.announce('ChemQueue · '+u,'%d 个作业状态变化，请查看通知中心'%len(notices))
            else:
                self.announce(*notices[0][:2])
        snap['observed']=now
        return snap

