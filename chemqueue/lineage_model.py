"""Local evidence projection for one visible reaction profile. Never part of exports."""
import hashlib
import json
import math
import re
from collections import Counter, defaultdict, deque

import energy


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _pick(data, keys):
    return {key: data[key] for key in keys if key in data}


def _source(src, correction, demo):
    pair = src.get('pair', {})
    dig = src.get('fingerprint', '')
    files = {}
    if not demo:
        if pair:
            files = {k: _pick(pair[k], ('name', 'sha256', 'method', 'basis', 'energy', 'gibbs'))
                     for k in ('opt', 'freq', 'sp')}
        elif src.get('origin') != '作业摘要' and re.fullmatch(r'[0-9a-f]{64}', dig):
            files['log'] = dict(name=src['name'], sha256=dig)
    fields = energy._MISSING | {'composition', 'program', 'energyKind', 'freqOK', 'energy', 'enthalpy', 'gibbs'}
    return dict(label=src['name'], origin=src.get('origin', ''), files=files,
                job=_pick(src.get('job', {}), ('user', 'id', 'runKey')),
                remote=_pick(pair.get('remote', {}), ('batch', 'manifest', 'workdir')),
                manual=src.get('manual', {}), fields=_pick(src, fields),
                target=pair.get('target'), correction=correction,
                evidence=pair.get('evidence') or dig)


VALUES = {'energy': 'E / Eh', 'gibbs': 'G / Eh', 'deltaE': 'ΔE', 'deltaG': 'ΔG',
          'forwardE': '正向 ΔE‡', 'forwardG': '正向 ΔG‡',
          'reverseE': '逆向 ΔE‡', 'reverseG': '逆向 ΔG‡'}
PARAMS = {'metric': '纵轴', 'unit': '图中单位', 'standard': '标准态', 'zero': '参考零点',
          'scan': '定 H、S 扫描 / K', 'method': '低频校正', 'cutoff': '截断 / cm⁻¹',
          'scale': '频率缩放', 'competition': '竞争通道确认', 'degeneracies': '通道简并度'}
FIELDS = {'temperature':'温度 / K', 'pressure':'压力 / atm', 'method':'方法', 'basis':'基组',
          'standard':'原标准态', 'solvent':'溶剂模型', 'dispersion':'色散', 'thermal':'热校正',
          'charge':'电荷', 'multiplicity':'自旋多重度', 'program':'程序', 'composition':'组成',
          'energyKind':'能量类型', 'freqOK':'频率核实', 'energy':'E / Eh', 'enthalpy':'H / Eh',
          'gibbs':'G / Eh'}


def project(body):
    idx = body.get('ti', '-1')
    metric = body.get('metric')
    if metric not in ('E', 'G') or not isinstance(idx, str) or not re.fullmatch('-1|0|[1-9][0-9]?', idx):
        raise ValueError('请核对纵轴和扫描温度。')
    result = energy.handle(None, 'energyCompute', body)
    if int(idx) >= len(result['scan']):
        raise ValueError('温度点已变化，请重开图表。')
    view = result if idx == '-1' else result['scan'][int(idx)]
    raw = energy._object(body, 'sources')
    plan = energy._object(body, 'plan')
    qh = result.get('qh', {})
    config = qh.get('config', {})
    comp = config.get('competition', {})
    params = dict(metric=metric, unit=result['unit'], standard=result['standard'],
                  scan=None if idx == '-1' else view['temperature'],
                  method=config.get('method'), cutoff=config.get('cutoff'), scale=config.get('scale'),
                  competition=comp.get('confirmed'), degeneracies=comp.get('degeneracies'))
    # Match level names in their own channel. Repeated labels receive an occurrence
    # number. File names, PBS numbers and generated UI IDs are never match keys.
    counts, levels, ids = Counter(), [], {}
    for ci, ch in enumerate(view['channels']):
        for si, step in enumerate(ch['steps']):
            name = ch['name'], step['name']
            counts[name] += 1
            key = hashlib.sha256(encode([*name, counts[name]]).encode()).hexdigest()
            if [ci, si] == list(result['reference']):
                params['zero'] = ' · '.join(name)+' #'+str(counts[name])
            levels.append(dict(key=key, channel=ch['name'], name=step['name'], kind=step['kind'],
                               pos=[ci, si], parts=step['parts'], values=_pick(step, VALUES)))
            for part in step['parts']:
                for member in part['members']:
                    ids[member['id']] = None
    demo = body.get('example') == '1' or any(raw[k].get('origin') == '教学示例' for k in ids)
    sources = {k: _source(raw[k], qh.get('sources', {}).get(k), demo) for k in ids}
    branches = [_pick(r, ('shareAfter', 'shareBefore')) for r in qh.get('competition', {}).get('rows', [])]
    if 'comparison' in body:
        import sensitivity
        _, cfg, case = sensitivity.comparison(body,raw,plan,result,int(idx))
        params.update(competition=cfg['confirmed'], degeneracies=cfg['degeneracies'])
        if not qh and not case['issue']:
            branches = [dict(shareAfter=r['share'],shareBefore=None) for r in case['rows']]
    title = plan.get('title')
    return dict(version=1, example=demo, imported=body.get('imported') == '1',
                title=title[:120] if isinstance(title, str) and energy._text(title, 120) else '反应路径',
                params=params, levels=levels, sources=sources, branches=branches)


