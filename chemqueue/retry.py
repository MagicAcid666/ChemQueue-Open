"""Validate an independent Gaussian retry. Never write files or submit jobs."""
import re

import chem
import ester_local
from state import unpack


_NUMBER = re.compile(chem._FLOAT, re.ASCII)
_ORIENTATION = re.compile(r'(Standard|Input|Z-Matrix) orientation:', re.I)
_BORDER = re.compile(r'-{5,}')
_CHARGE = re.compile(r'Charge\s*=\s*([+-]?[0-9]{1,4})\s+Multiplicity\s*=\s*([1-9][0-9]{0,3})', re.I)
_BOUNDARY = re.compile(r'^(?:entering gaussian system|link1:|--link1--|normal termination of gaussian|'
                       r'\*\s*o\s+r\s+c\s+a\s*\*)', re.I)
_UNSAFE = re.compile(
    r'geom\s*[=(]|modred|redundant|gic\b|freeze|frozen|scan|z-matrix|counterpoise|'
    r'fragment|field\b|charge\b|units\b|bohr|irc\b|pbc\b|oniom|qst[23]|restart|'
    r'\bchk|allcheck|checkp|readfc|readisotopes|readguess|oldchk', re.I)


def job_log(services, j):
    """Use the exact archived log, with bounded reads and no ledger writes."""
    report = j.get('report') or {}
    path = report.get('path')
    if not path or j.get('active'):
        raise ValueError('需要已离开队列且有日志路径的作业。也可导入对应的本地日志。')
    if services.app.demo:
        return chem.demo_log(j['name'], report.get('status')), path

    def matching_file(job):
        f = next((v for v in services.job_files(job)['files']
                  if v['kind'] == 'log' and v['path'] == path), None)
        if (not f or not f.get('stamp') or not f.get('size') or not f.get('mtime')
                or any(f[k] != report.get(k) for k in ('size', 'mtime'))):
            raise ValueError('日志与原作业记录不一致，请核实路径、大小和修改时间。')
        return f

    before = matching_file(j)
    record = services.app.accounts[j['user']].call('analysis', {'path': path})
    current = services.job_record(j)
    if (current.get('active') or any((current.get('report') or {}).get(k) != report.get(k)
                                     for k in ('path', 'mtime', 'size'))
            or any(record.get(k) != before[k] for k in ('path', 'mtime', 'size'))
            or matching_file(current)['stamp'] != before['stamp']):
        raise ValueError('读取期间作业或日志已变化，请重新打开排查。')
    log = unpack(record)
    if record.get('clipped'):
        # Do not join a header and tail across a possible restart or Link1.
        return log.partition('\n')[2], path + ' · 末尾 6 MiB'
    return log, path


def _numbers(fields):
    values = [chem._num(v) if _NUMBER.fullmatch(v) else None for v in fields]
    if any(v is None or abs(v) > 1e6 for v in values):
        raise ValueError('坐标中有无效或越界数值，请核实日志和输入。')
    return values


def _table(lines, i):
    """An interrupted table may be skipped. A complete but invalid one must fail."""
    if i+5 >= len(lines):
        return None
    header = ' '.join(lines[i+2].lower().split())
    labels = ' '.join(lines[i+3].lower().split())
    typed = ('center atomic atomic coordinates (angstroms)', 'number number type x y z')
    untyped = ('center atomic coordinates (angstroms)', 'number number x y z')
    if (not _BORDER.fullmatch(lines[i+1]) or not _BORDER.fullmatch(lines[i+4])
            or (header, labels) not in (typed, untyped)):
        raise ValueError('未能核实 Gaussian 坐标表头与单位，需使用完整的 Å 坐标表。')
    width = 6 if (header, labels) == typed else 5
    rows = []
    for k in range(i+5, len(lines)):
        line = lines[k]
        if _BORDER.fullmatch(line):
            if not rows:
                raise ValueError('日志坐标表为空，请核对原文件。')
            return rows
        if line.lower().startswith(('error termination', 'convergence failure', 'segmentation ')):
            return None
        cols = line.split()
        if (len(cols) != width or cols[0] != str(len(rows)+1)
                or not re.fullmatch(r'[1-9][0-9]{0,2}', cols[1])
                or (width == 6 and cols[2] != '0') or len(rows) >= 10000):
            raise ValueError('坐标表原子编号、类型或数量异常，请检查是否截断、含虚原子或特殊中心。')
        symbol = chem._symbol(cols[1])
        if not symbol or symbol == 'X':
            raise ValueError('坐标表存在无法识别的元素或虚原子。')
        _numbers(cols[-3:])
        rows.append([symbol, *cols[-3:]])
    return None


