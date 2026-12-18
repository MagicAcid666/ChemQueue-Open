"""Read Gaussian and ORCA text locally. Finite values only, all energies in Eh."""
import math
import re


_ELEMENTS = ("X H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn "
             "Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce "
             "Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn "
             "Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl "
             "Mc Lv Ts Og").split()
_FLOAT = r'[-+]?(?:\d{1,17}(?:\.\d{0,25})?|\.\d{1,25})(?:[DEde][-+]?\d{1,3})?'
_TERM = re.compile(r'^(?:normal termination of gaussian|\**\s*orca terminated normally)', re.I)
_ERROR = re.compile(r'error termination|orca finished by error termination|aborting the run|'
                    r'segmentation violation|segmentation fault|out of memory|no space left on device|'
                    r'convergence failure\s*--\s*run terminated|not enough memory|erroneous write|'
                    r'(?:slurmstepd.*oom_kill|detected.*oom.kill)', re.I)
_ENERGY = re.compile(r'^(?:SCF Done:\s*([^=]+?)\s*=|(FINAL SINGLE POINT ENERGY))\s*(' + _FLOAT + r')', re.I)
_HIGH_ENERGY = re.compile(r'\b(E(?:U|R|RO)?MP2|CCSD\(T\)|E\(CORR\))\s*=\s*(' + _FLOAT + r')', re.I)
_STEP = re.compile(r'(?:^Step number\s+|GEOMETRY OPTIMIZATION CYCLE\s+)(\d{1,8})(?:\s+out of a maximum of\s+(\d{1,8}))?', re.I)
_CONV = re.compile(r'^(Max(?:imum)?|RMS)\s+(Force|Gradient|Displacement|Step)\s+'
                   r'(\*+|' + _FLOAT + r')\s+(' + _FLOAT + r'|\*+)\s+(YES|NO)\b', re.I)
_FREQ = re.compile(r'^Frequencies\s+--(?!-)\s+(.+)$', re.I)
_NUMERIC_LINE = re.compile(r'^[\d\s.+DEde*-]+$')
_ORCA_FREQ = re.compile(r'^(\d{1,6})\s*:\s*(' + _FLOAT + r')\s*cm(?:\*\*|\^)?-1\b', re.I)
_ORCA_ROUTE = re.compile(r'^(?:\|\s*\d+\s*>\s*)?(!(?!!).*[A-Za-z].*)$')
# Exclude archive copies and title lines such as "# Project 1". A real
# route starts with a print flag, a model chemistry or a route keyword.
_GAUSSIAN_ROUTE = re.compile(r'^[ \t]*#(?!#|[ \t]+of\b|[^\n]*\\)[^\n]*', re.I | re.M)
_GAUSSIAN_SIGNATURE = re.compile(
    r'^#[ \t]*'
    r'(?=(?:[pnt](?=\s|$)|[\w()+,.*-]+[ \t]*[/=]|'
    r'(?:opt(?:imize)?|freq|irc|sp|force|geom|guess|scf|scrf|int|integral|'
    r'nosym\w*|symmetry|pop|iop|td|stable|units|genchk|chkbasis|'
    r'(?:ro|r|u)?(?:hf|mp2|b3lyp|pbe0?|b97d|m06-?2x|[wω]b97x-?d[34]?))\b))', re.I)
_IRREP = re.compile(r"(?:\d+-)?[A-Za-z][\w'\"+-]{0,15}")
_HARMONIC = re.compile(r'^[ \t]*Harmonic frequencies \(cm', re.I | re.M)


def gaussian_route(lines, index=0):
    """Undo the Gaussian echo's one-column margin, keeping real spaces."""
    parts = []
    for line in lines[index:index+32]:
        s = line.lstrip()
        if not s or s.startswith(('---', 'SCF Done', 'Step number', 'Standard orientation',
                                  'Input orientation', 'Frequencies', 'Charge =', 'Link1:', 'NAtoms=')):
            break
        if '\\' in line:
            # A wrapped archive echo can put its backslash on the next row.
            return ''
        # Do not strip a trailing blank or the second leading blank. Either
        # can be the only boundary separating two keywords at a hard wrap.
        parts.append(line[1:] if line.startswith(' ') else line)
    route = ''.join(parts).strip()
    return route if _GAUSSIAN_SIGNATURE.match(route) else ''


def gaussian_routes(text, start=0, end=None):
    end = len(text) if end is None else end
    for header in _GAUSSIAN_ROUTE.finditer(text, start, end):
        route = gaussian_route(text[header.start():min(end, header.start()+2048)].splitlines())
        if route:
            yield route


