"""Read-only single-factor comparisons against a frozen energy graph."""
import math

import competition
import energy
import energy_math as em
import low_freq

_LABELS = {'base':'基准', 'cutoff':'低频阈值', 'native':'原始热化学',
           'temperature':'定 H、S 温度', 'omit':'排除一个构象', 'sp':'替换单点级别'}


def _parts(plan):
    for channel in plan['channels']:
        for step in channel['steps']:
            yield from step.get('parts', [])


def _ids(plan):
    return dict.fromkeys(m['id'] for p in _parts(plan) for m in p.get('members', []))


def _check(snapshot):
    sources, plan = snapshot.get('sources'), snapshot.get('plan')
    if not isinstance(plan, dict) or not isinstance(sources, dict):
        raise ValueError('请从能垒图冻结一份可计算的方案。')
    checked = energy._checked(sources)
    energy._workload(checked, plan)
    em._parse(checked, plan)
    if 'qh' in plan:
        low_freq._config(plan)
    return checked


def _pairs(plan, checked):
    mapping, used, levels = {}, set(), set()
    for key in _ids(plan):
        source = checked[key]
        pair = source.get('pair')
        if not pair:
            raise ValueError('基准和备选方案的每个构象都需要完整的 OPT、FREQ 和 SP 配对。')
        identity = (pair['opt']['sha256'], pair['freq']['sha256'], pair['target'])
        digests = {pair[stage]['sha256'] for stage in ('opt','freq','sp')}
        if identity in mapping or used.intersection(digests):
            raise ValueError('存在重复日志或多重匹配，请逐个核对构象和单点日志。')
        mapping[identity] = key
        used.update(digests)
        levels.add(em._level(source))
    if not mapping or len(levels) != 1 or not all(next(iter(levels))):
        raise ValueError('两份方案各自须使用一致、完整的频率和单点级别。')
    return mapping, levels.pop()


def _swap(snapshot, checked, other):
    if (other.get('format') != 'ChemQueue.energy.1' or other.get('example') is not False
            or snapshot.get('example')):
        raise ValueError('请选择实际配对日志生成的 ChemQueue 能垒方案 JSON。')
    alt = _check(other)
    left, level = _pairs(snapshot['plan'], checked)
    right, new_level = _pairs(other['plan'], alt)
    if left.keys() != right.keys():
        raise ValueError('缺少匹配单点或构象范围不同。请核对两份方案的 OPT、FREQ 摘要和角色。')
    if level == new_level:
        raise ValueError('备选方案没有改变单点级别。')
    keys = ('composition','charge','multiplicity','temperature','thermal','standard',
            'pressure','imaginary','freqOK')
    new = {}
    sp_hashes = {s['pair']['sp']['sha256'] for k,s in checked.items() if k in left.values()}
    for identity, key in left.items():
        i = right[identity]
        a, b = checked[key], alt[i]
        # Both full records were validated by energy._checked. Their seals
        # include the SP energy, so only the underlying FREQ data must agree.
        if (any(a.get(f) != b.get(f) for f in keys)
                or any(a.get('vibration',{}).get(f) != b.get('vibration',{}).get(f)
                       for f in ('sha256','linear','frequencies','missing'))
                or b['pair']['sp']['sha256'] in sp_hashes
                or any(a['pair']['freq'].get(f) != b['pair']['freq'].get(f)
                       for f in set(a['pair']['freq']) | set(b['pair']['freq']) if f != 'name')):
            raise ValueError('热校正、构象条件或单点摘要有冲突，不能只替换单点级别。')
        new[key] = other['sources'][i]
    snapshot.update(sources=new, imported=True)
    return b['method']+' / '+b['basis']


def _omit(plan, change, checked):
    index, key = change.get('part'), change.get('id')
    parts = list(_parts(plan))
    if type(index) is not int or not 0 <= index < len(parts):
        raise ValueError('请从基准选择一个多构象组分。')

    def signature(part):
        return {m['id']:m.get('deg') for m in part.get('members', [])}

    selected = signature(parts[index])
    if not isinstance(key,str) or key not in selected or len(selected) <= 1:
        raise ValueError('每个组分至少要保留一个构象。')
    for part in parts:
        if signature(part) == selected:
            part['members'] = [m for m in part['members'] if m['id'] != key]
    return '排除 '+checked[key]['name']


def _settings(plan, confirmed):
    config = (low_freq._config(plan)['competition'] if 'qh' in plan else
              dict(confirmed=False, degeneracies=[None]*len(plan['channels'])))
    if confirmed and not config['confirmed']:
        config = dict(confirmed=True, degeneracies=[v or 1 for v in config['degeneracies']])
    return config


