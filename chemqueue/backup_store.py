"""Portable history rows. Run under the caller's ledger lock and transaction."""
from collections import Counter
import hashlib
import json
import math

import pbs
from profiles import BACKUP_PROFILES
from slurm_remote import _SLURM_ID
import state

LABELS={'tasks':'作业历史','projects':'项目','matrix':'项目矩阵','batches':'批次回执',
        'presets':'模板版本','lineage':'追溯快照','messages':'通知','audit':'操作记录','points':'资源趋势'}
CORE=('tasks','projects','messages','audit','points')
# Only job result metadata is portable. Settings, connection caches, credentials,
# file transfer state and pending commands are intentionally not read.
_JOB=set(('user scheduler id name runKey state rawState submitted workdir node stdout stderr queue '
          'group index reason dependencies holdTypes elapsed cpuTime batchLog '
          'started submittedAt queuedAt eligibleAt finishedAt exitStatus runCount cores memory '
          'requestedMemory usageMeta timing timingProfile retryOf starred autoLog '
          'restoredStar restoredHistory').split())
_TEXT=set('user scheduler id name runKey state rawState submitted workdir node stdout stderr queue group index reason dependencies holdTypes elapsed cpuTime batchLog'.split())
_NUM=set('started submittedAt queuedAt eligibleAt finishedAt exitStatus runCount cores memory requestedMemory'.split())
_AUDIT={'user','op','target','result','time','ok'}
_PRIVATE={'password','passphrase','passwd','credential','credentials','sshkey','privatekey',
          'token','confirm','authorization','secret','rawlog','packed','content'}

def _check(ok):
    if not ok:
        raise ValueError('备份记录的格式或关联不正确，请重新选择原始备份。')


def _text(x,n=16384):
    return isinstance(x,str) and len(x)<=n and '\0' not in x


def _number(x):
    return type(x) in (int,float) and math.isfinite(x) and abs(x)<=2**63-1


def _integer(x):
    return type(x) is int and 0<=x<=2**63-1


def _json(v):
    # The ledger prefilters job and report JSON by json.dumps(path), including
    # the default ASCII escaping of non-Latin paths.
    return json.dumps(v,separators=(',',':'),sort_keys=True,allow_nan=False)


def _safe(obj,depth=0):
    _check(depth<40)
    if isinstance(obj,dict):
        for k,v in obj.items():
            _check(_text(k,4096) and k.casefold().replace('_','') not in _PRIVATE and
                   k not in ('__proto__','prototype','constructor'))
            _safe(v,depth+1)
    elif isinstance(obj,list):
        for v in obj:
            _safe(v,depth+1)
    elif isinstance(obj,str):
        _check(_text(obj,4*1024**2))
    elif obj is not None and type(obj) is not bool:
        _check(_number(obj))


def _only(d,fields):
    return {k:v for k,v in d.items() if k in fields}


def extract(con,folder):
    import backup_records
    data=dict(folder=folder or '',tasks=[],projects=[],points=[],messages=[],audit=[],extra=backup_records.extract(con))
    for u,i,seen,active,project,j,r,flag in con.execute(
            'SELECT u,id,seen,active,project,job,report,flag FROM tasks ORDER BY u,id'):
        job=_only(json.loads(j),_JOB)
        report=_only(json.loads(r),state.FIELDS)
        data['tasks'].append([u,i,seen,active,project,job,report,flag])
    data['projects']=[list(row) for row in con.execute('SELECT name,goal FROM projects ORDER BY name')]
    data['points']=[list(row) for row in con.execute('SELECT u,t,free,capacity,jobs,used FROM points ORDER BY u,t')]
    data['messages']=[list(row) for row in con.execute('''SELECT m.ts,m.title,m.detail,m.seen,n.u,n.job_id,n.run
      FROM messages m LEFT JOIN notice_jobs n ON n.message=m.id ORDER BY m.id''')]
    data['audit']=[_only(json.loads(row[0]),_AUDIT) for row in con.execute('SELECT entry FROM audit ORDER BY id')]
    return data


def _valid_id(u,i):
    return _SLURM_ID.match(i) if BACKUP_PROFILES[u]['scheduler']=='slurm' else pbs._pbs_key(i)


