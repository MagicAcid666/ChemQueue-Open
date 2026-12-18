"""Small, conservative quality hints for ChemQueue's local log summaries."""
import hashlib
import json
import math
import re
import threading

import chem


# Subset of chem.js radii in angstrom. Skip unsupported elements instead of
# guessing a radius. The signature contains neither coordinates nor raw logs.
_RADII = dict(H=.31, B=.84, C=.76, N=.71, O=.66, F=.57, Al=1.21, Si=1.11,
              P=1.07, S=1.05, Cl=1.02, Se=1.20, Br=1.20, I=1.39)
_START = re.compile(r'^[ \t]*(?:Entering Gaussian System|\*\s*o\s+r\s+c\s+a\s*\*)', re.I | re.M)
_STEP = re.compile(r'^[ \t]*(?:Link1:|--Link1--|\$new_job\b)', re.I | re.M)
_ROUTE = chem._GAUSSIAN_ROUTE  # single-line candidate used by the diagnostics probe
_ORCA_OPTION = re.compile(r'^[ \t]*(?:\|[ \t]*\d+[ \t]*>[ \t]*)?'
                          r'(%(?:basis|method|cpcm)|\$new_job)\b', re.I | re.M)
_COMPOSITE = re.compile(r'(?:hf|pbeh|b97|r2scan)-3c', re.I)
_ORCA_METHOD = re.compile(r'(?:ro|[ur])?(?:hf|b3lyp(?:/g)?|pbe0?|hf-3c|pbeh-3c|b97-3c|bp86|'
                          r'm06-2x|tpss|r2scan-3c|[wω]b97\S*|mp2|(?:dlpno-)?ccsd(?:\(t\))?)', re.I)
_ORCA_BASIS = re.compile(r'(?:(?:ma-)?def2-(?:\w+|sv\(p\))|(?:aug-)?cc-p\w+|'
                         r'sv(?:\(p\)|p)?|[tq]zvp{1,2}|[36]-\d+[-+\w*(),]+)', re.I)
_GEOM = re.compile(r'^[ \t]*(?:standard orientation:|input orientation:|z-matrix orientation:|'
                   r'cartesian coordinates \(angstro?e?m\))', re.I | re.M)
_OPT_STOP = re.compile(r'^[ \t]*(?:Optimization stopped\b|(?:\*+[ \t]*)?(?:THE )?'
                       r'OPTIMIZATION (?:DID NOT|HAS NOT) CONVERGE(?:D)?\b)', re.I | re.M)
_GAUSSIAN_ROW = re.compile(r'^[ \t]*Frequencies[ \t]+--(?!-)(.*)$', re.I | re.M)
_SCF_LABEL = re.compile(r'^[ \t]*SCF Done:[ \t]*([^\r\n=]+?)[ \t]*=', re.I | re.M)
_NORMAL_END = re.compile(r'^[ \t]*Normal termination of Gaussian', re.I | re.M)
_ORCA_ROW = re.compile(r'^[ \t]*(\d{1,6})[ \t]*:[ \t]*\S+[ \t]*cm(?:\*\*|\^)?-1\b', re.I | re.M)
_GATE = threading.Lock()


def _distance(a, b):
    return math.sqrt(sum((a[k]-b[k])**2 for k in (1, 2, 3)))


def _linear(atoms):
    """Collinearity at printed precision, only for a mode-count cross-check."""
    a = atoms[0]
    b = max(atoms[1:], key=lambda p: _distance(a, p))
    length = _distance(a, b)
    if length <= .35:
        return False
    axis = [(b[k]-a[k])/length for k in (1, 2, 3)]
    for p in atoms[1:]:
        v = [p[k]-a[k] for k in (1, 2, 3)]
        dot = sum(x*y for x, y in zip(axis, v))
        if sum((x-dot*y)**2 for x, y in zip(v, axis)) > 1e-8:
            return False
    return True


