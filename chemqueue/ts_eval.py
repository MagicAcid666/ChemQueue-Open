"""Local geometric screening of TS and IRC correspondence in angstrom."""
from collections import Counter
import math

import chem
from quality import _RADII


_NAMES = dict(reactant='反应物', guess='TS 初猜', ts='过渡态', product='产物',
              forward='正向 IRC', reverse='反向 IRC', optForward='正向优化', optReverse='反向优化')
_OPT = dict(forward='optForward', reverse='optReverse')
_TARGETS = ('reactant', 'product')
_MAX_ATOMS = 512


def example():
    """F–H–Cl teaching sketch. Deliberately synthetic, no calculated energies."""
    def atoms(left, right):
        return [['F', -left, 0., 0.], ['H', 0., 0., 0.], ['Cl', right, 0., 0.]]

    def structure(left, right, **fields):
        data = dict(atoms=atoms(left, right), charge=-1, multiplicity=1, normal=True, complete=True,
                    imaginary=[], modes=[], optimized=False, freqOK=False)
        data.update(fields)
        return data

    roles = dict(
        reactant=structure(.94, 2.68), guess=structure(1.18, 1.62),
        ts=structure(1.28, 1.57, optimized=True, freqOK=True, imaginary=[-782.0],
                     modes=[dict(frequency=-782.0, vectors=[[-.03, 0, 0], [1., 0, 0], [-.01, 0, 0]])]),
        product=structure(2.46, 1.29),
        forward=structure(2.31, 1.32, startAtoms=atoms(1.28, 1.57)),
        reverse=structure(.98, 2.53, startAtoms=atoms(1.28, 1.57)),
        optForward=structure(2.46, 1.29, optimized=True, freqOK=True, startAtoms=atoms(2.31, 1.32)),
        optReverse=structure(.94, 2.68, optimized=True, freqOK=True, startAtoms=atoms(.98, 2.53)))
    return dict(roles=roles, bonds=[dict(a=1, b=2, kind='break'), dict(a=2, b=3, kind='form')])


def _finite(v):
    return type(v) in (int, float) and -1e6 <= v <= 1e6 and math.isfinite(v)


def _read_atoms(atoms, label):
    if not isinstance(atoms, list) or not 1 <= len(atoms) <= _MAX_ATOMS:
        raise ValueError('%s需 1–%d 个原子的完整坐标。' % (label, _MAX_ATOMS))
    elements, positions = [], []
    for row in atoms:
        if (not isinstance(row, (list, tuple)) or len(row) != 4 or not isinstance(row[0], str)
                or row[0].capitalize() not in chem._ELEMENTS[1:] or not all(_finite(x) for x in row[1:])):
            raise ValueError(label + '存在无法识别的元素或坐标。')
        elements.append(row[0].capitalize())
        positions.append(row[1:])
    return elements, np.asarray(positions, dtype=float)


def _geometry(xyz):
    return np.linalg.norm(xyz[:, None, :] - xyz[None, :, :], axis=2)


def _fit(ref, xyz):
    # Least squares superposition, allowing translation and proper rotations only.
    a = ref - ref.mean(axis=0)
    b = xyz - xyz.mean(axis=0)
    u, _, vt = np.linalg.svd(b.T @ a)
    if np.linalg.det(u @ vt) < 0:
        u[:, -1] *= -1
    delta = np.linalg.norm(b @ u @ vt - a, axis=1)
    return float(np.sqrt(np.mean(delta**2))), float(delta.max())


