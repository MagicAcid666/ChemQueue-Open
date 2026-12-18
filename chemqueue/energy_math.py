"""Conservative reaction profiles. Input and absolute energies are in Hartree."""
import math
import re
from collections import Counter

from chem import _ELEMENTS


# CODATA 2022, Eh in J multiplied by the Avogadro constant.
_J_PER_MOL = 4.359744722206e-18 * 6.02214076e23
_UNITS = {'kcal/mol': _J_PER_MOL / 4184, 'kJ/mol': _J_PER_MOL / 1000, 'Eh': 1.0}
_R = 8.31446261815324  # J mol^-1 K^-1
_LEVEL = dict(program='程序', energyKind='能量类型', method='方法',
              basis='基组', solvent='溶剂模型', dispersion='色散修正')
_PAIR_FIELDS = tuple(k for k in _LEVEL if k != 'program')
_PAIR_LABELS = ('程序',) + tuple(stage + _LEVEL[k] for stage in ('单点', '频率') for k in _PAIR_FIELDS)
_THERMAL_LABELS = ('原始温度', '标准态', '热化学校正')
_ELEMENTS_OK = set(_ELEMENTS[1:])


def _number(value, low=-1e10, high=1e10):
    return type(value) in (int, float) and low <= value <= high


def _integer(value, low, high):
    return _number(value, low, high) and int(value) == value


def _sequence(value, label, low, high):
    if not isinstance(value, list) or not low <= len(value) <= high:
        raise ValueError(f'{label}数量需为 {low} 至 {high}。')
    return value


def _label(obj, default):
    value = obj.get('name', '')
    if not isinstance(value, str) or len(value) > 120:
        raise ValueError('名称请使用 120 个字符以内的文本。')
    return value.strip() or default


def _parse(sources, plan):
    """Validate the plan before any arithmetic and retain only supported fields."""
    if not isinstance(sources, dict) or not isinstance(plan, dict):
        raise ValueError('请提供计算来源和反应路径。')
    unit, standard = plan.get('unit', 'kcal/mol'), plan.get('standard', 'native')
    if not isinstance(unit, str) or unit not in _UNITS:
        raise ValueError('能量单位可选 kcal/mol、kJ/mol 或 Eh。')
    if standard not in ('native', '1M'):
        raise ValueError('请选择原标准态或换算至 1 mol/L。')
    temps = _sequence(plan.get('temperatures', []), '扫描温度点', 0, 101)
    if any(not _number(t, 1, 5000) for t in temps) or len(set(temps)) != len(temps):
        raise ValueError('请提供 1 至 5000 K 范围内互不重复的扫描温度。')
    channels = []
    size = 0
    for ci, channel in enumerate(_sequence(plan.get('channels'), '通道', 1, 12)):
        if not isinstance(channel, dict):
            raise ValueError('通道格式不正确。')
        steps = []
        for si, step in enumerate(_sequence(channel.get('steps'), '每条通道的状态', 1, 50)):
            if not isinstance(step, dict) or step.get('kind') not in ('min', 'ts'):
                raise ValueError('请将每个状态指定为稳定态或过渡态。')
            parts = []
            size += 1
            for part in _sequence(step.get('parts', []), '每个状态的组分', 0, 32):
                if not isinstance(part, dict) or not _integer(part.get('count', 1), 1, 999):
                    raise ValueError('计量系数需为 1 至 999 的整数。')
                members = []
                ids = set()
                for member in _sequence(part.get('members', []), '每个组分的构象', 0, 128):
                    if not isinstance(member, dict) or not _integer(member.get('deg', 1), 1, 100000):
                        raise ValueError('简并度需为 1 至 100000 的整数。')
                    key = member.get('id')
                    if not isinstance(key, str) or not key or not isinstance(sources.get(key), dict):
                        raise ValueError('路径引用的来源已失效，请重新选择。')
                    if key in ids:
                        raise ValueError('同一组分内来源重复，请合并构象并明确简并度。')
                    ids.add(key)
                    members.append(dict(id=key, deg=int(member.get('deg', 1))))
                parts.append(dict(count=int(part.get('count', 1)), members=members))
                size += 1 + len(members)
                if size * (len(temps) + 1) > 100000:
                    raise ValueError('数据过多，请减少构象、状态或扫描温度点。')
            steps.append(dict(name=_label(step, f'状态 {si+1}'), kind=step['kind'], parts=parts))
        channels.append(dict(name=_label(channel, f'通道 {ci+1}'), steps=steps,
                             conflict=_pair_conflict(steps, sources, standard)))
    ci, si = _sequence(plan.get('reference', [0, 0]), '零点坐标', 2, 2)
    if (type(ci) is not int or type(si) is not int or not 0 <= ci < len(channels)
            or not 0 <= si < len(channels[ci]['steps'])):
        raise ValueError('指定零点不存在，请重新选择通道和状态。')
    return channels, [ci, si], unit, standard, temps