def _job(u,i,j,r):
    _check(_text(u) and u in BACKUP_PROFILES and _text(i) and _valid_id(u,i))
    _check(isinstance(j,dict) and not j.keys()-_JOB and j.get('user')==u and j.get('id')==i
           and _text(j.get('name')) and _text(j.get('state'))
           and j['state'] in set(pbs._PBS_STATES.values())|{'other'})
    for k in _TEXT.intersection(j):
        _check(_text(j[k]))
    for k in _NUM.intersection(j):
        _check(j[k] is None or _number(j[k]))
    for k in ('starred','restoredStar','restoredHistory'):
        _check(type(j.get(k,False)) is bool)
    _check(not j.get('restoredStar') or j.get('starred'))
    for k in ('timing','timingProfile','usageMeta','retryOf','autoLog'):
        _check(j.get(k) is None or isinstance(j[k],dict))
    al=j.get('autoLog') or {}
    _check(_text(al.get('saved','')) and _text(al.get('previousPath','')) and _text(al.get('error',''))
           and isinstance(al.get('source',[]),list))
    _check(isinstance(r,dict) and not r.keys()-set(state.FIELDS))
    for field in ('energy','enthalpy','gibbs','zpe','zpeTotal','steps','mtime','size','maxSteps'):
        _check(r.get(field) is None or _number(r[field]))
    for field in ('status','path','program','diagnosis','route','composition','energyKind','stamp'):
        _check(r.get(field) is None or _text(r[field],262144))
    _check(r.get('quality') is None or isinstance(r['quality'],dict))
    modes=r.get('imaginary')
    _check((modes is None and not r.get('hasFreq')) or isinstance(modes,list) and all(map(_number,modes)))


def validate(data):
    import backup_records
    _safe(data)
    _check(isinstance(data,dict) and set(data)==set(CORE)|{'folder','extra'} and _text(data['folder']))
    sizes={'tasks':8,'projects':2,'points':6,'messages':7}
    for k in CORE:
        rows=data[k]
        _check(isinstance(rows,list) and len(rows)<=200000)
        if k in sizes:
            _check(all(isinstance(row,list) and len(row)==sizes[k] for row in rows))
    for u,i,seen,active,p,j,r,f in data['tasks']:
        _check(_integer(seen) and _integer(active) and active<=1 and _text(p,512) and _text(f,40)
               and f in set(state.EVENTS)|set(pbs._PBS_STATES.values())|{'other'})
        _job(u,i,j,r)
    for name,goal in data['projects']:
        _check(_text(name,80) and name.strip() and _integer(goal) and goal<=1000000)
    for u,t,free,cap,n,used in data['points']:
        _check(_text(u) and u in BACKUP_PROFILES and _integer(t) and _integer(n) and
               all(x is None or _number(x) and x>=0 for x in (free,cap,used)))
    for ts,title,detail,seen,u,i,run in data['messages']:
        _check(_integer(ts) and _text(title) and _text(detail,262144) and _integer(seen) and seen<=1)
        _check((u,i,run)==(None,None,None) or _text(u) and u in BACKUP_PROFILES and _text(i) and _valid_id(u,i) and _text(run))
    for entry in data['audit']:
        _check(isinstance(entry,dict) and set(entry)==_AUDIT and _number(entry['time']) and
               type(entry['ok']) is bool and all(_text(entry[k],262144) for k in ('user','op','target','result')))
    for k,n in (('tasks',2),('projects',1),('points',2)):
        _check(len({tuple(r[:n]) for r in data[k]})==len(data[k]))
    _check(isinstance(data['extra'],dict) and set(data['extra'])==set(LABELS)-set(CORE)
           and all(isinstance(v,list) for v in data['extra'].values()))
    backup_records.validate(data['extra'])


def totals(data):
    return [dict(key=k,label=label,total=len((data if k in CORE else data['extra'])[k])) for k,label in LABELS.items()]


def _same_run(old,src):
    a,b=old.get('runKey'),src.get('runKey')
    if a and b and a==b:
        return all(not old.get(k) or not src.get(k) or old[k]==src[k] for k in ('submitted','workdir'))
    # Fresh installations have fresh local keys. Require all PBS evidence
    # before adding a recovered star to a currently observed job.
    return all(src.get(k) and src[k]==old.get(k) for k in ('submitted','workdir','name'))


