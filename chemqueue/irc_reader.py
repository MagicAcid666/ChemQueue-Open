"""Read accepted IRC points. Completion of a path never certifies an optimized minimum."""
import re

from chem import _ENERGY, _ERROR, _FLOAT, _HIGH_ENERGY, _TERM, _num, _symbol


_POINT = re.compile(r'^Point\s+Number\s*:\s*(\d{1,7})\s+Path\s+Number\s*:\s*(\d{1,4})\b', re.I)
_NEXT = re.compile(r'^Point\s+Number\s*(\d{1,7})\s+in (forward|reverse) path direction', re.I)
_DONE = re.compile(r'^Calculation of (forward|reverse) path complete\b', re.I)
_HEADER = re.compile(r'^Rxn path following direction\s*=\s*(Forward|Reverse|Both)\b', re.I)
_ROUTE = re.compile(r'\birc\s*=?\s*(?:\(([^)]*)\)|(forward|reverse)\b)', re.I)
_NATOMS = re.compile(r'^NAtoms\s*=\s*(\d{1,7})\b', re.I)
_REFERENCE = re.compile(r'^Energies reported relative to the TS energy of\s+(' + _FLOAT + r')', re.I)
_TABLE = re.compile(r'^Energy\s+Rx\s*Coord\b', re.I)
_LIMIT = re.compile(r'(?:maximum number of (?:points|steps).*(?:reached|exceeded)|'
                    r'(?:reached|exceeded).*(?:maximum|limit).*(?:point|step)|'
                    r'number of points exceeded|maximum points reached|'
                    r'corrector integration did not converge|no imaginary frequencies at ts)', re.I)
_BOUNDARY = re.compile(r'^(?:entering gaussian system|--link1--|link1:\s*proceeding|\*\s*o\s+r\s+c\s+a\s*\*)', re.I)
_ORIENT = ('input orientation:', 'standard orientation:', 'z-matrix orientation:')
_ORCA = re.compile(r'^(?:intrinsic reaction coordinate calculation|irc path summary|\*+\s*(?:forward|backward) irc\b)', re.I)
_STATE = re.compile(r'^Charge\s*=\s*([+-]?\d{1,4})\s+Multiplicity\s*=\s*([1-9]\d{0,3})(?=$|\s)', re.I)
_MAX_ATOMS = 512
_MAX_POINTS = 10000
_INCOMPLETE = '未读到 IRC 正常结束标记，轨迹可能仍在计算或已截断。'
_BROKEN = '路径点的坐标缺失、编号不连续或原子排列发生了变化，末点须复核。'
_AMBIGUOUS = '路径方向存在冲突，不能指派正反向。'


def _atom(el, xyz):
    symbol = _symbol(el)
    values = [_num(v) for v in xyz]
    if symbol and symbol != 'X' and all(v is not None and abs(v) < 1e6 for v in values):
        return [symbol] + values


def _geometry(lines, start):
    """A Gaussian coordinate block must close, have ordered rows and use angstroms."""
    atoms = []
    for i in range(start+1, min(len(lines), start+_MAX_ATOMS+9)):
        line = lines[i]
        if line.startswith('---'):
            if atoms:
                return atoms
        elif not atoms and i <= start+6 and (not line or line.lower().startswith(('center', 'number'))):
            if 'bohr' in line.lower():
                return None
        else:
            cols = line.split()
            if (len(cols) not in (5, 6) or cols[0] != str(len(atoms)+1)
                    or not cols[1].isdigit() or len(atoms) >= _MAX_ATOMS):
                return None
            atom = _atom(cols[1], cols[-3:])
            if not atom:
                return None
            atoms.append(atom)
    return None


def _sample(frames):
    if len(frames) <= 50:
        return frames
    return [frames[round(i*(len(frames)-1)/49)] for i in range(50)]


def _summary(lines, start, reference):
    # The Gaussian summary is arranged reverse-end -> TS -> forward-end.
    # Energies are relative to the TS. Later pages repeat indices for bond
    # lengths and angles, and must not be read as additional IRC points.
    if reference is None:
        return {}
    rows = []
    for i in range(start+1, min(len(lines), start+2*_MAX_POINTS+6)):
        fields = lines[i].split()
        if not rows and i <= start+3 and (not fields or lines[i].startswith('---')):
            continue
        if not fields or not fields[0].isdigit():
            break
        if len(fields) < 3 or len(fields[0]) > 7 or not fields[0].isascii():
            return {}
        number = int(fields[0])
        e, x = _num(fields[1]), _num(fields[2])
        if (e is None or x is None or (x == 0 and abs(e) > 1e-6)
                or (rows and (number <= rows[-1][0] or x <= rows[-1][1]))):
            return {}
        rows.append((number, x, round(reference+e, 12)))
    zero = [number for number, x, _ in rows if x == 0]
    if len(zero) != 1:
        return {}
    ts = zero[0]
    # Do not renumber a sparse summary. Step numbers on either side are
    # offsets from the TS row, not ordinal positions in our parsed list.
    return dict(reverse={ts-n:v for n, _, v in rows if n<=ts},
                forward={n-ts:v for n, _, v in rows if n>=ts})