def _token(value):
    return ' '.join(value.casefold().split()) if isinstance(value, str) else ''


def _level(source):
    # A combined energy has two levels. Its outer fields describe the SP.
    level = tuple(_token(source.get(k)) for k in _LEVEL)
    if 'pair' in source:
        freq = source['pair']['freq']
        level += tuple(_token(freq.get(k)) for k in _PAIR_FIELDS)
    return level


def _labels(level):
    return _PAIR_LABELS if len(level) > len(_LEVEL) else tuple(_LEVEL.values())


def _mismatch(levels):
    first = next(iter(levels))
    if any(len(level) != len(first) for level in levels):
        return ['频率与单点配对方式']
    return [key for key, values in zip(_labels(first), zip(*levels)) if len(set(values)) > 1]


def _pair_conflict(steps, sources, standard):
    """A shared scheme is required even for barriers far from the plot zero.

    Check just this channel's populated sources. Missing steps and incomplete
    data remain local issues. Never invent a substitute level for a missing log.
    """
    ids = {m['id'] for step in steps for part in step['parts'] for m in part['members']}
    if not any('pair' in sources[k] for k in ids):
        return None
    if not all('pair' in sources[k] for k in ids):
        return '同一通道不能混用频率与单点配对结果和普通来源。', 'EG'
    levels, thermal = set(), set()
    for k in ids:
        src = sources[k]
        level = _level(src)
        if all(level):
            levels.add(level)
        key, _ = _thermal_key(src, standard)
        if key:
            thermal.add(key)
    if len(levels) > 1:
        return '本通道配对方案不一致，请核对' + '、'.join(_mismatch(levels)) + '。', 'EG'
    if len(thermal) > 1:
        diff = [k for k, values in zip(_THERMAL_LABELS, zip(*thermal)) if len(set(values)) > 1]
        return '本通道频率步骤的' + '、'.join(diff) + '不一致。', 'G'
    return None


def _composition(value):
    if not isinstance(value, str) or not value or len(value) > 2048:
        return None
    # Reject partial matches, dummy atoms, isotopes and unparsed fragments.
    atoms = Counter()
    for token in value.split():
        if not re.fullmatch(r'(?:[A-Z][a-z]?[0-9]{0,7})+', token):
            return None
        for element, count in re.findall(r'([A-Z][a-z]?)([0-9]*)', token):
            if element not in _ELEMENTS_OK or int(count or 1) < 1:
                return None
            atoms[element] += int(count or 1)
    return atoms or None


def _thermal_key(source, standard):
    t0, state = source.get('temperature'), source.get('standard')
    thermal = _token(source.get('thermal'))
    if not _number(t0, 1, 5000) or not thermal:
        return None, '温度或热化学校正方式不明确'
    if state == 'atm':
        p = source.get('pressure')
        if not _number(p) or abs(p - 1) > 1e-6:
            return None, '标准压力无法确认为 1 atm'
        if standard == '1M':
            state = 'M'
    elif state != 'M':
        return None, '无法确认 1 atm 或 1 mol/L 标准态'
    return (t0, state, thermal), None


