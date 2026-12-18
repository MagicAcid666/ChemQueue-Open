"""Local PBS timing summaries. Only compact counters and calculation classes are saved."""
from bisect import insort
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
import math
import re
import time

import batch
import ester_local
import quality


_DAY = 86400
_WAIT = ('queue', 'dependency', 'hold', 'other')
_MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()


def _seconds(value):
    if type(value) in (float, int) and 0 < value < 253402300800:
        return int(value)


def _legacy_time(text):
    """The old submitted string has no zone. Use local time only for descriptive totals."""
    match = re.fullmatch(r'[A-Za-z]{3}\s+([A-Za-z]{3})\s+(\d{1,2}) (\d\d):(\d\d):(\d\d) (\d{4})',
                         str(text or '').strip())
    try:
        if match:
            day, hour, minute, second, year = map(int, match.groups()[1:])
            dt = datetime(year, _MONTHS.index(match[1])+1, day, hour, minute, second)
        else:
            dt = datetime.strptime(str(text), '%Y-%m-%d %H:%M:%S')
        return _seconds(dt.timestamp())
    except (OverflowError, OSError, ValueError):
        return None


def _wall(value):
    match = re.fullmatch(r'(\d{1,6}):([0-5]\d):([0-5]\d)', str(value or '').strip())
    if match:
        h, m, s = map(int, match.groups())
        return h*3600 + m*60 + s


def _phase(job):
    raw = job.get('rawState')
    hold = (job.get('holdTypes') or '').strip().lower()
    after = re.search(r'(?:^|,)\s*after(?:ok|any|notok|start)?\s*:', job.get('dependencies') or '', re.I)
    if job.get('scheduler')=='slurm':
        if raw!='PENDING':return ''
        if hold=='u':return 'hold'
        if hold:return 'other'
        if after or job.get('reason')=='Dependency':return 'dependency'
        return 'other' if job.get('dependencies') else 'queue'
    if raw == 'H' and hold == 'u':
        return 'hold'
    if raw == 'H' and after and hold in ('s', '', 'n'):
        return 'dependency'
    if raw == 'Q' and hold in ('', 'n') and not after:
        # A before* clause constrains another job. Unknown dependency types are ambiguous.
        deps = (job.get('dependencies') or '').strip()
        if not deps or all(re.match(r'\s*before\w*:', dep, re.I) for dep in deps.split(',')):
            return 'queue'
    if raw in ('H', 'W', 'Q'):
        return 'other'
    return ''


def observe(job, previous, clock, period):
    """Update one matching run. Attribute a short interval to its last observed state."""
    previous = previous or {}
    if any(job.get(k) and previous.get(k) and job[k] != previous[k]
           for k in ('user', 'id', 'runKey', 'submitted')):
        previous = {}
    if previous.get('timingProfile'):
        job.setdefault('timingProfile', previous['timingProfile'])
    old = previous.get('timing') or {}
    t = dict(old) if old.get('v') == 1 else {'v': 1}
    job['timing'] = t
    now = _seconds(clock)
    if not now:
        t['gap'] = True
        return
    if t.pop('departed', None):
        t.pop('known', None)
        t['gap'] = True
    gap = 2 * (period if period in (30, 60, 180) else 60) + 15
    submitted = _seconds(job.get('submittedAt')) or _seconds(job.get('queuedAt')) or t.get('submitted')
    started = _seconds(job.get('started')) or t.get('started')
    raw, phase = job.get('rawState'), _phase(job)
    at = t.get('at')
    wall = _wall(job.get('elapsed'))
    if (raw in ('S', 'U', 'B', 'X','SUSPENDED','STOPPED','REQUEUED') or job.get('runCount') not in (None, 0, 1)
            or job.get('exitStatus') not in (None, 0)
            or (t.get('started') and started != t['started']) or (started and phase)
            or (wall is not None and wall < t.get('wall', 0))):
        t['invalid'] = True
    if wall is not None:
        t['wall'] = wall
    # A later eligible/queue timestamp can expose a hold or routing delay that
    # fell entirely between polls. Do not classify this as ordinary queue time.
    if submitted and any((_seconds(job.get(k)) or 0) > submitted+5
                         for k in ('eligibleAt', 'queuedAt')):
        t['delay'] = True
    if (not submitted or submitted > now or (started and not submitted <= started <= now)
            or (t.get('submitted') and t['submitted'] != submitted) or (at and now < at)):
        t['gap'] = True
    if not t.get('started') and not t.get('gap'):
        left, right = at or submitted, started or now
        last = t.get('phase') if at else phase
        if started and not at and not phase:
            # An immediate start may precede the first Q snapshot. Do not infer a
            # long plain wait from a running job first seen late in its lifetime.
            eligible = _seconds(job.get('eligibleAt'))
            if (started == submitted or (started - submitted <= gap and
                    (now - submitted <= gap or eligible == submitted))) and not job.get('dependencies'):
                last = 'queue'
        if last not in _WAIT or not 0 <= right-left <= gap:
            t['gap'] = True
        else:
            t[last] = t.get(last, 0) + right-left
    t.update(at=now, submitted=submitted, started=started, phase=phase)