def _geometry(text, atoms, q):
    """Compare the first and last tables by atom index in a single run."""
    if not 2 <= len(atoms) <= 200 or any(a[0] == 'X' for a in atoms):
        q['geometryNote'] = '需 2–200 个已识别原子的完整坐标'
        return
    first = last = None
    for marker in _GEOM.finditer(text):
        first, last = first or marker, marker
    if first is None:
        q['geometryNote'] = '缺少坐标表'
        return

    def table(marker):
        # The parser accepts both Gaussian orientations and ORCA angstroms.
        orca = marker.group().strip().lower().startswith('cartesian')
        lines = text[marker.start():marker.start()+65536].splitlines()
        result = chem._geometry(lines, 0, orca)
        if result and not orca:
            ids = [row.split()[0] for row in lines[:len(result)+7]
                   if re.match(r'^\s*\d+\s+[-+]?\d+\s+', row)]
            if ids[:len(result)] != [str(i+1) for i in range(len(result))]:
                return []
        return result

    if table(last) != atoms:
        q['geometryNote'] = '末张坐标表不完整'
        return
    start = table(first) if first != last else None
    if not start:
        q['geometryNote'] = '缺少独立的初始坐标表'
    elif [a[0] for a in start] != [a[0] for a in atoms]:
        q['geometryNote'] = '首末元素顺序或原子数不同'
    elif not all(a[0] in _RADII for a in atoms):
        q['geometryNote'] = '含暂不支持判断连接的元素'
    distances, changes = [], []
    for i, a in enumerate(atoms):
        for j in range(i):
            b = atoms[j]
            end = _distance(a, b)
            if end <= .35:
                q['geometryNote'] = '存在重叠或过近原子'
                return
            # Element-resolved unordered distances are invariant to translation,
            # rotation and atom numbering. Mirror images may also match.
            distances.append((min(a[0], b[0]), max(a[0], b[0]), round(end*20)))
            if 'geometryNote' in q:
                continue
            begin = _distance(start[i], start[j])
            r = _RADII[a[0]] + _RADII[b[0]]
            if begin <= .35:
                q['geometryNote'] = '初始结构存在过近原子'
            elif min(begin, end) <= 1.18*r and max(begin, end) >= 1.38*r and abs(begin-end) >= .30:
                changes.append('%s%d–%s%d  %.2f → %.2f Å' % (b[0], j+1, a[0], i+1, begin, end))
    q['shape'] = hashlib.sha256(repr(sorted(distances)).encode('ascii')).hexdigest()
    if 'geometryNote' not in q:
        q.update(changes=changes[:6], changeCount=len(changes))


def _target(route):
    if re.search(r'\b(?:irc|scan|neb|saddle)\b', route, re.I):
        return ''
    if re.search(r'\boptts\b|\bopt\s*(?:=\s*)?(?:\([^)]*\b|)(?:ts|qst[23])\b', route, re.I):
        return 'ts'
    if re.search(r'\b(?:opt|tightopt|verytightopt|looseopt)\b', route, re.I):
        return 'min'
    return ''


def intrinsic_dispersion(method):
    value = re.sub(r'^(?:ro|r|u)(?=[wω]|hf-3c|pbeh-3c|b97-3c|r2scan-3c)', '', method, flags=re.I)
    m = re.fullmatch(r'[wω]b97x-?d([34]?)', value, re.I)
    if m:
        return 'ωB97X-D' + m[1] + ' 方法内含色散'
    return value + ' 方法内含色散' if _COMPOSITE.fullmatch(value) else ''