def _assign(ref, xyz, elements, target, selected):
    """Build candidate correspondences without optimizing the requested reaction."""
    same = elements == target
    if len(set(elements)) == len(elements):
        return [target.index(e) for e in elements], False
    try:
        import sys
        if sys.platform == 'darwin' and sys.flags.isolated and sys.flags.no_site:
            # Portable macOS ships only these two unmodified SciPy extensions.
            from _cq_scipy._lsap import linear_sum_assignment
            from _cq_scipy._distance_pybind import cdist_euclidean as cdist
        else:
            from scipy.optimize import linear_sum_assignment
            from scipy.spatial.distance import cdist
    except (ImportError, OSError):
        # Keep the editor available when only NumPy is installed. Element
        # occurrence order is a draft for the user, never a positive verdict.
        lists = {e: iter([i for i, symbol in enumerate(target) if symbol == e]) for e in set(target)}
        return [next(lists[e]) for e in elements], True
    kinds = sorted(set(elements))

    def features(points, symbols):
        # Element-resolved local distances survive translations and rotations.
        d = np.minimum(5., _geometry(points))
        return np.concatenate([np.sort(d[:, np.array(symbols) == el], axis=1) for el in kinds], axis=1)

    f1, f2 = features(ref, elements), features(xyz, target)
    order, uncertain = [None] * len(elements), False
    for e in kinds:
        ids = np.where(np.asarray(elements) == e)[0]
        candidates = np.where(np.asarray(target) == e)[0]
        costs = cdist(f1[ids], f2[candidates])
        rows, columns = linear_sum_assignment(costs)
        for i, j in zip(rows, columns):
            pos = int(ids[i])
            order[pos] = int(candidates[j])
            if len(ids) > 1 and pos in selected:
                if (np.partition(costs[i], 1)[1] < costs[i, j]+.075 or
                        np.partition(costs[:, j], 1)[1] < costs[i, j]+.075):
                    uncertain = True
    if same:
        # A geometrically preferred exchange may be a real rearrangement.
        if any(order[i] != i for i in selected):
            uncertain = True
        if not uncertain and order!=list(range(len(elements))):
            before=_fit(ref,xyz)[0]
            after=_fit(ref,xyz[order])[0]
            if after < .7*before and (before-after)*math.sqrt(len(elements)) > .35:
                uncertain=True
        if not uncertain:
            # Even symmetric neighbourhoods can conceal switched indices.
            # Compare in the proper rotation frame, never relabel silently.
            import pathmap,transition
            a=[[e,*p] for e,p in zip(elements,ref)]
            rot,_=transition._rotation([[e,*p] for e,p in zip(elements,xyz)],a)
            fitted=(xyz-xyz.mean(axis=0))@rot+ref.mean(axis=0)
            uncertain=pathmap._suspect_swap(a,[[e,*p] for e,p in zip(elements,fitted)])
        order = list(range(len(elements)))
    return order, uncertain


def _mapping(label, ref, xyz, elements, target, manual, selected):
    n = len(elements)
    if manual is not None:
        if (not isinstance(manual, list) or len(manual) != n or
                any(type(x) is not int or not 1 <= x <= n for x in manual) or len(set(manual)) != n):
            raise ValueError('%s的映射应为 1 至 %d 各出现一次的完整序列。' % (label, n))
        order = [x-1 for x in manual]
        if len(target) != n or [target[i] for i in order] != elements:
            raise ValueError(label + '的映射与 TS 的元素或原子数不一致。')
        method, detail = 'manual', '按指定序号对齐，请确认同元素原子的对应关系。'
    else:
        if Counter(elements) != Counter(target):
            return dict(method='unavailable', order=[], rmsd=None, detail='元素组成或原子数与 TS 不同。'), None
        order, uncertain = _assign(ref, xyz, elements, target, selected)
        if uncertain:
            method, detail = 'ambiguous', '同元素原子的对应关系不明确，请核对并手动指定编号。'
        elif elements == target:
            method, detail = 'identity', '沿用文件中的原子顺序。'
        else:
            method, detail = 'auto', '按元素与局部原子间距推测，建议复核。'
    aligned = xyz[order]
    rmsd = _fit(ref, aligned)[0]
    return dict(method=method, order=[i+1 for i in order], rmsd=rmsd, detail=detail), aligned