def _leg():
    return dict(frames=[], labels=set(), warnings=[], closed=False, last=-1)


def _gaussian(lines):
    """Parse a single Gaussian job or a recognizable fragment."""
    legs, job_labels, states = {}, set(), set()
    orientation = energy = reference = natoms = sequence = None
    point_intent = current = None
    summary = {}
    summary_expected = False
    normal = failed = finished = irc = both = False
    warnings = []
    for i, s in enumerate(lines):
        if not s or s[0].isdigit() or s[0] in '.-+':
            continue
        low = s.lower()
        if s.startswith('#') and not low.startswith('# of'):
            # Route cards can be hard-wrapped in the middle of a keyword.
            route = s
            for part in lines[i+1:i+8]:
                if not part or part.startswith('---'):
                    break
                route += part
            if re.search(r'\birc\b', route, re.I):
                irc = True
                m = _ROUTE.search(route)
                if m:
                    job_labels.update(re.findall(r'\b(?:forward|reverse)\b', (m[1] or m[2]).lower()))
        elif _ORCA.match(s):
            return dict(paths=[], warnings=['ORCA 的 IRC 输出列出了路径信息，需另载入正向和反向的 '
                                            '*_IRC_F.xyz、*_IRC_B.xyz 或各自的 *_trj.xyz 坐标。'])
        elif _TERM.match(s):
            normal = 'gaussian' in low
        elif _ERROR.search(s):
            failed = True
        elif low.startswith('reaction path calculation complete'):
            finished = True
        elif low.startswith('summary of reaction path following'):
            irc = True
            summary_expected = True
        elif low.startswith('follow reaction path in both directions'):
            both = irc = True
        elif m := _HEADER.match(s):
            irc = True
            if m[1].lower() == 'both':
                both = True
            else:
                job_labels.add(m[1].lower())
        elif m := _STATE.match(s):
            states.add((int(m[1]), int(m[2])))
        elif m := _NATOMS.match(s):
            natoms = int(m[1])
        elif low.startswith(_ORIENT):
            orientation = _geometry(lines, i)
            energy = None
        elif m := _ENERGY.match(s):
            energy = _num(m[3])
        elif ('mp2' in low or 'ccsd(t)' in low or 'e(corr)' in low) and (m := _HIGH_ENERGY.search(s)):
            energy = _num(m[2])
        elif m := _REFERENCE.match(s):
            reference = _num(m[1])
            summary_expected = True
        elif _TABLE.match(s):
            summary_expected = True
            summary = _summary(lines, i, reference)
        elif m := _NEXT.match(s):
            point_intent = (int(m[1]), m[2].lower())
        elif m := _DONE.match(s):
            if current is not None:
                current['labels'].add(m[1].lower())
                current['closed'] = True
            point_intent = None
        elif _LIMIT.search(s):
            warnings.append('IRC 出现步数上限、校正失败或起点虚频异常，请检查路径是否走完。')
        elif m := _POINT.match(s):
            n, path = int(m[1]), int(m[2])
            irc = True
            if path not in (1, 2) or n > _MAX_POINTS:
                warnings.append('无法识别路径编号或路径点过多。')
                break
            current = legs.setdefault(path, _leg())
            if current['closed'] or n <= current['last']:
                warnings.append('同一方向出现重复路径编号，请分别提供各次计算的输出。')
                break
            if n > current['last']+1 and not (n == 1 and path == 2 and current['last'] == -1):
                current['warnings'].append(_BROKEN)
            current['last'] = n
            if n and point_intent:
                current['labels'].add(point_intent[1])
                if point_intent[0] != n:
                    current['warnings'].append(_BROKEN)
            point_intent = None
            # A point marker is printed *after* its corrector iterations.
            # Prefer the accepted structure printed directly below it.
            atoms = orientation
            if i+1 < len(lines) and lines[i+1].lower().rstrip(':') == 'current structure':
                atoms = None
                if i+2 < len(lines) and lines[i+2].lower().startswith('cartesian coordinates (ang'):
                    atoms = _geometry(lines, i+2)
            if n == 0 and path == 2 and not atoms and 1 in legs and legs[1]['frames']:
                first = legs[1]['frames'][0]
                if first['point'] == 0:
                    atoms, energy = first['atoms'], first['energy']
            if not atoms or (natoms and natoms != len(atoms)):
                current['warnings'].append(_BROKEN)
            else:
                symbols = tuple(a[0] for a in atoms)
                if sequence is None:
                    sequence = symbols
                if symbols != sequence:
                    current['warnings'].append(_BROKEN)
                else:
                    frames = current['frames']
                    if len(frames) > 120 and len(frames)*len(atoms) > 100000:
                        frames[:] = frames[::2]
                    frames.append(dict(point=n, atoms=atoms, energy=energy))
            orientation = energy = None
    if not irc:
        return None
    if summary_expected and not summary:
        warnings.append('未能核对 Gaussian IRC 汇总表，请检查 TS 参考能量、路径编号和反应坐标。')
    if failed:
        warnings.append('IRC 计算异常终止，仅供排查。')
    elif not normal:
        warnings.append(_INCOMPLETE)
    charge, multiplicity = next(iter(states)) if len(states) == 1 else (None, None)
    if len(states) > 1:
        warnings.append('同一计算段中存在多组电荷和自旋多重度，无法确定 IRC 电子态。')
    paths = []
    for k, leg in legs.items():
        frames = leg['frames']
        if not frames or frames[-1]['point'] == 0:
            warnings.append('至少一个方向缺少可读取的非零路径点。')
            continue
        if k == 2 and frames[0]['point'] == 1 and 1 in legs and legs[1]['frames']:
            ts = legs[1]['frames'][0]
            if ts['point'] == 0:
                frames.insert(0, dict(ts))
        if frames[0]['point'] != 0:
            leg['warnings'].append('缺少路径起点，无法核对是否来自同一过渡态。')
        labels = leg['labels'] | job_labels
        if not labels and (both or len(legs) == 2):
            labels.add('forward' if k == 1 else 'reverse')
        if len(labels) != 1:
            leg['warnings'].append(_AMBIGUOUS if labels else '未找到明确的路径方向标记。')
            direction = 'unknown'
        else:
            direction = next(iter(labels))
        if not (leg['closed'] or finished):
            leg['warnings'].append('未确认该方向的 IRC 路径已经完成。')
        if summary and direction != 'unknown':
            values = summary[direction]
            if max(values) != leg['last'] or len(values) != leg['last']+1:
                leg['warnings'].append('路径点数与 Gaussian 汇总表不符。')
            if max(values) == leg['last']:
                for frame in frames:
                    if frame['point'] in values:
                        frame['energy'] = values[frame['point']]
        problems = list(dict.fromkeys(warnings+leg['warnings']))
        paths.append(dict(direction=direction, frames=_sample(frames), complete=not problems,
                          charge=charge, multiplicity=multiplicity, warning=''.join(problems)))
    if not paths:
        warnings.append('未能从此段 IRC 中取得有效路径点，请检查原始完整文件。')
    if len(paths) == 2 and paths[0]['direction'] == paths[1]['direction']:
        for p in paths:
            p.update(complete=False, direction='unknown', warning=p['warning']+_AMBIGUOUS)
        warnings.append(_AMBIGUOUS)
    return dict(paths=paths, warnings=list(dict.fromkeys(warnings)))


def read(text):
    """Return the last IRC job, accepting a pair of separate directional jobs."""
    if not isinstance(text, str):
        raise ValueError('请输入 IRC 日志文本。')
    blocks = []
    lines = []
    def flush():
        if lines:
            block = _gaussian(lines)
            if block:
                blocks.append(block)
            lines.clear()
    for raw in text.splitlines():
        s = raw.strip()
        if _BOUNDARY.match(s):
            flush()
        lines.append(s)
        if _TERM.match(s):
            flush()
    flush()
    if not blocks:
        return dict(paths=[], warnings=[])
    last = blocks[-1]
    if len(blocks) == 2 and all(len(block['paths']) == 1 for block in blocks):
        paths = [block['paths'][0] for block in blocks]
        if {p['direction'] for p in paths} == {'forward', 'reverse'}:
            return dict(paths=paths, warnings=list(dict.fromkeys(blocks[0]['warnings']+last['warnings'])))
    if len(blocks) > 1:
        last['warnings'].append('日志包含多次 IRC，仅显示最后一段，请核对来源。')
        for p in last['paths']:
            p.update(complete=False)
    return last