def depart(job, clock):
    """Terminal poll time is an availability bound, never a completion timestamp."""
    if _seconds(clock) and job.get('timing'):
        job['timing'].setdefault('departed', int(clock))
        # A normal log may only become visible on a follow-up poll.
        job['timing']['known'] = max(job['timing'].get('known', 0), int(clock))


def _profile(program, route, atoms, q):
    if (program not in ('Gaussian', 'ORCA') or not isinstance(route, str)
            or not route or len(route) >= 320 or q.get('mixed') or q.get('orcaOptions') or not atoms):
        return None
    # Unsupported workflows must not fall through into the single-point or
    # unconstrained optimization classes merely because they share a basis.
    if re.search(r'\b(?:gen|genecp|chkbasis|oniom|genchk|external|pseudo|neb|bomd|admp|saddle|restart|'
                 r'td|tddft|cis|counterpoise|modredundant|force|stable|polar|optfreq|eomccsd|'
                 r'numgrad|scrf\s*=\s*(?:read|check))\b', route, re.I):
        return None
    params = {}
    quality._conditions('', dict(program=program, route=route), params)
    if params.get('mixed'):
        return None
    method, basis = [str(params.get(k) or q.get(k) or '').upper() for k in ('method', 'basis')]
    if quality._COMPOSITE.fullmatch(method) and basis == method+' 内置基组':
        basis = 'BUILTIN'
    if (not re.fullmatch(r'(?:[A-Z0-9()+,.*_-]{1,60}|(?:RO?|U)?B3LYP/G)', method)
            or not re.fullmatch(r'[A-Z0-9()+,.*_-]{1,60}', basis)):
        return None
    if basis in ('GEN', 'GENECP', 'CHKBASIS') or method == 'IOP':
        return None
    level = method + '/' + basis
    for key in ('solvent', 'dispersion'):
        val = params.get(key) or q.get(key)
        if key == 'dispersion' and val and val.casefold() == quality.intrinsic_dispersion(method).casefold():
            # Part of the method identifier already, not another input keyword.
            continue
        if val and val != '关键词未见 SCRF':
            if not re.fullmatch(r'[A-Za-z0-9=()+,.*_\s-]{1,96}', val):
                return None
            level += ' ' + ''.join(val.upper().split())
    freq = bool(re.search(r'\b(?:freq|numfreq|anfreq)\b', route, re.I))
    if re.search(r'\birc\b', route, re.I):
        kind = 'IRC'
    elif re.search(r'\bscan\b', route, re.I):
        kind = '扫描'
    elif re.search(r'\bnmr\b', route, re.I):
        kind = 'NMR'
    elif params.get('target') or q.get('target'):
        kind = '过渡态优化' if (params.get('target') or q.get('target')) == 'ts' else '几何优化'
        if freq:
            kind += ' + 频率'
    elif freq:
        kind = '频率'
    else:
        kind = '单点能'
    width = 1 if atoms <= 10 else 2 if atoms <= 20 else 5 if atoms <= 50 else 10 if atoms <= 100 else 20
    lo = (atoms-1)//width*width+1
    size = ('%d' % lo if width == 1 else '%d–%d' % (lo, lo+width-1)) + ' 原子'
    return dict(program=program, kind=kind, method=level, size=size)