def _free_energy(source, standard, target):
    """Return G in Eh, native-temperature comparison key and an optional error."""
    g = source.get('gibbs')
    if not _number(g):
        return None, None, '缺少完整的总自由能 G'
    key, issue = _thermal_key(source, standard)
    if issue:
        return None, None, issue
    t0 = key[0]
    t = t0 if target is None else target
    if t != t0:
        h = source.get('enthalpy')
        if not _number(h):
            return None, None, '缺少总焓 H，不能估算其他温度下的 G'
        # S(T0)=(H(T0)-G(T0))/T0. This is not a frequency recalculation.
        g += (g - h) * ((t - t0) / t0)
    if source['standard'] == 'atm' and standard == '1M':
        # Per molecule, before applying molecular stoichiometry. c° in mol/m³.
        g += _R * t / _J_PER_MOL * math.log(1000 * _R * t / 101325)
    return g, key, None


def _ensemble(members, gibbs, temperature):
    """Compute -RT ln Z using energy differences to prevent underflow of all terms."""
    rt = _R * temperature / _J_PER_MOL
    lowest = min(gibbs)
    terms = [m['deg'] * math.exp(-(g - lowest) / rt) for m, g in zip(members, gibbs)]
    total = math.fsum(terms)
    for member, term in zip(members, terms):
        member['weight'] = term / total
    return lowest - rt * math.log(total)