def generated_freq(route):
    return all(re.search(pattern, route, re.I) for pattern in
               (r'\bgeom\s*=\s*allcheck\b', r'\bgenchk\b', r'\bfreq\b'))


_THERMO = [
    ('zpe', 'zero-point correction='),
    ('zpe', 'zero point energy'),
    ('zpeTotal', 'sum of electronic and zero-point energies='),
    ('thermal', 'sum of electronic and thermal energies='),
    ('enthalpy', 'sum of electronic and thermal enthalpies='),
    ('gibbs', 'sum of electronic and thermal free energies='),
    ('enthalpy', 'total enthalpy'),
    ('gibbs', 'final gibbs free energy'),
]
_THERMO_HEAD = tuple(s.split()[0] for _, s in _THERMO)
_STOPS = [
    (r'no space left on device|disk quota exceeded|erroneous write|write error in ntrerr|write error in fileio',
     '写入失败，请检查磁盘、配额和临时目录。'),
    (r'out of memory|insufficient memory|not enough memory|galloc:|oom[_ -]kill|memory allocation failed',
     '出现内存不足或分配失败信息，请检查作业内存申请。'),
    (r'convergence failure\s*--\s*run terminated|scf.*(?:has not converged|not converged|did not converge)|'
     r'convergence criterion not met|convergence failure in scf',
     'SCF 未收敛，请核对输入结构、电荷、多重度和初猜。'),
    (r'number of steps exceeded|maximum number of optimization cycles\b(?![\s.:=]*\d)',
     '几何优化达到步数上限，尚未收敛。请核对最后的结构和收敛表。'),
    (r'optimization stopped\.',
     '几何优化提前停止，请核对优化步数与收敛表。'),
    (r'formbx had a problem|error in internal coordinate|linear angle in bend|bend failed for angle',
     '内坐标构建失败，请检查几何结构和相关约束。'),
    (r'error in link 0|qperr|syntax error|unrecognized keyword|unknown keyword',
     '输入格式或关键词未被识别，请检查报错行。'),
    (r'invalid charge and multiplicity|combination of multiplicity.*impossible',
     '请核对电荷、自旋多重度和电子数。'),
    (r'fileio operation on non-existent file|error opening file|no such file or directory',
     '文件访问失败，请检查输入及检查点文件路径。'),
]
_STOPS = [(re.compile(pattern, re.I), message) for pattern, message in _STOPS]
_SEGFAULT = re.compile(r'segmentation (?:violation|fault)', re.I)


def _diagnose(lines, start):
    """Prefer the nearest specific failure in this run to generic teardown messages."""
    segfault = False
    for index in range(len(lines)-1, start-1, -1):
        line = lines[index]
        if not line or _NUMERIC_LINE.fullmatch(line):
            continue
        for pattern, message in _STOPS:
            if pattern.search(line):
                return message
        if _SEGFAULT.search(line):
            segfault = True
    if segfault:
        return '计算进程发生段错误，请核对末尾日志和资源限制。'
    return '检测到异常结束标记，请核对日志末尾和 PBS 错误输出。'


def _num(value):
    try:
        x = float(value.lower().replace('d', 'e'))
        return x if math.isfinite(x) and abs(x) < 1e50 else None
    except (ValueError, OverflowError):
        return None


def _symbol(s):
    if re.fullmatch(r'-?[0-9]{1,4}', s):
        n = int(s)
        return _ELEMENTS[n] if 0 < n < len(_ELEMENTS) else 'X'
    t = s.capitalize()
    return t if t in _ELEMENTS else None


def _geometry(lines, i, orca):
    """Read one complete orientation. An interrupted table cannot replace a previous one."""
    atoms = []
    for j in range(i+1, min(len(lines), i+10010)):
        row = lines[j].strip()
        if not row or row.startswith('---') or (orca and row.startswith('>')):
            if atoms:
                return atoms
            continue
        cols = row.split()
        if orca and len(cols) == 4:
            el = _symbol(cols[0])
        elif not orca and len(cols) in (5, 6) and cols[0].isdigit():
            el = _symbol(cols[1])
        else:
            el = None
        if el is None:
            if atoms or j > i+6:
                break
            continue
        xyz = [_num(v) for v in cols[-3:]]
        if any(v is None or abs(v) > 1e6 for v in xyz):
            break
        atoms.append([el] + xyz)
    return []