def last_geometry(log):
    """Only consider the last uninterrupted run. Do not inherit earlier evidence."""
    lines = [s.strip() for s in log.splitlines()]
    start = next((i+1 for i in range(len(lines)-1, -1, -1) if _BOUNDARY.match(lines[i])), 0)
    charge = step = frame = count = None
    skipped = 0
    ended = False
    for i in range(start, len(lines)):
        line = lines[i]
        low = line.lower()
        if low.startswith('error termination'):
            ended = True
        elif re.match(r'charge\s*=', low):
            if ended or frame:
                charge = step = frame = count = None
                skipped = 0
                ended = False
            match = _CHARGE.fullmatch(line)
            if not match or charge:
                raise ValueError('日志包含复杂或重复的电荷与多重度信息，请核实计算段。')
            charge = tuple(map(int, match.groups()))
        elif ended:
            if _ORIENTATION.fullmatch(line) or low.startswith(('scf done:', 'step number', '#')):
                raise ValueError('日志混有多次计算，请仅提供最后一次失败的完整计算段。')
        elif low.startswith('natoms='):
            m = re.match(r'natoms=\s*([1-9][0-9]{0,5})\b', low)
            if not m or (count is not None and count != int(m[1])):
                raise ValueError('日志原子数不一致，请核对计算段。')
            count = int(m[1])
        elif low.startswith('step number'):
            m = chem._STEP.match(line)
            if m:
                step = int(m[1])
        elif _ORIENTATION.fullmatch(line):
            if low.startswith('z-matrix'):
                frame = None
                continue
            atoms = _table(lines, i)
            if atoms:
                frame = dict(atoms=atoms, orientation=line[:-1], line=i+1)
                skipped = 0
            else:
                skipped += 1
    if not frame:
        raise ValueError('最后一段计算未找到完整的 Standard / Input orientation 坐标表，请改用原始结构。')
    if not charge:
        raise ValueError('缺少同一计算段的 Charge / Multiplicity。请粘贴该段的电荷、多重度、末次完整坐标表和报错，或改用原始结构。')
    if count is not None and count != len(frame['atoms']):
        raise ValueError('日志坐标表的原子数与 NAtoms 不符。')
    return dict(frame, charge=charge[0], spin=charge[1], step=step, skipped=skipped)


def _structure(atoms, charge, spin):
    coordinates = [[a[0], *_numbers(a[1:])] for a in atoms]
    if len({tuple(row[1:]) for row in coordinates}) != len(atoms):
        raise ValueError('存在坐标重合的原子，请手动检查结构。')
    return dict(coordinates=coordinates, charge=charge, spin=spin)


def geometry(draft, log=None, source=''):
    """For existing decks, rendering is optional. Replacement requires full validation."""
    content = draft['content']
    try:
        deck = ester_local.parse_deck(content)
        original = [line.split() for line in deck['xyz'].splitlines()[2:]]
        if log is None:
            return _structure(original, deck['charge'], deck['spin'])
    except ValueError as exc:
        if log is None:
            return None
        raise ValueError('替换结构仅支持单段、无附加段的普通 Å 直角坐标输入。' + str(exc)) from None

    header, _, molecule = re.split(r'\n[ \t]*\n', content.strip(), maxsplit=2)
    route = header[header.index('#'):]
    xyz = molecule.splitlines()[1:]
    if _UNSAFE.search(route) or any(len(row.split()) != 4 for row in xyz):
        raise ValueError('存在指定单位、约束、冻结标记或特殊路线，无法安全替换结构。请人工核对。')
    frame = last_geometry(log)
    atoms = frame.pop('atoms')
    if (frame['charge'], frame['spin']) != (deck['charge'], deck['spin']):
        raise ValueError('日志与输入的电荷或自旋多重度不一致。')
    if len(atoms) != len(original):
        raise ValueError('日志与输入的原子数不一致。')
    for i, (a, b) in enumerate(zip(atoms, original), 1):
        if a[0] != b[0]:
            raise ValueError('日志与输入的元素顺序不一致，第 %d 个原子为 %s / %s。' % (i, a[0], b[0]))
    electrons = sum(chem._ELEMENTS.index(row[0]) for row in atoms) - frame['charge']
    paired = electrons - (frame['spin']-1)
    if paired < 0 or paired % 2:
        raise ValueError('体系电子数与自旋多重度不相容。')
    result = _structure(atoms, frame['charge'], frame['spin'])
    before = '\n'.join(xyz)
    # Keep the original element labels and charge line. Copy coordinate digits verbatim.
    after = '\n'.join('  '.join([line.split()[0], *atom[1:]]) for line, atom in zip(xyz, atoms))
    start = content.rindex(before)
    draft['content'] = content[:start] + after + content[start+len(before):]
    draft['changes'].append(dict(before=before, after=after, geometry=True))
    return dict(result, step=frame['step'], line=frame['line'], orientation=frame['orientation'],
                skipped=frame['skipped'], source=source)