def input_profile(content, *, exact=False):
    """Best-effort classification of the signed Gaussian input. Never save geometry or title."""
    try:
        deck = ester_local.parse_deck(content)
        header = re.split(r'\n[ \t]*\n', content.replace('\r', '').strip(), 1)[0]
        route = ' '.join(line.strip() for line in header.splitlines() if not line.lstrip().startswith(('%', '!')))
        atoms = int(deck['xyz'].split('\n', 1)[0])
        result = _profile('Gaussian', route, atoms, {})
        if result and exact:
            result['atomCount'] = atoms
        return result
    except (TypeError, ValueError, OverflowError):
        return None


def _job_profile(job):
    r = job.get('report') or {}
    q = r.get('quality') or {}
    saved = job.get('timingProfile')
    if isinstance(saved,dict) and saved.get('pipeline'):
        return None
    fields = ('program', 'kind', 'method', 'size')
    if not isinstance(saved, dict) or not all(isinstance(saved.get(k), str) and 0 < len(saved[k]) <= 400
                                              for k in fields):
        saved = None
    else:
        saved = {k: saved[k] for k in fields}
    if q.get('mixed') or (saved and r.get('program') and r['program'] != saved['program']):
        return None
    if r.get('clipped'):
        return saved
    atoms = q.get('atoms')
    if not atoms and re.fullmatch(r'(?:[A-Z][a-z]?[1-9]\d{0,4} *)+', r.get('composition') or ''):
        atoms = sum(map(int, re.findall(r'\d+', r['composition'])))
    if type(atoms) is not int or not 0 < atoms <= 10000:
        return saved
    found = _profile(r.get('program'), q.get('optRoute') or r.get('route'), atoms, q)
    return None if saved and found and saved != found else found or saved


def _sample(job, paths, cutoff, now):
    r, t = job.get('report') or {}, job.get('timing') or {}
    if job.get('active'):
        return None, '仍在队列'
    if r.get('sourceConflict'):
        return None, '日志归属不明'
    if job.get('flag') != 'normal' or r.get('status') != 'normal':
        return None, '异常或未核实结束'
    if (t.get('invalid') or job.get('rawState') in ('X', 'B', 'S', 'U','FAILED','CANCELLED','TIMEOUT','OUT_OF_MEMORY','NODE_FAIL','PREEMPTED')
            or job.get('runCount') not in (None, 0, 1) or job.get('exitStatus') not in (None, 0)):
        return None, '重跑、暂停或退出状态异常'
    path = r.get('path')
    if ((path and paths[job['user'], path] > 1)
            or (job.get('batchLog') and path != job['batchLog'])):
        return None, '日志归属不明'
    started = _seconds(job.get('started')) or t.get('started')
    submitted = _seconds(job.get('submittedAt')) or t.get('submitted') or _seconds(job.get('queuedAt'))
    complete = job.get('rawState') in ('C', 'F') or job.get('state') == 'completed'
    wall = _wall(job.get('elapsed'))
    mtime = _seconds(r.get('mtime'))
    finished = _seconds(job.get('finishedAt')) if complete else None
    estimated = False
    if complete and wall:
        run = wall
        end = finished or (started + wall if started else mtime)
    elif finished and started:
        end, run = finished, finished-started
    elif path and mtime and started:
        # A running snapshot's walltime is a lower bound. A unique, normally
        # terminated log can supply an approximate end when PBS has expired.
        end, run, estimated = mtime, mtime-started, True
    else:
        return None, '缺少可靠开跑或结束时间'
    if (not end or run <= 0 or end > now+180 or (started and end <= started)
            or (mtime and mtime > end+180)
            or (started and mtime and mtime < started-180)
            or (t.get('departed') and end > t['departed']+180)
            or (started and abs(end-started-run) > 180)
            or (estimated and run+180 < max(wall or 0, t.get('wall', 0)))):
        return None, '时间戳或耗时冲突'
    if end < cutoff:
        return None, '超出统计时段'
    item = dict(run=run, estimated=estimated, end=end, submitted=submitted,
                known=max(end, t.get('departed') or 0, t.get('known') or 0))
    origin = submitted or _legacy_time(job.get('submitted'))
    if started and origin and started >= origin:
        item['wait'] = started-origin
        if (submitted and t.get('started') == started and not t.get('gap')
                and all(type(t[k]) is int and t[k] >= 0 for k in _WAIT if k in t)
                and sum(t.get(k, 0) for k in _WAIT) == item['wait']):
            blocked = [k for k in _WAIT[1:] if t.get(k,0) > 0]
            if blocked:
                item.update({k: t[k] for k in blocked})
            elif 'queue' in t and not t.get('delay'):
                item.update(queue=t['queue'], total=run+t['queue'])
    return item, None