def _gaussian_modes(lines, i, freqs, geom):
    if not geom or not any(f is not None and f < 0 for f in freqs):
        return []
    for k in range(i+1, min(len(lines), i+13)):
        if re.match(r'^\s*Atom\s+AN\s+', lines[k], re.I):
            break
        if 'Frequencies' in lines[k]:
            return []
    else:
        return []
    if k + len(geom) >= len(lines):
        return []
    by_mode = [[] for _ in freqs]
    for idx, atom in enumerate(geom):
        fields = lines[k+1+idx].split()
        if (len(fields) != 2+3*len(freqs) or fields[0] != str(idx+1)
                or _symbol(fields[1]) != atom[0]):
            return []
        for j, f in enumerate(freqs):
            if f is None or f >= 0:
                continue
            triple = [_num(n) for n in fields[2+j*3:5+j*3]]
            if None in triple:
                return []
            by_mode[j].append(triple)
    return [dict(frequency=f, vectors=by_mode[j]) for j, f in enumerate(freqs)
            if by_mode[j] and any(any(row) for row in by_mode[j])]


def _orca_modes(lines, i, freqmap, geom):
    """Match modes by header label, accepting component rows starting at 0 or 1."""
    if not geom or not freqmap:
        return []
    targets = {k: v for k, v in freqmap.items() if v < 0}
    out = []
    n = 3*len(geom)
    for k in range(i+1, len(lines)):
        line = lines[k].strip()
        if (not targets or len(out) >= 20 or line.upper().startswith((
                'IR SPECTRUM', 'RAMAN SPECTRUM', 'VIBRATIONAL FREQUENCIES',
                'NORMAL MODES', 'CARTESIAN COORDINATES'))):
            break
        cols = line.split()
        if not cols or not all(t.isascii() and t.isdigit() and len(t) <= 7 for t in cols):
            continue
        begin = k+1
        if begin+n > len(lines):
            break
        # ORCA UseSym prints one irreducible representation per column.
        # Skip only a complete label row. Never skip damaged vector rows.
        labels = lines[begin].split()
        if len(labels) == len(cols) and all(_IRREP.fullmatch(v) for v in labels):
            begin += 1
            if begin+n > len(lines):
                break
        first = lines[begin].split(None, 1)
        if not first or first[0] not in ('0', '1'):
            continue
        base = int(first[0])
        for j, key in enumerate(cols):
            key = int(key)
            if key not in targets:
                continue
            vectors = []
            for r in range(n):
                row = lines[begin+r].split()
                if len(row) != len(cols)+1 or row[0] != str(base+r):
                    break
                x = _num(row[1+j])
                if x is None:
                    break
                vectors.append(x)
            if len(vectors) == n and any(vectors):
                out.append(dict(frequency=targets.pop(key),
                                vectors=[vectors[m:m+3] for m in range(0, n, 3)]))
    return out


def _oscillates(energies):
    """Flag persistent reversals as a hint, never as proof of failure."""
    if len(energies) < 8:
        return False
    window = energies[-8:]
    diffs = [b-a for a, b in zip(window, window[1:])]
    turns = sum(a*b < 0 for a, b in zip(diffs, diffs[1:]))
    return (turns >= 5 and max(window)-min(window) >= 1e-5
            and sum(abs(v) for v in diffs[-3:]) >= .5*sum(abs(v) for v in diffs[:3]))