def _display(value):
    if value is None:
        return '—'
    if isinstance(value, float):
        return f'{value:.12g}'
    if isinstance(value, bool):
        return '已确认' if value else '未确认'
    if isinstance(value, list):
        return '、'.join(map(_display, value))
    return str(value)


def _delta(label, a, b):
    return f'{label}　{_display(a)} → {_display(b)}'


def _same(a, b):
    return a == b or (type(a) in (int, float) and type(b) in (int, float)
                      and math.isclose(a, b, abs_tol=1e-11, rel_tol=0))


def _source_change(a, b):
    if a['job'] != b['job']:
        def ref(src):
            job = src['job']
            return ' / '.join(job.get(k) or '—' for k in ('user','id','runKey'))
        yield _delta('账号 / PBS / 实例', ref(a), ref(b))
    if a['origin'] != b['origin']:
        yield _delta('来源', a['origin'], b['origin'])
    for name, label in [('workdir','归档目录'),('batch','批次'),('manifest','清单 SHA-256')]:
        x, y = (s['remote'].get(name) for s in (a, b))
        if x != y:
            if name=='manifest':
                x,y = (t[:14] if t else None for t in (x,y))
            yield _delta(label,x,y)
    files_changed = False
    for stage in ('opt', 'freq', 'sp', 'log'):
        x, y = (src['files'].get(stage, {}).get('sha256', '') for src in (a, b))
        if x != y:
            files_changed = True
            yield _delta(stage.upper()+' SHA-256', x[:14] or None, y[:14] or None)
    if not files_changed and (a['evidence'] != b['evidence'] or a['target'] != b['target']):
        yield '来源摘要或配对目标已变'
    for group, label in (('manual', '人工补全'), ('fields', '原始值')):
        for key in sorted(set(a[group]) | set(b[group])):
            x, y = a[group].get(key), b[group].get(key)
            if x != y:
                yield _delta(f'{label} {FIELDS.get(key,key)}', x, y)
    for field, label in (('delta','低频校正量 / Eh'), ('issue','低频校正状态')):
        x, y = ((src['correction'] or {}).get(field) for src in (a,b))
        if not _same(x,y):
            yield _delta(label,x,y)