def _missing(con, rows, sql, key):
    have=Counter(key(r) for r in con.execute(sql))
    for row in rows:
        k=key(row)
        if have[k]:
            have[k]-=1
        else:
            yield row


def _old_ids(con,table,count):
    lo=con.execute('SELECT min(id) FROM '+table).fetchone()[0]
    start=lo-count if lo is not None else 1
    if table=='messages':
        if lo is None:
            mark=con.execute("SELECT v FROM saves WHERE k='notice/highwater/v1'").fetchone()
            if mark:
                start=int(mark[0])+1
        else:
            low=con.execute("SELECT v FROM saves WHERE k='notice/lowwater/v1'").fetchone()
            start=min(1,lo,int(low[0]) if low else 1)-count
            if count:
                con.execute("INSERT OR REPLACE INTO saves VALUES('notice/lowwater/v1',?)",(str(start),))
    return range(start,start+count)


def merge(con,data,apply=False):
    """Compute the same decision under a read snapshot and under BEGIN IMMEDIATE."""
    import backup_records
    results=backup_records.merge(con,data['extra'],apply=apply)
    groups=totals(data)
    add={k:0 for k in CORE}
    job_keys=[]
    new_stars=0
    stars=[]
    for u,i,t,a,project,job,report,flag in data['tasks']:
        row=con.execute('SELECT job FROM tasks WHERE u=? AND id=?',(u,i)).fetchone()
        if row:
            current=json.loads(row[0])
            if job.get('starred') and not current.get('starred') and _same_run(current,job):
                stars.append((u,i,current.get('runKey','')))
                if apply:
                    current.update(starred=True,restoredStar=True)
                    con.execute('UPDATE tasks SET job=? WHERE u=? AND id=?',(_json(current),u,i))
            continue
        add['tasks']+=1
        job_keys.append((u,i))
        new_stars+=int(bool(job.get('starred')))
        if not apply:
            continue
        copy=dict(job,restoredHistory=True)
        if job.get('starred'):
            copy['restoredStar']=True
        if copy.get('autoLog'):
            info=copy.pop('autoLog')
            path=info.get('saved') or info.get('previousPath')
            if path:
                copy['autoLog']=dict(previousPath=path,error='原备份的日志保存位置（未验证） · '+path)
        # A restored PBS observation is not an active job or proof of completion.
        con.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?)',
                    (u,i,t,0,project,_json(copy),_json(report),'unknown' if a else flag))
    for k,query,sql,n in (
        ('projects','SELECT name FROM projects','INSERT INTO projects VALUES(?,?)',1),
        ('points','SELECT u,t FROM points','INSERT INTO points VALUES(?,?,?,?,?,?)',2)):
        missing=list(_missing(con,data[k],query,lambda r:tuple(r[:n])))
        add[k]=len(missing)
        if apply:
            con.executemany(sql,missing)
    sql='''SELECT m.ts,m.title,m.detail,m.seen,n.u,n.job_id,n.run FROM messages m
           LEFT JOIN notice_jobs n ON n.message=m.id'''
    missing=list(_missing(con,data['messages'],sql,lambda r:tuple(r[:3])+tuple(r[4:])))
    add['messages']=len(missing)
    if apply:
        for mid,r in zip(_old_ids(con,'messages',len(missing)),missing):
            con.execute('INSERT INTO messages VALUES(?,?,?,?,?)',(mid,*r[:4]))
            if r[4] is not None:
                con.execute('INSERT INTO notice_jobs VALUES(?,?,?,?)',(mid,*r[4:]))
    missing=list(_missing(con,data['audit'],'SELECT entry FROM audit',
                         lambda r:_json(r if isinstance(r,dict) else json.loads(r[0]))))
    add['audit']=len(missing)
    if apply:
        for mid,r in zip(_old_ids(con,'audit',len(missing)),missing):
            con.execute('INSERT INTO audit VALUES(?,?)',(mid,_json(r)))
    for group in groups:
        k=group['key']
        count=add[k] if k in CORE else results[k]['add']
        group.update(add=count,skip=group['total']-count)
    summary=dict(groups=groups,addStars=new_stars+len(stars),extraStars=len(stars),
                 canRestore=bool(stars or any(g['add'] for g in groups)))
    stamp=hashlib.sha256(_json([job_keys,stars,summary]).encode()).hexdigest()
    return summary,stamp,stars