class _State:
    """Validate each complete state before comparison with any other state."""

    def __init__(self, step, sources, standard, target, conflict):
        self.row = dict(name=step['name'], kind=step['kind'], parts=[], issues=[], warnings=[],
                        energy=None, gibbs=None, deltaE=None, deltaG=None,
                        forwardE=None, forwardG=None, reverseE=None, reverseG=None)
        self.level = None
        self.thermal = None
        self.atoms = Counter()
        self.charge = 0
        self.spin = 1
        self.verified = True
        self.imaginary = 0
        self.valid = {'E': True, 'G': True}
        self.energies = []
        self.gibbs = []
        if conflict:
            self.reject(*conflict)
        if not step['parts']:
            self.reject('尚未选择任何组分。')
        for index, part in enumerate(step['parts'], 1):
            self.add_part(index, part, sources, standard, target)
        expected = int(step['kind'] == 'ts')
        if self.imaginary > expected or (self.verified and self.imaginary != expected):
            self.reject(f'按计量系数共检出 {self.imaginary} 个虚频，'
                        + ('过渡态应恰有 1 个。' if expected else '稳定态应无虚频。'))
        if not self.verified:
            self.reject('频率未完整核实，电子能仅供参考，暂不计算相关能垒。', 'G')
        if self.valid['E']:
            self.row['energy'] = math.fsum(self.energies)
        if self.valid['G']:
            self.row['gibbs'] = math.fsum(self.gibbs)
        else:
            # Never show populations based on an incomplete conformer set.
            for part in self.row['parts']:
                for member in part['members']:
                    member['weight'] = None

    def note(self, message, warning=False):
        messages = self.row['warnings' if warning else 'issues']
        if message not in messages:
            messages.append(message)

    def reject(self, message, modes='EG'):
        self.note((f'{modes} 不可用，' if len(modes) == 1 else '') + message)
        for mode in modes:
            self.valid[mode] = False

    def add_part(self, index, part, sources, standard, target):
        count = part['count']
        members = [dict(member, weight=None) for member in part['members']]
        self.row['parts'].append(dict(count=count, members=members))
        if not members:
            self.reject(f'组分 {index} 缺少来源。')
            return
        identity = None
        neg = None
        fingerprints = set()
        energies, values = [], []
        for member in members:
            src = sources[member['id']]
            if 'pair' in src:
                # A newly paired file can disguise the reuse of one half of
                # an earlier conformer. Only distinct pairs can add weight.
                digests = [('频率', src['pair']['freq']['sha256']), ('单点', src['pair']['sp']['sha256'])]
            else:
                digests = [('', src.get('fingerprint'))]
            for stage, digest in digests:
                if isinstance(digest, str) and digest:
                    if digest in fingerprints:
                        self.reject(f'组分 {index} 中有相同{stage}日志，请核对构象和简并度。')
                    fingerprints.add(digest)
            name = src.get('name') or member['id']
            if src.get('issue'):
                self.reject(f'{name} 存在问题，{src["issue"]}')
            for warning in src.get('warnings') or []:
                self.note(f'{name} · {warning}', True)
            atoms = _composition(src.get('composition'))
            charge, spin = src.get('charge'), src.get('multiplicity')
            if not atoms or not _integer(charge, -9999, 9999) or not _integer(spin, 1, 9999):
                self.reject(f'{name} 的元素组成、电荷或自旋多重度不明确。')
            elif identity is None:
                identity = atoms, int(charge), int(spin)
            elif identity != (atoms, charge, spin):
                self.reject(f'组分 {index} 内构象的组成、电荷或自旋多重度不一致。')

            level = _level(src)
            if not all(level):
                missing = '、'.join(k for k, v in zip(_labels(level), level) if not v)
                self.reject(f'{name} 缺少可核对的{missing}。')
            elif self.level is None:
                self.level = level
            elif level != self.level:
                self.reject(f'{name} 与其他组分或构象的计算条件不一致。')

            freqs = src.get('imaginary')
            if (src.get('freqOK') is not True or not isinstance(freqs, list)
                    or any(not _number(v) or v >= 0 for v in freqs)):
                self.verified = False
            else:
                if neg is not None and neg != len(freqs):
                    self.reject(f'组分 {index} 的构象虚频数不一致。')
                neg = len(freqs)
                if any(v > -50 for v in freqs):
                    self.note(f'{name} 有绝对值小于 50 cm⁻¹ 的虚频，请核实振动方向。', True)

            if _number(src.get('energy')):
                energies.append(src['energy'])
            else:
                self.reject(f'{name} 缺少电子能。', 'E')
            g, thermal, issue = _free_energy(src, standard, target)
            issue = src.get('_qh_problem') or issue
            if issue:
                self.reject(f'{name} {issue}。', 'G')
            else:
                if self.thermal is None:
                    self.thermal = thermal
                elif thermal != self.thermal:
                    self.reject(f'{name} 与其他组分或构象的原始温度、标准态或热化学校正不一致。', 'G')
                values.append(g)

        if identity is not None:
            atoms, charge, spin = identity
            self.atoms.update({el: n * count for el, n in atoms.items()})
            self.charge += charge * count
            if spin != 1:
                if count > 1 or self.spin != 1:
                    self.reject('含多个非单重态组分，无法确定总自旋耦合。')
                self.spin = spin
        self.imaginary += count * (neg or 0)
        if len(energies) == len(members):
            self.energies.append(count * min(energies))
        if len(values) == len(members) and self.valid['G']:
            t = self.thermal[0] if target is None else target
            self.gibbs.append(count * _ensemble(members, values, t))

    def difference(self, other, mode, factor, label):
        if not self.valid[mode]:
            return None
        if not other.valid[mode]:
            self.note(f'{label}缺少有效的 {mode}，无法比较。')
            return None
        mismatch = _mismatch((self.level, other.level))
        if self.atoms != other.atoms:
            mismatch.append('元素组成')
        if self.charge != other.charge:
            mismatch.append('总电荷')
        if self.spin != other.spin:
            mismatch.append('总自旋多重度')
        if mode == 'G':
            mismatch.extend(k for k, a, b in zip(_THERMAL_LABELS,
                                                  self.thermal, other.thermal) if a != b)
        if mismatch:
            self.note(f'与{label}的{"、".join(mismatch)}不一致，无法比较 {mode}。')
            return None
        key = 'energy' if mode == 'E' else 'gibbs'
        return (self.row[key] - other.row[key]) * factor