def _quantile(values, fraction):
    if values:
        i = (len(values)-1)*fraction
        a, b = int(i), math.ceil(i)
        return round(values[a]+(values[b]-values[a])*(i-a), 2)


def _stats(values):
    ordered = sorted(values)
    return dict(n=len(ordered), **{'p%d'%p: _quantile(ordered, p/100) for p in (25, 50, 75, 90)})


def _errors(pairs):
    # Only jobs already known to have finished at the instant of submission
    # can inform an estimate. Parallel submissions cannot train on each other.
    ready = sorted(pairs, key=lambda x: x['known'])
    nums, index = [], 0
    for item in sorted(pairs, key=lambda x: x['submitted']):
        while index < len(ready) and ready[index]['known'] < item['submitted']:
            insort(nums, ready[index]['total'])
            index += 1
        if len(nums) >= 3:
            yield abs(item['total']-_quantile(nums, .5))


def _row(spec, samples, grouped):
    user, cores, gib = spec
    ends = [x['end'] for x in samples]
    pairs = [x for x in samples if 'total' in x]
    row = dict(user=user, cores=cores, gib=gib, n=len(samples), start=min(ends, default=None),
               end=max(ends, default=None), estimated=sum(x['estimated'] for x in samples),
               backtest=_stats(_errors(pairs) if grouped else []))
    for key in _WAIT+('wait', 'run', 'total'):
        row[key] = _stats(x[key] for x in samples if key in x)
    return row


def _compare(resource, group, rows, by_spec, now):
    if len(rows)<2:
        return '', '至少需要两个账号才能比较。'
    if resource != 'default':
        return '', '不同资源规格分开统计。切换到账号默认规格并选择同类计算后，可比较历史耗时。'
    if not group:
        return '', '当前汇总各类计算。选择同类计算后，才比较各服务器的历史耗时。'
    if any(r['total']['n'] < 5 for r in rows):
        return '', '各服务器需至少 5 条同类、无阻塞且排队与运行时间均完整的记录。'
    for spec in by_spec:
        pairs = [s for s in by_spec[spec] if 'total' in s]
        if max(x['end'] for x in pairs) < now-30*_DAY:
            return '', '部分服务器最近 30 天缺少完整样本，暂不推荐。'
        if len({datetime.fromtimestamp(x['submitted']).date() for x in pairs}) < 2:
            return '', '样本集中在同一提交日，暂不推荐。'
    if any(r['backtest']['n'] < 2 for r in rows):
        return '', '历史回测不足。并发提交的任务不能互相作为已完成样本。'
    fast, slow = sorted(rows, key=lambda x: x['total']['p50'])[:2]
    if (fast['total']['p75'] >= slow['total']['p25']
            or slow['total']['p50']-fast['total']['p50'] <= max(r['backtest']['p90'] for r in rows)):
        return '', '历史合计耗时区间重叠或差距未超过回测误差，暂不推荐。'
    return fast['user'], '同类任务的排队与运行合计中位数较短，前两名中间 50% 区间分开，差距超过回测绝对误差 P90。'