def analyze(text):
    if not isinstance(text, str):
        raise ValueError('无法读取日志文本。')
    lines = text.splitlines()
    energies, series, geom, freqs, modes = [], [], [], [], []
    status, program, route = 'unknown', '', ''
    step = maxstep = None
    result = dict(zpe=None, zpeTotal=None, thermal=None, enthalpy=None, gibbs=None)
    method, energy = '', None
    current = {}
    diagnosis_start = 0
    orca_freq = {}
    internal_freq = freeze_steps = False
    orca_keywords = ''
    freq_started = False
    kind = ''
    for i, raw in enumerate(lines):
        s = raw.strip()
        if not s:
            continue
        # Coordinates and displacements were consumed with their section headers.
        if (s[0].isdigit() or s[0] in '.-+') and _NUMERIC_LINE.match(s):
            continue
        low = s.lower()
        if _TERM.search(s):
            status = 'normal'
            diagnosis_start = i+1
            program = 'Gaussian' if 'gaussian' in low else 'ORCA'
            continue
        if _ERROR.search(s):
            status = 'error'
            if 'lnk1e' in low:
                program = 'Gaussian'
            elif 'orca' in low:
                program = 'ORCA'
            continue
        if low.startswith('entering gaussian system') or re.match(r'^\*\s*o\s+r\s+c\s+a\s*\*', low):
            # A restarted job may append to an interrupted run with no termination marker.
            diagnosis_start = i+1
            energies, series, geom, freqs, modes = [], [], [], [], []
            orca_freq, freq_started, current = {}, False, {}
            energy, step, maxstep = None, None, None
            method, kind, route = '', '', ''
            internal_freq = freeze_steps = False
            orca_keywords = ''
            result = dict.fromkeys(result)
            program = 'Gaussian' if 'gaussian' in low else 'ORCA'
            status = 'running'
        if low.startswith(('link1:', '--link1--')):
            diagnosis_start = i+1
            freeze_steps = False
            internal_freq = bool(step is not None and re.match(
                r'link1:\s*proceeding to internal job step number\s+2\b', low)
                and re.search(r'\bopt(?:imize)?\b', route, re.I) and re.search(r'\bfreq\b', route, re.I))
        if s[0] == '#' and program != 'ORCA' and not orca_keywords and _GAUSSIAN_ROUTE.match(s):
            new = gaussian_route(lines, i)[:320]
            if not new:
                continue
            route = new
            # Generated Freq can run a short Berny check (1/2). It is not
            # an additional geometry optimization or a restart.
            freeze_steps = internal_freq and generated_freq(route)
            internal_freq = False
            if status == 'normal':
                status = 'running'
        # Gaussian's internal-coordinate tables are framed by exclamation marks.
        if s[0] in '|!' and program != 'Gaussian' and not s.endswith('!'):
            orca_route = _ORCA_ROUTE.match(s)
            if orca_route:
                word = orca_route[1].split('#', 1)[0].strip()
                if word and len(orca_keywords) < 320:
                    orca_keywords = (orca_keywords+' '+word[1:].strip() if orca_keywords else word)[:320]
                    route = orca_keywords
        if low.startswith(('standard orientation:', 'input orientation:', 'z-matrix orientation:',
                           'cartesian coordinates (angstroem)', 'cartesian coordinates (angstrom)')):
            is_orca = low.startswith('cartesian')
            atoms = _geometry(lines, i, is_orca)
            if atoms:
                if geom != atoms and freqs:
                    # Avoid applying old displacements to a new Cartesian basis.
                    modes = []
                geom = atoms
                program = 'ORCA' if is_orca else 'Gaussian'
                status = 'running'
            continue
        m = _ENERGY.match(s)
        if m:
            v = _num(m[3])
            if v is not None:
                status = 'running'
                program = 'Gaussian' if m[1] else 'ORCA'
                method = (m[1] or 'FINAL SINGLE POINT ENERGY').strip()[:90]
                kind = 'SCF' if m[1] else 'ORCA'
                energy = v
                energies.append(v)
            continue
        if 'mp2' in low or 'ccsd(t)' in low or 'e(corr)' in low:
            high = _HIGH_ENERGY.search(s)
            if high and _num(high[2]) is not None:
                energy, method = _num(high[2]), high[1]
        m = _STEP.search(s)
        if m and not freeze_steps:
            step = int(m[1])
            if m[2]:
                maxstep = int(m[2])
            status = 'running'
        m = _CONV.match(s)
        if m and not freeze_steps:
            index = (2 if m[2].lower() in ('step', 'displacement') else 0)+(m[1].lower() == 'rms')
            if index in current or not current:
                current = {}
                series.append([None]*4)
            pair = [_num(m[3]), _num(m[4]), m[5].upper() == 'YES']
            current[index] = True
            series[-1][index] = pair
            if len(current) == 4:
                current = {}
            status = 'running'
            continue
        if low.startswith(('harmonic frequencies (cm', 'vibrational frequencies')):
            if freq_started:
                freqs, modes, orca_freq = [], [], {}
                result = dict.fromkeys(result)
            freq_started = True
        m = _FREQ.match(s)
        if m:
            values = [_num(v) for v in m[1].split()[:5]]
            freqs.extend(v for v in values if v is not None)
            if len(modes) < 20:
                modes.extend(_gaussian_modes(lines, i, values, geom))
            program, status, freq_started = 'Gaussian', 'running', True
            continue
        m = _ORCA_FREQ.match(s)
        if m:
            f = _num(m[2])
            if f is not None:
                freqs.append(f)
                orca_freq[int(m[1])] = f
                program, status, freq_started = 'ORCA', 'running', True
            continue
        if low == 'normal modes' and orca_freq:
            modes = _orca_modes(lines, i, orca_freq, geom)
        if low.startswith(_THERMO_HEAD):
            clean = ' '.join(low.split())
            for field, prefix in _THERMO:
                if not clean.startswith(prefix):
                    continue
                val = re.sub(r'^\s*(?:\.{2,}|:|=)?\s*', '', clean[len(prefix):])
                m = re.match('(' + _FLOAT + r')(?=\s|$)', val)
                if m and ('eh' in val or '=' in prefix):
                    result[field] = _num(m[1])
                    if status == 'unknown':
                        status = 'running'
                break
    # The caller already bounds log size. Search the whole available run, not just its footer.
    diagnostic = _diagnose(lines, diagnosis_start) if status == 'error' else ''
    oscillating = _oscillates(energies)
    if status == 'running' and oscillating:
        diagnostic = '近期能量多次反向变化，建议核对结构和优化收敛曲线。'
    imaginary = [f for f in freqs if f < 0]
    result.update(status=status, program=program, energy=energy, energyKind=method, route=route,
                  steps=step if step is not None else len(series), maxSteps=maxstep,
                  diagnosis=diagnostic, oscillating=oscillating, hasFreq=bool(freqs),
                  imaginary=imaginary, frequencies=freqs, coordinates=geom,
                  modes=modes[:20], energies=energies, seriesKind=kind, convergence=series)
    return result