def _route(text, report, q):
    route = report.get('route') or ''
    step = _STEP.search(text)
    if not step:
        if report['program'] == 'Gaussian':
            routes = chem.gaussian_routes(text)
            if next(routes, None) and next(routes, None):
                q['mixed'] = True
        return route
    # Gaussian may implement an explicit Opt Freq request via an automatic
    # second step. Require the inherited geometry and generated route markers.
    if (report['program'] == 'Gaussian' and not _STEP.search(text, step.end())
            and re.match(r'\s*Proceeding to internal job step number\s+2\b',
                         text[step.end():step.end()+100], re.I)
            and chem.generated_freq(route)):
        first = chem.gaussian_routes(text, 0, step.start())
        second = chem.gaussian_routes(text, step.end())
        original = next(first, '')[:320]
        if (original and not next(first, None) and next(second, None) and not next(second, None)):
            if _target(original) and re.search(r'\bfreq\b', original, re.I):
                q['optRoute'] = original
                return original
    q['mixed'] = True
    return route


def _conditions(text, report, q):
    route = _route(text, report, q)
    gaussian = report.get('program') == 'Gaussian'
    q['target'] = _target(route)
    if gaussian:
        level = re.search(r'(?:^|\s)(?!iop\b)([\w()+,.*-]+)\s*/\s*([^\s/=]+)(?=\s|$)', route, re.I)
        if level:
            q['method'], q['basis'] = level.groups()
        elif re.fullmatch(r'E\([\w()+-]+\)', report.get('energyKind') or ''):
            q['method'] = report['energyKind'][2:-1]
        solvent = re.search(r'\bscrf(?:\s*=\s*(?:\([^)]*\)|\S+)|\s*\([^)]*\))', route, re.I)
        if solvent:
            q['solvent'] = solvent.group()
        elif route and len(route) < 320 and not re.search(r'\bscrf\b', route, re.I):
            q['solvent'] = '关键词未见 SCRF'
        dispersion = re.search(r'\b(?:EmpiricalDispersion|EmpDisp)\s*=\s*(\S+)', route, re.I)
        if dispersion:
            q['dispersion'] = dispersion[1]
        fields = [('charge', r'Charge\s*=\s*([-+]?\d{1,4})\b'),
                  ('multiplicity', r'Multiplicity\s*=\s*(\d{1,4})\b')]
    else:
        options = {m[1].lower() for m in _ORCA_OPTION.finditer(text)}
        if '$new_job' in options:
            q['mixed'] = True
        if options:
            q['orcaOptions'] = sorted(options)
        for word in route.lstrip('!').split():
            if _ORCA_METHOD.fullmatch(word):
                key = 'method'
            elif _ORCA_BASIS.fullmatch(word):
                key = 'basis'
            elif re.fullmatch(r'(?:cpcm|smd|cosmo)\(\S+\)', word, re.I):
                key = 'solvent'
            elif re.fullmatch(r'D[234]\w*', word, re.I):
                key = 'dispersion'
            else:
                continue
            if key in q and q[key].casefold() != word.casefold():
                q['mixed'] = True
            q[key] = word
        # Do not substitute the ordinary parent method's basis. Composite
        # methods carry their own prescription unless the input overrides it.
        if _COMPOSITE.fullmatch(q.get('method', '')) and '%basis' not in options:
            q.setdefault('basis', q['method'] + ' 内置基组')
        fields = [('charge', r'Total Charge\s*(?:Charge)?[ .:=\t]+([-+]?\d{1,4})\b'),
                  ('multiplicity', r'Multiplicity\s*(?:Mult)?[ .:=\t]+(\d{1,4})\b')]
    intrinsic = intrinsic_dispersion(q.get('method', ''))
    if intrinsic:
        q.setdefault('dispersion', intrinsic)
    number = '(' + chem._FLOAT + ')'
    fields.extend([('temperature', r'Temperature[ .:=\t]+' + number + r'\s*K(?:elvin)?\b'),
                   ('pressure', r'Pressure[ .:=\t]+' + number + r'\s*(?:atm|atmospheres?)\b')])
    for name, pattern in fields:
        values = [chem._num(m[1]) for m in re.finditer(pattern, text, re.I)]
        if values and values[-1] is not None:
            q[name] = values[-1]
            if len(set(values)) > 1:
                q['mixed'] = True
                if name == 'temperature':
                    q['multipleTemperatures'] = True
    spin = r'(?:S\*\*2 before annihilation\s*|<S(?:\*\*|\^)?2>\s*[:=]\s*)' + number
    for m in re.finditer(spin + r'(?:\s*,\s*after\s*' + number + ')?', text, re.I):
        prefix = text[max(0, m.start()-80):m.start()].rsplit('\n', 1)[-1]
        if re.search(r'\b(?:ideal|theoretical|deviation|target|exact|expected)\b', prefix, re.I):
            continue
        q['spin'] = chem._num(m[1])
        q['spinAfter'] = chem._num(m[2]) if m[2] else None
    for m in re.finditer(r'standard[ -]state\s*[:=]?\s*(\d+(?:\.\d+)?\s*(?:atm|mol/l|M|bar))\b', text, re.I):
        q['standard'] = m[1]
    if report.get('gibbs') is not None and report.get('hasFreq') and not q.get('mixed'):
        q['thermal'] = 'Gaussian · 电子能与热校正之和' if gaussian else 'ORCA · Final Gibbs free energy'