def summarize(jobs, params, now):
    days = params.get('days', '90')
    resource, chosen = params.get('resource', 'auto'), params.get('group', '')
    if days not in ('7', '30', '90') or resource not in ('auto', 'default', 'all'):
        raise ValueError('请选择有效的时间范围和资源规格。')
    cutoff = now-int(days)*_DAY
    resources={u:spec for u,spec in batch.ACCOUNT_RESOURCES.items() if batch.PROFILES.get(u,{}).get('scheduler') in ('pbs','slurm')}
    defaults = [(u, c, m) for u, (c, m) in resources.items()]
    paths = Counter((j.get('user'), p) for j in jobs
                    for p in {(j.get('report') or {}).get('path'), j.get('batchLog')} if p)
    data, excluded = [], Counter()
    for job in jobs:
        user, cores, ram = job.get('user'), job.get('cores'), job.get('requestedMemory')
        if user not in resources:
            continue
        item, reason = _sample(job, paths, cutoff, now)
        if reason:
            excluded[reason] += 1
            continue
        if type(cores) is not int or not 0 < cores <= 100000:
            excluded['缺少申请核数'] += 1
            continue
        gib = ram/1024 if type(ram) in (int, float) and 0 < ram < 2**40 else None
        data.append(((user, cores, gib), item, _job_profile(job)))
    totals = dict(all=len(data), default=sum(spec in defaults for spec, _, _ in data))
    if resource == 'auto':
        resource = 'default' if totals['default'] or not data else 'all'
    groups, by_spec = {}, defaultdict(list)
    for spec, item, profile in data:
        if resource == 'default' and spec not in defaults:
            excluded['非账号默认规格'] += 1
            continue
        key = ''
        if profile:
            key = hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()[:24]
            label = ' · '.join(profile[k] for k in ('program', 'kind', 'method', 'size'))
            groups.setdefault(key, dict(profile, id=key, label=label, n=0))['n'] += 1
        if chosen and key != chosen:
            excluded['其它计算分组' if key else '缺少可核实的计算分组'] += 1
            continue
        by_spec[spec].append(item)
    if chosen and chosen not in groups:
        raise ValueError('此筛选范围内没有该计算分组，请重新选择。')
    specs = defaults
    if resource == 'all':
        specs = []
        for u in resources:
            found = [spec for spec in by_spec if spec[0] == u]
            specs.extend(sorted(found, key=lambda s: (-len(by_spec[s]), s[1], s[2] or 0)) or [(u, None, None)])
    rows = [_row(spec, by_spec[spec], bool(chosen)) for spec in specs]
    best, reason = _compare(resource, chosen, rows, by_spec, now)
    return dict(asOf=now, days=int(days), resource=resource, totals=totals, group=chosen,
                groups=sorted(groups.values(), key=lambda g: (-g['n'], g['label'])),
                rows=rows, recommend=best, reason=reason,
                excluded=[dict(reason=k, n=n) for k, n in excluded.most_common()])


def _examples(now):
    """Isolated offline records for the comparison panel, not inserted into the ledger."""
    jobs = []
    for u, (cores, gib) in batch.ACCOUNT_RESOURCES.items():
        for i in range(12):
            delay = 60+(i%3)*30
            run = (1800 if u == next(iter(batch.ACCOUNT_RESOURCES)) else 2700) + i%4*60
            submitted = now-(13-i)*21600
            started = submitted+delay
            phase = {7: 'hold', 8: 'dependency', 9: 'other'}.get(i, 'queue')
            route = '#p b3lyp/6-31g(d) ' + ('opt' if i < 10 else 'opt=(ts,calcfc)') + ' freq'
            report = dict(status='normal', mtime=started+run, program='Gaussian', route=route,
                          composition='C6 H6', path='demo-%s-%d.log' % (u, i))
            job = dict(user=u, cores=cores, requestedMemory=gib*1024, submittedAt=submitted,
                       active=False, flag='normal', started=started, report=report,
                       state='completed', rawState='F', finishedAt=started+run,
                       timing=dict(v=1, submitted=submitted, started=started, **{phase: delay}))
            jobs.append(job)
    return jobs


def handle(services, b):
    db = services.ledger
    now = int(time.time())
    jobs = _examples(now) if db.demo else db.archive()['rows']
    return dict(summarize(jobs, b, now), demo=bool(db.demo))
