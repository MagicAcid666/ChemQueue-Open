"""Read-only review of PBS counters. Each ratio uses one qstat observation."""
from collections import Counter, defaultdict
import hashlib
import json
import re
import time

import batch
import folder_scope
import timing


_KINDS = ('final', 'sample', 'missing')
_METRICS = ('cpu', 'memory', 'memoryPct', 'elapsed', 'queue', 'wait', 'total')


def _valid(v, minimum=0):
    return type(v) in (int, float) and minimum <= v < 2**40


def _id(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=True).encode('ascii')).hexdigest()[:24]


def _classify(job, conflict):
    """Use a specific atom count. Never equate the timing module's size bins."""
    r = job.get('report') or {}
    q = r.get('quality') if isinstance(r.get('quality'),dict) else {}
    saved = job.get('timingProfile') if isinstance(job.get('timingProfile'),dict) else {}
    program = r.get('program') or saved.get('program')
    if program not in ('Gaussian', 'ORCA'):
        program = '程序未知'
    incomplete = dict(id='unknown', label=program+' · 未分类', program=program)
    if conflict or saved.get('pipeline') or q.get('mixed'):
        return incomplete
    try:
        p = timing._job_profile(job)
        if not p:
            return incomplete
        known = [saved.get('atomCount')]
        if not r.get('clipped'):
            known.append(q.get('atoms'))
            comp = r.get('composition') or ''
            if re.fullmatch(r'(?:[A-Z][a-z]?[1-9]\d{0,4} *)+', comp):
                known.append(sum(map(int, re.findall(r'\d+', comp))))
        single = re.fullmatch(r'([1-9]\d*) 原子', p['size'])
        if single:
            known.append(int(single[1]))
        exact = {n for n in known if n is not None}
        if len(exact) != 1:
            return incomplete
        atoms = exact.pop()
        if type(atoms) is not int or not 1 <= atoms <= 10000:
            return incomplete
        key = [p['program'], p['kind'], p['method'], atoms]
        return dict(id=_id(key), label=' · '.join(key[:3]+[str(atoms)+' 原子']),
                    program=key[0], calculation=key[1], method=key[2], atoms=atoms)
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        return incomplete


def _time_fields(j, t, started, finished):
    # "seen" is a local clock. Submit/start/end use one server clock only.
    submitted = timing._seconds(j.get('submittedAt')) or timing._seconds(t.get('submitted'))
    wait = queue = total = None
    if submitted and started and submitted <= started and t.get('submitted') in (None, submitted):
        wait = started-submitted
        if (t.get('v') == 1 and t.get('started') == started and t.get('submitted') == submitted
                and not any(t.get(k) for k in ('gap', 'delay', 'invalid', 'hold', 'dependency', 'other'))
                and type(t.get('queue')) is int and t['queue'] == wait
                and all((timing._seconds(j.get(k)) or 0) <= submitted+5 for k in ('eligibleAt', 'queuedAt'))):
            queue = wait
        if finished and finished > started:
            total = finished-submitted
    return dict(wait=wait, queue=queue, total=total)