def _profile(channels, sources, reference, unit, standard, target):
    paths = [[_State(step, sources, standard, target, ch['conflict']) for step in ch['steps']] for ch in channels]
    zero = paths[reference[0]][reference[1]]
    issues, warnings = [], []
    if not zero.valid['E']:
        issues.append('指定零点缺少可用的 E，无法绘制相对电子能。')
    if not zero.valid['G']:
        issues.append('指定零点缺少可用的 G，无法绘制相对自由能。')
    factor = _UNITS[unit]
    temperatures, first = set(), set()
    for path in paths:
        for i, state in enumerate(path):
            row = state.row
            # Each adjacent minimum/TS pair can remain usable even if the
            # plotting reference is at a different temperature or is missing.
            row['temperature'] = None
            if state.valid['G']:
                row['temperature'] = target if target is not None else state.thermal[0]
                temperatures.add(row['temperature'])
            for mode in 'EG':
                row['delta' + mode] = state.difference(zero, mode, factor, '指定零点')
            if row['kind'] != 'ts':
                continue
            for offset, direction, label in ((-1, 'forward', '前一稳定态'), (1, 'reverse', '后一稳定态')):
                j = i + offset
                if not 0 <= j < len(path) or path[j].row['kind'] != 'min':
                    state.note(f'缺少相邻的{label}，未计算该方向能垒。', True)
                    continue
                other = path[j]
                if not other.verified or not state.verified:
                    state.note(f'过渡态或{label}频率未核实，未计算该方向能垒。', True)
                    continue
                for mode in 'EG':
                    barrier = state.difference(other, mode, factor, label)
                    row[direction + mode] = barrier
                    if barrier is not None and barrier < 0:
                        state.note(f'相对{label}的 {mode} 能垒为负值，请复核结构与计算条件。', True)
            if i == 1 and row['forwardG'] is not None:
                first.add(row['temperature'])
    temp = target if target is not None else next(iter(temperatures)) if len(temperatures)==1 else None
    if len(temperatures)>1:
        warnings.append('各状态的温度不同，请按各步来源核对。不同温度间不计算相对自由能。')
    if target is not None:
        warnings.append('非原温度下按 H、S 不变估算 G(T) = H − TS，未重算频率或热容。')
    if standard == '1M':
        warnings.append('对每个 1 atm 分子加 RT ln(1000RT/101325)，已为 1 mol/L 的来源保持原值。')
    return dict(temperature=temp, mixedTemperatures=len(temperatures)>1,
                firstTemperature=next(iter(first)) if len(first)==1 else None,
                issues=issues, warnings=warnings,
                channels=[dict(name=ch['name'], steps=[s.row for s in path])
                          for ch, path in zip(channels, paths)])


def evaluate(sources, plan):
    """Evaluate native results and any explicitly requested constant-H,S scans.

    Each component is an independent ensemble. Its count multiplies the whole
    ensemble free energy, never its degeneracy. Barriers use only the immediately
    adjacent minima and are independent of the choice of plotting zero.
    """
    channels, reference, unit, standard, temps = _parse(sources, plan)
    args = channels, sources, reference, unit, standard
    result = _profile(*args, target=None)
    if 'qh' in plan:
        import low_freq
        return low_freq.evaluate(sources,plan,args,result)
    result.update(unit=unit, standard=standard, reference=reference,
                  scan=[_profile(*args, target=t) for t in temps])
    if temps:
        result['warnings'].append('温度扫描假设各构象 H、S 不变，按 G(T) = H − TS 估算并重新加权。')
    return result