def _change(snapshot, checked, change, cfg, b):
    plan, ti = snapshot['plan'], snapshot.get('ti', -1)
    q = plan.get('qh')
    if type(ti) is not int or not -1 <= ti < (0 if q is not None else len(plan.get('temperatures',[]))):
        raise ValueError('基准温度点已失效。')
    kind, value = change.get('kind'), change.get('value')
    if not isinstance(kind, str) or kind not in _LABELS:
        raise ValueError('请选择一个可对比条件。')
    if q is not None:
        q['competition'] = cfg
    if kind == 'cutoff':
        if ti >= 0:
            raise ValueError('定 H、S 温度估算不能叠加原温度的低频校正。')
        if q is not None and value == q.get('cutoff',100):
            raise ValueError('阈值与基准相同。')
        plan['qh'] = dict(method='Truhlar', cutoff=value, scale=(q or {}).get('scale', 1), competition=cfg)
        low_freq._config(plan)
        return f'{value} cm⁻¹'
    if kind == 'native':
        if q is None or q.get('scale',1) != 1:
            raise ValueError('仅在已开启低频校正且频率缩放为 1 时可单独关闭校正。')
        del plan['qh']
    if kind == 'temperature':
        if q is not None or not em._number(value, 1, 5000):
            raise ValueError('定 H、S 估算需关闭低频校正，并给出 1 至 5000 K 的温度。')
        if ti >= 0 and value == plan['temperatures'][ti]:
            raise ValueError('温度与基准相同。')
        plan['temperatures'], snapshot['ti'] = [value], 0
        return f'估算 {value} K'
    if kind == 'omit':
        return _omit(plan,change,checked)
    if kind == 'sp':
        return _swap(snapshot, checked, energy._object(b,'other'))
    return _LABELS[kind]


def _rows(plan, sources, result, ti, config):
    view = result if ti < 0 else result['scan'][ti]
    if 'qh' in result:
        analysis = result['qh']['competition']
    else:
        analysis = competition.analyze(sources, dict(plan, qh=dict(competition=config)), view, view,
                                       target=view['temperature'] if ti >= 0 else None)
    rows = []
    for i, channel in enumerate(view['channels']):
        steps = channel['steps']
        saddle = steps[1] if len(steps)>1 and steps[0]['kind']=='min' and steps[1]['kind']=='ts' else None
        value = saddle['forwardG'] if saddle else None
        branch = analysis['rows'][i] if analysis['rows'] else {}
        rows.append(dict(name=channel['name'], barrier=value, share=branch.get('shareAfter'),
                         delta=branch.get('deltaAfter'), deg=config['degeneracies'][i],
                         issue='' if value is not None else '请核对首步稳定态、过渡态、频率和计算条件。'))
    leader = None
    if analysis['rows']:
        best = max(r['share'] for r in rows)
        matches = [i for i,r in enumerate(rows) if math.isclose(r['share'],best,abs_tol=1e-10)]
        if len(matches)==1:
            leader = matches[0]
    return dict(rows=rows, issue=analysis['issue'], leader=leader, unit=result['unit'],
                temperature=analysis.get('temperature',view['firstTemperature']))


def handle(s, op, b):
    if op != 'sensitivityCase':
        raise ValueError('未知敏感性分析操作。')
    try:
        snapshot = energy._object(b, 'base')
        change = energy._object(b, 'change')
        checked = _check(snapshot)
        plan = snapshot['plan']
        cfg = _settings(plan, b.get('confirmed')=='1')
        label = _change(snapshot,checked,change,cfg,b)
        keys = _ids(plan)
        snapshot['sources'] = {k:snapshot['sources'][k] for k in keys}
        checked = _check(snapshot)
        result = em.evaluate(checked, plan)
        ti = snapshot.setdefault('ti',-1)
        case = _rows(plan,checked,result,ti,cfg)
        if change['kind'] == 'cutoff' and any(x.get('issue') for x in result['qh']['sources'].values()):
            raise ValueError('低频重算需要所有构象都有完整可信的频率表与热化学数据。')
        if change['kind'] != 'base' and not any(r['barrier'] is not None for r in case['rows']):
            raise ValueError('变更后没有可用的首步自由能垒，请核对数据。')
        return dict(case, snapshot=snapshot, label=label, kind=change['kind'], config=cfg)
    except (KeyError, TypeError, AttributeError, IndexError, RecursionError, OverflowError):
        raise ValueError('请核对能垒图的来源与计算条件。') from None


def comparison(b, raw, plan, result, ti):
    """Recompute this column. Accept no names, arbitrary notes or precomputed values."""
    request = energy._object(b,'comparison')
    kind = request.get('kind')
    if (b.get('metric')!='G' or set(request) != {'kind','config'} or not isinstance(kind,str)
            or kind not in _LABELS):
        raise ValueError('请重新选择要导出的对比列。')
    normalized = low_freq._config(dict(plan,qh=dict(competition=request['config'])))['competition']
    if 'qh' in result and normalized != result['qh']['config']['competition']:
        raise ValueError('首步分支假设与能垒图不符。')
    case = _rows(plan,energy._checked(raw),result,ti,normalized)
    return kind, normalized, case


def evidence(b, raw, plan, result, ti):
    kind, _, case = comparison(b,raw,plan,result,ti)
    rows = [[f'C{i:02d}',r['deg'],r['barrier'],r['delta'],r['share']] for i,r in enumerate(case['rows'],1)]
    title = '敏感性分析 · '+_LABELS[kind]+' · '+case['unit']
    table = dict(title=title,columns=['通道','路径简并度','首步 ΔG‡','相对最低 ΔΔG‡','首步分支（0–1）'],rows=rows)
    note = ('假设同一起点、首步竞争且前因子相同，分支按路径简并度乘 exp(−ΔG‡/RT) 归一化。'
            if not case['issue'] else '缺少可比数据或动力学假设未确认，不给出分支。')
    return table, note+'此包仅复核当前列。比较范围不表示统计置信区间。'