def demo_log(name, status='running'):
    """A synthetic, portable log for offline demonstrations, no remote input needed."""
    is_ts = 'ts' in name.lower() or 'irc' in name.lower()
    lines = ['[ChemQueue 模拟数据，仅演示日志解析]', ' Entering Gaussian System',
             ' #p b3lyp/6-31g(d) %s freq' % ('opt=(ts,calcfc)' if is_ts else 'opt'),
             ' ------------------------------------------------------',
             ' Charge = 0 Multiplicity = 1']
    steps = 23 if status == 'normal' else 18
    for k in range(1, steps+1):
        energy = -115.5 + .053*math.exp(-.245*k)*(1+.22*math.sin(1.43*k))
        lines += [' SCF Done:  E(RB3LYP) =  %.10f A.U. after 11 cycles' % energy,
                  ' Step number %d out of a maximum of 96' % k,
                  ' Item                Value     Threshold  Converged?']
        for j, (label, limit) in enumerate(zip(
                ('Maximum Force', 'RMS Force', 'Maximum Displacement', 'RMS Displacement'),
                (.000450, .000300, .001800, .001200))):
            val = limit * (26, 14, 39, 21)[j]*math.exp(-.174*k)*(1+.22*math.sin(k*1.7+j))
            lines.append(' %-22s %10.6f  %10.6f  %s' % (label, val, limit, 'YES' if val < limit else 'NO'))
    atoms = [(6, -.650, .000, .000), (8, .715, .052, .000),
             (1, -1.035, .505, .871), (1, -1.021, .526, -.891),
             (1, -.986, -1.036, .001), (1, 1.053, .948, .176)]
    lines += [' Standard orientation:', ' -----------------------------',
              ' Center Atomic Atomic Coordinates (Angstroms)', ' Number Number Type X Y Z',
              ' -----------------------------']
    for k, atom in enumerate(atoms, 1):
        lines.append(' %3d %3d 0 %10.6f %10.6f %10.6f' % ((k,)+atom))
    lines.append(' -----------------------------')
    if status == 'normal' or is_ts:
        lines += [' Harmonic frequencies (cm**-1), IR intensities (KM/Mole)',
                  ' Frequencies -- %s  330.0  600.0' % ('-450.0' if is_ts else '120.0'),
                  ' Red. masses -- 1.00 1.00 1.00',
                  ' Atom AN      X Y Z     X Y Z     X Y Z']
        for k, atom in enumerate(atoms, 1):
            dx, dy, dz = [(-.08, 0, 0), (.07, -.12, 0), (0, .01, -.04),
                          (-.02, 0, 0), (.08, .03, .02), (-.91, .22, .03)][k-1]
            lines.append(' %d %d %.3f %.3f %.3f 0.00 0.10 0.00 0.00 0.00 0.20' %
                         (k, atom[0], dx, dy, dz))
        lines += [' Frequencies -- 760.0 930.0 1020.0',
                  ' Frequencies -- 1350.0 1430.0 1510.0',
                  ' Frequencies -- 2940.0 3050.0 3580.0']
    if status == 'normal':
        lines += [' Zero-point correction= 0.052413 (Hartree/Particle)',
                  ' Sum of electronic and zero-point Energies= %.8f' % (energy+.052413),
                  ' Sum of electronic and thermal Enthalpies= %.8f' % (energy+.05872),
                  ' Sum of electronic and thermal Free Energies= %.8f' % (energy+.03168),
                  ' Normal termination of Gaussian 16.']
    elif status == 'error':
        lines += [' Convergence failure -- run terminated.', ' Error termination via Lnk1e in l502.exe.']
    return '\n'.join(lines)+'\n'