def _mode_issue(text, report):
    """Verify rows before the summary discards the raw frequencies and indices."""
    values = report['frequencies']
    count = 0
    if report['program'] == 'Gaussian':
        if 0 in values:
            return 'Gaussian 振动频率表含零频'
        # Match chem.analyze: it resets the modes at each new harmonic table.
        start = 0
        for header in chem._HARMONIC.finditer(text):
            start = header.end()
        # chem.analyze skips unparseable entries. A damaged table may still
        # have exactly the expected number of remaining numeric values.
        for row in _GAUSSIAN_ROW.finditer(text, start):
            fields = row[1].split()
            if not fields or any(chem._num(v) is None for v in fields):
                return 'Gaussian 振动频率表含无法识别的数值'
            count += len(fields)
    else:
        # ORCA includes projected translations and rotations, often zero.
        for row in _ORCA_ROW.finditer(text):
            if int(row[1]) != count:
                return 'ORCA 振动模式编号重复或不连续'
            count += 1
    return '' if count == len(values) else '频率表与解析结果不一致'


def _linked_tables(text, first, second, step):
    """Each of two automatic analyses must have its own matching SCF."""
    cut = step.start()
    if not first.start() < cut < second.start():
        return False
    ends = _NORMAL_END.finditer(text, 0, cut)
    end = next(ends, None)
    if not end or end.start() < first.end() or next(ends, None):
        return False
    label = None
    for begin, limit, head in ((0, cut, first), (cut, len(text), second)):
        found = False
        for m in _SCF_LABEL.finditer(text, begin, limit):
            if m.start() > head.start() or (label and label != m[1].casefold()):
                return False
            found = True
            label = m[1].casefold()
        if not found:
            return False
    return True


def extract(text, report):
    """Only use complete, final runs. Sparse polling snippets are never proof."""
    q = dict(v=1)
    if report.get('clipped') or not report.get('program') or report.get('status') not in ('normal','error'):
        return q
    start = 0
    for m in _START.finditer(text):
        start = m.start()
    text = text[start:]
    _conditions(text, report, q)
    if report['program'] == 'Gaussian':
        heads = chem._HARMONIC.finditer(text)
        first, second = next(heads, None), next(heads, None)
        if second:
            step = _STEP.search(text)
            if (q.get('optRoute') and step and not next(heads, None)
                    and _linked_tables(text, first, second, step)):
                q['linkedTables'] = True
            else:
                # An unassigned earlier frequency table is still ambiguous.
                q['mixed'] = True
    q['optimizationStopped'] = bool(_OPT_STOP.search(text))
    atoms = report.get('coordinates') or []
    n = len(atoms)
    q['modes'] = len(report.get('frequencies') or [])
    q['atoms'] = n
    if n >= 2:
        q['expectedModes'] = 3*n if report['program'] == 'ORCA' else 3*n-(5 if _linear(atoms) else 6)
        q['modeCountOK'] = q['modes'] == q['expectedModes']
        if q['modeCountOK']:
            q['modeIssue'] = _mode_issue(text, report)
            if q['modeIssue']:
                q['modeCountOK'] = False
    if report.get('status') == 'normal' and not q.get('mixed'):
        _geometry(text, atoms, q)
        try:
            import matrix_evidence
            matrix_evidence.enrich(q, text, report)
        except (ValueError, IndexError, OverflowError):
            # An unreadable optional trajectory must not discard the other checks.
            pass
    return q