def _row(j, conflict):
    t = j.get('timing') if isinstance(j.get('timing'),dict) else {}
    meta = j.get('usageMeta')
    legacy = 'usageMeta' not in j
    trusted = isinstance(meta,dict) and type(meta.get('v')) is int and meta['v'] == 1
    raw = j.get('rawState')
    if j.get('scheduler')=='slurm':raw={'COMPLETED':'C','RUNNING':'R','COMPLETING':'E'}.get(raw,raw)
    cores = j.get('cores')
    if type(cores) is not int or not 1 <= cores <= 100000:
        cores = None
    node = j.get('node') or ''
    started = timing._seconds(j.get('started'))
    finished = timing._seconds(j.get('finishedAt')) if raw in ('C','F') else None
    elapsed = timing._wall(j.get('elapsed'))
    cput = timing._wall(j.get('cpuTime'))
    reasons = []
    if raw not in ('C','F','R','E'):
        reasons.append('没有运行或终态读数')
    elif raw in ('C','F') and (not started or not finished or finished <= started):
        reasons.append('终态起止时刻不全或冲突')
    elif raw in ('R','E') and j.get('finishedAt'):
        reasons.append('运行状态与完成时间矛盾')
    if (t.get('invalid') or j.get('runCount') not in (None,0,1)
            or j.get('exitStatus') not in (None,0)
            or (started and t.get('started') not in (None,started))):
        reasons.append('重跑、暂停或退出异常')
    if (not isinstance(node,str) or not re.fullmatch(r'[^\s,+/;]+',node.strip()) or not cores
            or (not legacy and (not trusted or meta.get('single') is not True
                                or type(meta.get('cores')) is not int or meta['cores'] != cores))):
        reasons.append((meta.get('reason') if trusted else '') or '无法核实单节点与核数')
    if not elapsed or not cput:
        reasons.append('运行或 CPU 时间缺失、为零或格式无效')
    elif (t.get('wall') not in (None,elapsed)
          or (started and finished and abs(finished-started-elapsed)>180)
          or (timing._seconds(t.get('at')) and started
              and max(finished or 0,started+elapsed) > t['at']+180)):
        reasons.append('运行计时冲突')
    elif cores and cput > elapsed*cores:
        reasons.append('CPU 利用率超过 100%')
    kind = 'missing' if reasons else 'final' if raw in ('C','F') else 'sample'
    cpu = None if reasons else cput*100/(elapsed*cores)
    times = _time_fields(j,t,started,finished if kind=='final' else None)
    if t.get('invalid') or j.get('runCount') not in (None,0,1) or t.get('started') not in (None,started):
        times = dict(wait=None,queue=None,total=None)
    memory = j.get('memory')
    requested = j.get('requestedMemory')
    basis = 'legacy' if legacy else meta.get('memory') if trusted else 'unknown'
    if (not legacy and basis not in ('total','perCore')) or not _valid(requested) or not requested:
        requested = None
        basis = 'unknown'
    if not _valid(memory) or not (legacy or trusted and meta.get('used') is True):
        memory = None
    pct = memory*100/requested if (memory is not None and requested and kind != 'missing') else None
    if memory is None:
        reasons.append('内存读数或单位缺失')
    if requested is None:
        reasons.append('申请内存或单位缺失')
    if pct is not None and pct>100:
        reasons.append('内存读数超过申请记录')
    if conflict:
        reasons.append('日志归属不明确，仅查看调度记录')
    profile = _classify(j,conflict)
    active = bool(j.get('active'))
    return dict(user=j['user'], id=j['id'], runKey=j.get('runKey',''), name=j.get('name',''), displayName=folder_scope.task_name(j),
                active=active, flag=j.get('flag',''), state=raw, node=node, seen=j.get('seen'),
                sampledAt=timing._seconds(t.get('at')), started=started, finished=finished, kind=kind,
                legacy=legacy, basis=basis, cores=cores, cpu=cpu, memory=memory, memoryPct=pct,
                requested=requested, elapsed=elapsed, cput=cput, notes=reasons,
                profile=profile['id'], label=profile['label'], **times)


def _group(key, items):
    first = items[0]
    stats = {k:timing._stats(r[k] for r in items if r[k] is not None) for k in _METRICS}
    return dict({k:first[k] for k in ('user','kind','cores','requested','basis','label','profile','legacy')},
                key=key, n=len(items), stats=stats,
                over=sum((r['memoryPct'] or 0)>100 for r in items))