def _members(old, new, before, after):
    """Ignore order and volatile IDs, reserving all unchanged members first."""
    def key(item, doc):
        src = doc['sources'][item['id']]
        return encode([src['job'], src['evidence'], src['manual'], item['deg']])
    groups = defaultdict(deque)
    for member in old:
        groups[key(member, before)].append(member)
    matched = []
    for member in new:
        group = groups.get(key(member, after))
        prior = group.popleft() if group else None
        matched.append([prior, member])
    remaining = [m for group in groups.values() for m in group]
    for pair in matched:
        if pair[0] is None and remaining:
            now = after['sources'][pair[1]['id']]
            # Prefer the same OPT/FREQ pair or full run identity for an SP substitution.
            def related(m):
                prev = before['sources'][m['id']]
                if now['job'].get('runKey') and prev['job'] == now['job']:
                    return True
                return all(k in now['files'] and now['files'][k]['sha256'] ==
                           prev['files'].get(k, {}).get('sha256') for k in ('opt','freq'))
            pair[0] = next((p for p in remaining if related(p)), remaining[0])
            remaining.remove(pair[0])
    return matched


def _compare_level(a, b, before, after, cache):
    if a['kind'] != b['kind']:
        yield '状态类型已变'
    if len(a['parts']) != len(b['parts']):
        yield _delta('组分数', len(a['parts']), len(b['parts']))
    for n, (left, right) in enumerate(zip(a['parts'], b['parts']), 1):
        if left['count'] != right['count']:
            yield _delta(f'组分 {n} 计量系数', left['count'], right['count'])
        if len(left['members']) != len(right['members']):
            yield _delta(f'组分 {n} 构象数',len(left['members']),len(right['members']))
        for j, (x,y) in enumerate(_members(left['members'],right['members'],before,after), 1):
            if x is None:
                continue
            key = x['id'], y['id']
            if key not in cache:
                cache[key] = list(_source_change(before['sources'][key[0]], after['sources'][key[1]]))
            for msg in cache[key]:
                yield f'组分 {n} · 构象 {j}　{msg}'
            if x['deg'] != y['deg']:
                yield _delta(f'组分 {n} · 构象 {j} 简并度',x['deg'],y['deg'])
    # Reference or neighbour changes can affect plotted values independently
    # of the evidence at this particular level.
    for key, label in VALUES.items():
        x, y = a['values'][key], b['values'][key]
        if not _same(x, y):
            yield _delta(label, x, y)


def _align_channels(before, after):
    """Read the old per-channel vectors in the order of the current graph."""
    old, new = ([s['channel'] for s in doc['levels'] if s['pos'][1] == 0]
                for doc in (before, after))
    degrees, branches = before['params']['degeneracies'], before['branches']
    # The snapshot has no stable path ID. Never collapse duplicate labels or
    # silently discard an added/removed channel by taking a set intersection.
    if (old != new and len(old) == len(new) == len(set(old)) and set(old) == set(new)):
        order = [old.index(name) for name in new]
        if degrees:
            degrees = [degrees[i] for i in order]
        if branches:
            branches = [branches[i] for i in order]
    return dict(before['params'], degeneracies=degrees), branches


def compare(before, after):
    if before['example'] != after['example']:
        raise ValueError('教学数据与实测数据须分开对照。')
    old_params, old_branches = _align_channels(before, after)
    changes = [_delta(v, old_params[k], after['params'][k]) for k,v in PARAMS.items()
               if old_params[k] != after['params'][k]]
    for field, label in (('shareBefore','校正前通道占比'), ('shareAfter','首步通道占比')):
        old, new = ([r.get(field) for r in rows] for rows in (old_branches, after['branches']))
        if old != new and any(x is not None for x in old + new):
            changes.append(_delta(label, *[[f'{x:.6%}' if x is not None else None for x in values]
                                           or None for values in (old, new)]))
    prev = {s['key']: s for s in before['levels']}
    affected, cache = {}, {}
    for row in after['levels']:
        key = row['key']
        old = prev.pop(key, None)
        if old is None:
            affected[key] = ['新增能级']
        else:
            messages = []
            for message in _compare_level(old, row, before, after, cache):
                if len(messages) >= 32:
                    messages.append('其余变化请对照两侧原始记录。')
                    break
                messages.append(message)
            if messages:
                affected[key] = messages
    return dict(params=changes, affected=affected,
                removed=[s['channel']+' · '+s['name'] for s in prev.values()])