def _checked_job(services, body):
    job = services.job_record(body)
    prev = job['report']
    path = body.get('path')
    if prev.get('sourceConflict'):
        raise ValueError('日志已被替换，请在远程文件中核对来源。')
    if job['active'] or not path or path != (prev.get('path') or job.get('batchLog')):
        raise ValueError('作业仍在队列中或日志路径已变，请刷新后核实。')
    if job.get('batchLog') and path != job['batchLog']:
        raise ValueError('结果路径与提交时指定的计算日志不一致。')
    if not services.app.demo and (not prev.get('mtime') or prev.get('size') is None):
        raise ValueError('原记录缺少日志大小或修改时间，请先在作业详情中核对文件。')
    # A filter on the client may hide older jobs sharing this same path.
    rows = services.ledger.db.execute(
        'SELECT job,report FROM tasks WHERE u=? AND id!=? AND (instr(report,?) OR instr(job,?))',
        (job['user'], job['id'], json.dumps(path), json.dumps(path)))
    if any(path in (json.loads(r[0]).get('batchLog'), json.loads(r[1]).get('path')) for r in rows):
        raise ValueError('多条记录共用该日志，无法唯一确定来源。')
    return job


def handle(services, body):
    """Refresh one confirmed, completed job. Only the local summary is written."""
    import state
    if not _GATE.acquire(False):
        raise ValueError('已有质检正在读取日志，请稍后重试。')
    try:
        db = services.ledger
        with db.lock:
            job = _checked_job(services, body)
        user, path = job['user'], body['path']
        if services.app.demo:
            from engine import demo_read
            record = demo_read(path)
        else:
            before = job['report']
            record = services.app.accounts[user].call('analysis', {'path': path})
            if (record.get('path') != path or record.get('size') != before['size']
                    or (before.get('stamp') and record.get('stamp') != before['stamp'])
                    or record.get('mtime') != before['mtime']
                    or (job.get('started') and record['mtime']+180 < job['started'])):
                raise ValueError('日志与历史记录不一致，保留原摘要。')
            # Verify file metadata again after the bounded read.
            files = services.job_files(job)['files']
            if not any(f.get('kind') == 'log' and f.get('path') == path
                       and f.get('stamp') == record.get('stamp')
                       and f.get('size') == record['size'] and f.get('mtime') == record['mtime']
                       for f in files):
                raise ValueError('读取期间日志发生变化，保留原摘要。')
        result = state.analyze(record)
        if (result.get('status') not in ('normal', 'error') or
                (job['flag'] in ('normal', 'error') and job['flag'] != result['status'])):
            raise ValueError('日志未确认结束或与原状态不一致，保留原摘要。')
        if not result.get('quality'):
            raise ValueError('无法提取质检信息，保留原摘要。')
        with db.lock:
            again = _checked_job(services, body)
            if again['report'] != job['report'] or again['flag'] != job['flag']:
                raise ValueError('作业摘要已更新，请刷新后再试。')
            db.remember(user, path, result, job)
        return dict(user=user, id=job['id'], runKey=job.get('runKey', ''), report=state.brief(result))
    finally:
        _GATE.release()