def summarize(jobs, params, now, keys=None):
    _USERS = tuple(u for u in batch.ACCOUNT_RESOURCES if batch.PROFILES.get(u,{}).get('scheduler') in ('pbs','slurm'))
    days = params.get('days', 'all' if keys is not None else '90')
    user = params.get('user','')
    scope = params.get('scope', 'all' if keys is not None else 'normal')
    profile = params.get('profile','')
    chosen = params.get('kind','')
    if (days not in ('7','30','90','all') or user not in ('',)+_USERS
            or scope not in ('normal','departed','live','all')
            or chosen not in ('',)+_KINDS or not re.fullmatch(r'(?:[a-f0-9]{24}|unknown)?',profile)):
        raise ValueError('请选择有效的复盘范围。')
    cutoff = 0 if days=='all' else now-int(days)*86400
    paths = Counter((j.get('user'), path) for j in jobs
                    for path in {j.get('batchLog'), (j.get('report') or {}).get('path')} if path)
    rows, profiles = [], {}
    counts = Counter()
    groups = defaultdict(list)
    for j in jobs:
        u = j.get('user')
        if u not in _USERS or (user and user != u):
            continue
        if keys is not None and (u,j['id'],j.get('runKey','')) not in keys:
            continue
        r = j.get('report') or {}
        if cutoff and (timing._seconds(j.get('seen')) or 0) < cutoff:
            continue
        active = bool(j.get('active'))
        normal = not active and j.get('flag')=='normal' and r.get('status')=='normal'
        if ((scope=='normal' and not normal) or (scope=='departed' and active)
                or (scope=='live' and not (active and j.get('rawState') in ('R','E','RUNNING','COMPLETING')))):
            continue
        path = r.get('path')
        conflict = (r.get('sourceConflict') or (path and paths[u,path]>1)
                    or (j.get('batchLog') and path!=j['batchLog']))
        row = _row(j,conflict)
        category = row['profile']
        label = '未分类 · 仅按程序与规格' if category=='unknown' else row['label']
        profiles.setdefault(category,dict(id=category,label=label,n=0))['n'] += 1
        if profile and category!=profile:
            continue
        counts[row['kind']] += 1
        if chosen and chosen!=row['kind']:
            continue
        row['mode'] = 'live' if active else 'normal' if normal else 'other'
        rows.append(row)
        if row['kind']!='missing':
            row['key'] = _id([row[k] for k in ('user','kind','cores','requested','basis','legacy','label','mode')])
            groups[row['key']].append(row)
    summary = [dict(_group(k,values),mode=values[0]['mode']) for k,values in groups.items()]
    summary.sort(key=lambda r: (_KINDS.index(r['kind']), _USERS.index(r['user']),
                                r['label'],r['cores'],r['requested'] or 0,r['mode']))
    rows.sort(key=lambda x: (-(x['seen'] or 0),x['user'],x['id']))
    return dict(asOf=now,days=days,scope=scope,profile=profile,user=user,kind=chosen,
                totals={k:counts[k] for k in _KINDS},jobs=rows,groups=summary,
                profiles=sorted(profiles.values(),key=lambda p:(p['id']=='unknown',-p['n'],p['label'])))


def _examples(now):
    """Offline illustration. No synthetic task goes into the ledger."""
    result = []
    def duration(s):
        return '%02d:%02d:%02d' % (s//3600,s//60%60,s%60)
    for user,(cores,gib) in batch.ACCOUNT_RESOURCES.items():
        for i in range(10):
            started = now-86400*(i+1)
            c = 4 if i in (5,6) and user=='Alpha' else cores
            wall = (3600+i*120 if c==8 else 5200+i*130 if c==4 else 4120+i*240)
            wait = (40+i*6) if c==8 else (125+i*21)
            ratio = (.50,.58,.63,.71,.77,.90,.96,.65,.75,.80)[i] if user=='Alpha' else .84+.01*i
            state = 'C' if i<7 or i==9 else 'R'
            jobid = f'{32000+i}.demo'
            path = 'tutorial-'+jobid+'.log'
            submitted = started-wait
            report = dict(program='Gaussian',route='#P B3LYP/6-31G(d) opt freq',
                          quality=dict(atoms=24),status='normal',path=path)
            result.append(dict(user=user,id=jobid,runKey='demo',name='演示构象 '+str(i+1),
                active=False,flag='normal',node='demo',seen=started+wall+70,
                rawState=state,submittedAt=submitted,started=started,
                finishedAt=started+wall if state=='C' else None,
                timing=dict(v=1,submitted=submitted,started=started,queue=wait,at=started+wall),
                elapsed=duration(wall),cpuTime=duration(round(wall*c*ratio)) if i!=9 else '',
                memory=round(1024*(3.8+.18*i)) if user=='Alpha' else 8300 if i==8 else 2240+160*i,
                cores=c,requestedMemory=gib*1024,report=report,
                usageMeta=dict(v=1,single=True,cores=c,used=True,memory='total')))
    return result


def handle(services, op, b):
    db = services.ledger
    now = int(time.time())
    if op=='usageJob':
        return services.job_record(b)
    bid = b.get('batch','')
    scope = None
    with db.lock:
        if bid:
            import usage_batch
            scope = usage_batch.scope(services,bid)
        jobs = _examples(now) if db.demo and not bid else db.archive()['rows']
    keys = scope.pop('keys') if scope else None
    data = summarize(jobs,b,now,keys)
    return dict(data, demo=bool(db.demo), batch=bid, batchInfo=scope)