def _pairs(data, n):
    if not isinstance(data, list) or len(data) > 64:
        raise ValueError('请提供不超过 64 对预期成键或断键。')
    result, seen = [], set()
    for row in data:
        if not isinstance(row, dict) or row.get('kind') not in ('form', 'break'):
            raise ValueError('请指定成键或断键。')
        a, b = row.get('a'), row.get('b')
        if type(a) is not int or type(b) is not int or a == b or not (1 <= a <= n and 1 <= b <= n):
            raise ValueError('键对必须是 TS 中两个不同的原子编号，编号从 1 起算。')
        key = tuple(sorted((a, b)))
        if key in seen:
            raise ValueError('同一对原子只能指定一次。')
        seen.add(key)
        result.append((a-1, b-1, row['kind']))
    return result


def _mode(ts, n):
    """Match the negative mode by frequency, not by its list position."""
    imag, modes = ts.get('reportedImaginary',ts.get('imaginary')), ts.get('modes')
    if (not isinstance(imag, list) or len(imag) != 1 or not _finite(imag[0]) or imag[0] >= 0
            or not isinstance(modes, list)):
        return None, None
    indices = [i for i, m in enumerate(modes) if isinstance(m, dict) and _finite(m.get('frequency'))
               and m['frequency'] < 0 and abs(m['frequency']-imag[0]) < .01]
    if len(indices) != 1:
        return None, None
    vectors = modes[indices[0]].get('vectors')
    if (not isinstance(vectors, list) or len(vectors) != n or
            any(not isinstance(v, (tuple, list)) or len(v) != 3 or not all(map(_finite, v)) for v in vectors)):
        return None, None
    motion = np.asarray(vectors, dtype=float)
    norm = np.linalg.norm(motion, axis=1).max()
    if norm < 1e-10:
        return None, None
    return indices[0], motion/norm


def _stationary(data, saddle=False):
    if not data:
        return 'warn', '尚未提供优化与频率结果。'
    if (data.get('normal') is not True or data.get('complete') is not True
            or data.get('mixed') or data.get('clipped')):
        return 'warn', '计算未正常结束、记录不完整或计算段不一致。'
    if data.get('optimized') is not True:
        return 'warn', '没有可靠的优化收敛记录。'
    imag = data.get('imaginary')
    if (data.get('freqOK') is not True or not isinstance(imag, list)
            or any(not _finite(v) or v >= 0 for v in imag)):
        return 'warn', '优化已收敛，仍缺少可核对的完整频率。'
    if 'frequencies' in data:
        full = data['frequencies']
        if (not isinstance(full, list) or not full or not all(map(_finite, full))
                or [v for v in full if v < 0] != imag):
            return 'warn', '频率表与虚频摘要不一致。'
    if data.get('mergeUnverified'):
        return 'warn', '独立频率与优化的计算条件未能全部核实。'
    reported=data.get('reportedImaginary')
    if isinstance(reported,list) and len(reported)==int(saddle) and len(imag)>len(reported):
        return 'warn', 'TSFlow 报告 %d 个虚频，完整频率表另有 %d 个负频，请复核阈值和振动方向。'%(len(reported),len(imag)-len(reported))
    if len(imag) != int(saddle):
        return 'bad', '读到 %d 个虚频，预期 %d 个。' % (len(imag), int(saddle))
    if saddle:
        if abs(imag[0]) < 50:
            return 'warn', '单个弱虚频 %.1f cm⁻¹，请复核收敛精度和振动方向。' % imag[0]
        return 'ok', '已收敛，完整频率中有一个虚频 %.1f cm⁻¹。' % imag[0]
    return 'ok', '已收敛且完整频率中未见虚频。'


def _connections(a, b, elements):
    """Flag definite length-based changes and potential stereo reversals."""
    d1, d2 = _geometry(a), _geometry(b)
    radii = np.array([_RADII.get(e, 0.) for e in elements])
    known = np.minimum.outer(radii, radii) > 0
    joined = np.add.outer(radii, radii)
    changed = (known & (np.minimum(d1, d2) <= 1.18*joined) &
               (np.maximum(d1, d2) >= 1.38*joined) & (np.abs(d1-d2) >= .30))
    # Pair distances alone cannot distinguish reflected configurations.
    neighbors = known & (np.maximum(d1, d2) <= 1.18*joined)
    np.fill_diagonal(neighbors, False)
    for center in np.where(neighbors.sum(axis=1) >= 3)[0]:
        ids = np.flatnonzero(neighbors[center])[:3]
        v1 = np.linalg.det(a[ids]-a[center])/np.prod(d1[center, ids])
        v2 = np.linalg.det(b[ids]-b[center])/np.prod(d2[center, ids])
        if v1*v2 < 0 and min(abs(v1), abs(v2)) > .15:
            return int(changed.sum()//2), True
    return int(changed.sum()//2), False


def _comparison(role, target, xyz, elements, pairs, ambiguous):
    result = dict(role=role, target=target, rmsd=None, status='warn', detail='缺少可对应的完整结构。')
    a, b = xyz.get(role), xyz.get(target)
    if a is None or b is None:
        return result, None
    rmsd, maxdev = _fit(a, b)
    result['rmsd'] = rmsd
    if role in ambiguous or target in ambiguous:
        result['detail'] = '原子映射待复核，偏差仅供参考。'
        return result, None
    changes, reflected = _connections(a, b, elements)
    delta = max((abs(float(np.linalg.norm(a[i]-a[j])-np.linalg.norm(b[i]-b[j])))
                 for i, j, _ in pairs), default=0.)
    # The score only ranks the two directions. It cannot yield a pass by itself.
    score = rmsd + delta + min(changes, 3)*.25
    if changes:
        result.update(status='bad', detail='按共价半径筛查，%d 对原子的连接可能不同。' % changes)
    elif reflected:
        result['detail'] = '存在局部立体取向翻转，请核对立体化学。'
    elif delta > .3:
        result['detail'] = '指定原子对的最大距离差为 %.2f Å。' % delta
    elif rmsd > .35 or maxdev > .80:
        result['detail'] = '对齐后最大原子偏差 %.2f Å，请核对构象和片段相对位置。' % maxdev
    elif not all(e in _RADII for e in elements):
        result['detail'] = '部分元素缺少共价半径，请人工核对连接。'
    else:
        result.update(status='ok', detail='叠合偏差较小，未发现明显连接差异。')
    return result, score


def _direction(scores, ends):
    """Require opposite preferences. Do not force a best of two poor fits."""
    a, b = ends
    if any(scores.get((x, t)) is None for x in (a, b) for t in _TARGETS):
        return 'unknown'
    preferences = [scores[k, 'reactant']-scores[k, 'product'] for k in (a, b)]
    if min(abs(v) for v in preferences) < .10:
        return 'unknown'
    if preferences[0]*preferences[1] > 0:
        return 'same'
    return 'forward' if preferences[0] > 0 else 'reverse'


def _endpoints(result, roles, xyz, elements, pairs, ambiguous, check):
    scores, evidence = {}, {}
    for end in (*_OPT, *_OPT.values()):
        if end not in roles:
            continue
        for target in _TARGETS:
            comp, scores[end, target] = _comparison(end, target, xyz, elements, pairs, ambiguous)
            result['comparisons'].append(comp)
            evidence[end, target] = comp
    raw = _direction(scores, tuple(_OPT))
    opt = _direction(scores, tuple(_OPT.values()))
    complete = all(k in roles and roles[k].get('complete') is True and
                   roles[k].get('normal') is True for k in _OPT)
    ready = all(roles.get(k, {}).get('optimized') is True and
                roles.get(k, {}).get('normal') is True for k in _OPT.values())
    if not all(k in xyz for k in _TARGETS):
        check('端点对应', 'warn', '需要反应物及产物的完整结构，且元素组成与 TS 一致。')
        return
    if not all(k in xyz for k in _OPT):
        check('端点对应', 'warn', '需要正反两个方向的 IRC 末点。')
        return
    if not ambiguous.intersection(_OPT) and _fit(xyz['forward'], xyz['reverse'])[0] < .025:
        check('端点对应', 'bad' if complete else 'warn', '正反 IRC 末点几乎重合，请排查重复文件或同侧下坡。')
        return
    if opt == 'same' or raw == 'same':
        check('端点对应', 'bad' if complete and ready and opt == 'same' else 'warn',
              '两侧更接近同一目标，请检查重复端点或方向。')
        return
    directions = {'forward', 'reverse'}
    if raw in directions and opt in directions and raw != opt:
        check('端点对应', 'bad' if complete and ready else 'warn', '独立优化与原始 IRC 的端点指向相反，请检查文件配对。')
        return
    chosen = opt if ready else raw
    if chosen not in directions:
        check('端点对应', 'warn', '两种对应关系无法可靠区分，请核对原子映射与目标结构。')
        return
    result['orientation'] = chosen
    description = ('正向偏向产物，反向偏向反应物。' if chosen == 'forward' else
                   '反向偏向产物，正向偏向反应物。')
    if not ready or not complete:
        check('端点对应', 'warn', description + '仍需完整路径和两侧独立优化。')
        return
    matches = [evidence[_OPT[k], 'product' if k == chosen else 'reactant'] for k in _OPT]
    problems = [row for row in matches if row['status'] != 'ok']
    if problems:
        fail = next((x for x in problems if x['status'] == 'bad'), problems[0])
        check('端点对应', fail['status'], _NAMES[fail['role']] + '与' + _NAMES[fail['target']] + '差异较大。' + fail['detail'])
    elif raw == 'unknown':
        check('端点对应', 'warn', description + '原始 IRC 末点对应仍不明确。')
    else:
        check('端点对应', 'ok', description + '两侧独立优化结构均与对应目标相符。')


def _link(role, parent, roles, xyz, maps, elements, ambiguous, check):
    name = _NAMES[role] + (' ' if role in _OPT else '')
    if role not in roles or role not in xyz or parent not in xyz:
        return
    if role in ambiguous or parent in ambiguous:
        check(name+'起点', 'warn', '请先确认原子对应。')
        return
    source = roles[role].get('startAtoms')
    if not source:
        check(name+'起点', 'warn', '缺少可核对的首帧，无法确认与%s相连。' % _NAMES[parent])
        return
    symbols, coords = _read_atoms(source, name+'首帧')
    if len(symbols) != len(elements) or [symbols[i-1] for i in maps[role]['order']] != elements:
        check(name+'起点', 'warn', '首末原子数或顺序不同。')
        return
    first = coords[np.array(maps[role]['order'])-1]
    rmsd, maxdev = _fit(xyz[parent], first)
    reference = _NAMES[parent] + (' ' if parent in _OPT else '')
    detail = '叠合%s后 RMSD %.3f Å，最大偏差 %.3f Å。' % (reference, rmsd, maxdev)
    if rmsd > .05 or maxdev > .12:
        check(name+'起点', 'warn', detail+'请确认结构来源。')
    else:
        check(name+'起点', 'ok', detail)


def _bond_data(result, pairs, elements, xyz, motion, ambiguous, check):
    if not pairs:
        check('振动方向', 'warn', '请选择预期成键或断键的原子对。')
        return
    directions = set()
    for i, j, kind in pairs:
        values = {k: (float(np.linalg.norm(xyz[k][i]-xyz[k][j])) if k in xyz else None) for k in _NAMES}
        slope = None
        if motion is not None:
            axis = (xyz['ts'][i]-xyz['ts'][j])/values['ts']
            slope = float(np.dot(axis, motion[i]-motion[j]))
            if abs(slope) >= .025:
                directions.add(1 if (slope < 0) == (kind == 'form') else -1)
        result['bonds'].append(dict(a=i+1, b=j+1, kind=kind, slope=slope, distances=values))
    if len(directions) == 1:
        result['modeSign'] = next(iter(directions))
    for row in result['bonds']:
        values, slope = row['distances'], row['slope']
        i, j = row['a']-1, row['b']-1
        form = row['kind'] == 'form'
        want = -1 if form else 1
        left, right = (values[t] for t in _TARGETS)
        checks = []
        if slope is None:
            checks.append(('warn', '没有可对应到 TS 的完整虚频位移。'))
        elif abs(slope) < .025:
            checks.append(('warn', '虚频在该原子对上的伸缩投影很弱。'))
        elif len(directions) > 1:
            checks.append(('bad', '各键的变化无法由同一振动方向解释。'))
        if left is None or right is None or ambiguous.intersection(_TARGETS):
            checks.append(('warn', '两侧目标结构或原子对应不完整。'))
        else:
            extent = want*(right-left)
            if extent < -.15:
                checks.append(('bad', '目标结构间的键长变化与预期相反。'))
            elif extent < .15:
                checks.append(('warn', '两侧目标键长差不足 0.15 Å。'))
            else:
                near, far = sorted((left, right))
                if not near-.05 <= values['ts'] <= far+.05:
                    checks.append(('warn', 'TS 键长偏离两端范围。'))
                radius = _RADII.get(elements[i], 0) + _RADII.get(elements[j], 0)
                if (elements[i] not in _RADII or elements[j] not in _RADII
                        or near > 1.22*radius or far < 1.35*radius):
                    checks.append(('warn', '按共价半径无法明确区分成键与断键。'))
        if result['orientation'] != 'unknown' and not ambiguous.intersection((*_OPT, *_OPT.values())):
            product = result['orientation']
            reactant = 'reverse' if product == 'forward' else 'forward'
            for a, b in ((product, reactant), (_OPT[product], _OPT[reactant])):
                if values[a] is not None and values[b] is not None:
                    delta = want*(values[a]-values[b])
                    if delta < -.10:
                        checks.append(('bad', '两侧端点的键长变化与预期相反。'))
                    elif delta < .10:
                        checks.append(('warn', '两侧端点的键长变化不明显。'))
                    elif min(want*(values[a]-values['ts']), want*(values['ts']-values[b])) < -.05:
                        checks.append(('warn', '两端键长未分处 TS 的两侧，请核对路径。'))
        if checks:
            status, detail = next((pair for pair in checks if pair[0]=='bad'), checks[0])
        else:
            status, detail = 'ok', '与预期%s方向相符。' % ('成键' if form else '断键')
        row.update(status=status, detail=detail)
    problems = [r for r in result['bonds'] if r['status'] != 'ok']
    if problems:
        row = next((x for x in problems if x['status'] == 'bad'), problems[0])
        check('振动方向', row['status'], '%d–%d　%s' % (row['a'], row['b'], row['detail']))
    else:
        check('振动方向', 'ok', '选定位移%s侧时，各指定键均按预期变化。' %
              ('正' if result['modeSign'] > 0 else '负'))


def _initial_motion(result, roles, elements, ambiguous, check):
    """Check the first recorded change on each leg in the chosen internal coordinates."""
    toward = result['orientation']
    if toward == 'unknown' or not result['modeSign'] or ambiguous.intersection(_OPT):
        return
    observed = 0
    for key in _OPT:
        frames = roles[key].get('frames')
        if not frames or len(frames) < 2 or frames[0].get('point') != 0:
            continue
        order = np.array(result['mappings'][key]['order'])-1
        points = []
        for f in frames[:2]:
            symbols, coords = _read_atoms(f.get('atoms'), _NAMES[key]+' 路径点')
            if len(symbols) != len(order) or [symbols[i] for i in order] != elements:
                check('IRC 初段', 'warn', '路径前两帧的元素顺序无法对应。')
                return
            points.append(coords[order])
        for row in result['bonds']:
            if row['status'] != 'ok':
                continue
            i, j = row['a']-1, row['b']-1
            begin, after = [np.linalg.norm(a[i]-a[j]) for a in points]
            if abs(after-begin) < .003:
                continue
            observed += 1
            expected = row['slope']*result['modeSign']*(1 if key == toward else -1)
            if expected*(after-begin) < 0:
                check('IRC 初段', 'warn', '%s 的 %d–%d 初段变化与虚频投影相反，请复核路径和振动方向。'
                      % (_NAMES[key], i+1, j+1))
                return
    if observed:
        check('IRC 初段', 'ok', '已记录的初段有 %d 处明显键长变化，与投影方向一致。' % observed)


def _verify_fields(roles, check):
    # User-supplied reactant and product references may be pure coordinates.
    # Only compare explicit method labels of the saddle and path calculations.
    methods = {''.join(r['method'].upper().split()) for k, r in roles.items()
               if k not in ('guess', *_TARGETS) and isinstance(r.get('method'), str) and r['method'].strip()}
    if len(methods) > 1:
        check('计算方法', 'warn', '计算方法或基组的记录不同，请核对是否位于同一势能面。')
    calculations=[r for k,r in roles.items() if k not in ('guess',*_TARGETS)]
    for field,label in (('program','计算程序'),('basis','基组'),('solvent','溶剂模型'),('dispersion','色散修正')):
        values={''.join(r[field].upper().split()) for r in calculations if r.get(field)}
        if len(values)>1:
            check(label,'warn',label+'的记录不同，请核对是否位于同一势能面。')
    if any(r.get('levelKnown') is False for r in calculations):
        check('计算条件','warn','部分日志的计算条件不完整，请手动核对计算级别、溶剂模型和色散修正。')
    for key, label in (('charge', '电荷'), ('multiplicity', '自旋多重度')):
        seen = {}
        missing = []
        for k, role in roles.items():
            if k == 'guess':
                continue
            value = role.get(key)
            if value is None:
                # XYZ references lack charge/spin; use them only for geometry.
                if k not in _TARGETS:
                    missing.append(_NAMES[k])
                continue
            if not _finite(value) or not float(value).is_integer() or (key=='multiplicity' and value <= 0):
                raise ValueError(_NAMES[k]+'的'+label+'无效。')
            seen[k] = int(value)
        if len(set(seen.values())) > 1:
            check(label, 'bad', '各结构的%s不一致，请核对电子态。' % label)
        elif missing:
            check(label, 'warn', '、'.join(missing)+'未提供'+label+'。')


def evaluate(roles, bonds, maps):
    """Compare TS-indexed pairs across roles. The caller supplies no files or paths."""
    if not isinstance(roles, dict) or not isinstance(maps, dict):
        raise ValueError('请核对输入结构和原子映射。')
    if set(roles)-set(_NAMES):
        raise ValueError('无法识别该结构的用途。')
    roles = {k: v for k, v in roles.items() if v is not None}
    if any(not isinstance(v, dict) for v in roles.values()) or set(maps)-set(roles):
        raise ValueError('结构或原子映射缺少对应的数据。')
    out = dict(status='review', title='待复核', summary='', warnings=[], checks=[], mappings={},
               bonds=[], orientation='unknown', modeSign=0, modeIndex=None, comparisons=[])

    def check(label, status, detail):
        out['checks'].append(dict(label=label, status=status, detail=detail))

    if 'ts' not in roles:
        out['summary'] = '请先导入过渡态结果，以 TS 原子编号为基准核对其他结构。'
        check('过渡态', 'warn', out['summary'])
        return out
    global np
    try:
        import numpy as np
    except (ImportError, OSError):
        raise ValueError('几何叠合需要 NumPy，请检查 ChemQueue 的 Python 环境。') from None
    ts = roles['ts']
    elements, ref = _read_atoms(ts.get('atoms'), _NAMES['ts'])
    n = len(elements)
    pairs = _pairs(bonds, n)
    selected = {x for pair in pairs for x in pair[:2]}
    mapping, xyz, ambiguous = out['mappings'], {}, set()
    for key, label in _NAMES.items():
        data = roles.get(key)
        if data is None:
            continue
        symbols, points = _read_atoms(data.get('atoms'), label)
        if np.any(np.triu(_geometry(points) < .25, 1)):
            raise ValueError(label+'有原子相距不足 0.25 Å，请核对坐标与单位。')
        if key == 'ts':
            identity = list(range(1, n+1))
            if key in maps and maps[key] != identity:
                raise ValueError('TS 是编号基准，请保持原始顺序。')
            mapping[key] = dict(order=identity, method='identity', rmsd=0., detail='原子编号基准。')
            xyz[key] = ref
            continue
        # An IRC keeps its atom indices throughout the path. Infer the pairing
        # at the common saddle, before an exchanging atom changes neighbours.
        basis = points
        if key in _OPT and data.get('startAtoms') and not maps.get(key):
            syms, initial = _read_atoms(data['startAtoms'], label+'首帧')
            if syms == symbols:
                basis = initial
        info, aligned = _mapping(label, ref, basis, elements, symbols, maps.get(key), selected)
        if basis is not points and aligned is not None:
            aligned = points[np.asarray(info['order'])-1]
            info['rmsd'] = _fit(ref,aligned)[0]
            info['detail'] = '按路径首帧对应。'+info['detail']
        mapping[key] = info
        if aligned is not None:
            xyz[key] = aligned
        if info['method'] in ('ambiguous', 'unavailable'):
            ambiguous.add(key)
            if key == 'guess':
                out['warnings'].append('初猜仅供参考。'+info['detail'])
            else:
                check(label+'映射', 'warn', info['detail'])
    if any(info['method'] == 'auto' for info in mapping.values()):
        out['warnings'].append('自动映射基于元素与邻域距离，请核对交换原子和对称等价位点。')
    check('TS 优化与频率', *_stationary(ts, True))
    _verify_fields(roles, check)
    out['modeIndex'], motion = _mode(ts, n)
    for branch, opt in _OPT.items():
        data = roles.get(branch)
        if not data:
            check(_NAMES[branch], 'warn', '缺少该方向的 IRC 路径。')
        elif data.get('complete') is not True or data.get('normal') is not True or data.get('clipped'):
            check(_NAMES[branch], 'warn', '轨迹未确认完整，请核对路径方向、终止原因与最后一点。')
        else:
            check(_NAMES[branch], 'ok', '已读取完整路径，末点需另行优化。')
        _link(branch, 'ts', roles, xyz, mapping, elements, ambiguous, check)
        check(_NAMES[opt], *_stationary(roles.get(opt)))
        _link(opt, branch, roles, xyz, mapping, elements, ambiguous, check)
    _endpoints(out, roles, xyz, elements, pairs, ambiguous, check)
    _bond_data(out, pairs, elements, xyz, motion, ambiguous, check)
    _initial_motion(out, roles, elements, ambiguous, check)
    bad = [c for c in out['checks'] if c['status'] == 'bad']
    review = [c for c in out['checks'] if c['status'] == 'warn']
    if bad:
        out.update(status='mismatch', title='发现不一致', summary=bad[0]['label']+'　'+bad[0]['detail'])
    elif review:
        out['summary'] = review[0]['label']+'　'+review[0]['detail']
    else:
        out.update(status='match', title='与预期通道相符',
                   summary='单虚频位移、双向 IRC 与两端优化频率相互支持，请结合原始计算条件和立体化学复核。')
    return out

