"""Read-only, unit-aware energy imports for reaction profiles.

All numeric energies are totals in Eh. Never combine a single point with an
earlier frequency correction, or infer a solution standard from SCRF/CPCM.
"""
import math
import re

import chem
import quality
import state
import transition
import vibration


_STANDARD = re.compile(r'standard[ -]state\s*[:=]?\s*(\d+(?:\.\d+)?\s*(?:atm|mol/l|M|bar))\b', re.I)
_LEVEL = re.compile(r'(?:^|\s)(?!iop\b)([\w()+,.*-]+)\s*/\s*([^\s/=]+)(?=\s|$)', re.I)
_RECORD = re.compile(
    r'^[ \t]*(SCF Done:|FINAL SINGLE POINT ENERGY|Thermal correction to (?:Gibbs Free Energy|Enthalpy)\s*='
    r'|Sum of electronic and thermal (?:Free Energies|Enthalpies)\s*='
    r'|Electronic energy[ \t]+\.{2,}'
    r'|Total Enthalpy\b|Final Gibbs free energy\b|Harmonic frequencies \(cm|VIBRATIONAL FREQUENCIES'
    r'|Normal termination of Gaussian|\**[ \t]*ORCA TERMINATED NORMALLY)(.*)$', re.I | re.M)
_EH = r'(?:Eh|Hartrees?|A\.?U\.?)'
_BAD_GEOMETRY = {'末张坐标表不完整', '首末元素顺序或原子数不同', '存在重叠或过近原子'}
_PRINTED_BASIS = re.compile(r'^[ \t]*Standard basis:[ \t]*(\S+)(.*)$', re.I | re.M)


def _number(value):
    if type(value) in (float, int) and abs(value) < 1e50 and math.isfinite(value):
        return value


def _integer(value):
    n = _number(value)
    if n is not None and int(n) == n:
        return int(n)


def _standard(label):
    # Pressure in a log is a separate observable, not proof of standard state.
    match = re.fullmatch(r'1(?:\.0+)?\s*((?i:atm|mol/l)|M)', label.strip())
    if match:
        return 'atm' if match[1].lower() == 'atm' else 'M'
    return ''


def _same_level(report):
    old, new = (_LEVEL.search(route) for route in (report['quality']['optRoute'], report.get('route') or ''))
    if not old or not new:
        return None
    method, basis = (s.casefold() for s in old.groups())
    generated, next_basis = (s.casefold() for s in new.groups())
    # Gaussian expands an implicit reference in its generated route. Accept
    # only an R/U/RO prefix attested by the actual SCF label.
    expanded = (generated in ('r'+method, 'u'+method, 'ro'+method)
                and (report.get('energyKind') or '').casefold() == 'e(' + generated + ')')
    return basis == next_basis and (method == generated or expanded)


def _full_conditions(text,report,q):
    """Recover wrapped keywords and verify Gaussian's expanded internal route."""
    linked=bool(q.get('optRoute'))
    routes=vibration.routes(text)
    first=next(routes,'')
    last=next(routes,'') if linked else first
    if not first or not last or next(routes,None) or max(len(first),len(last))>=320:
        return
    if not linked and first==report.get('route'):
        return
    report['route']=last
    # Use the requested solvent and dispersion, not inherited SCRF=Check.
    fields={}
    quality._conditions('',dict(report,route=first),fields)
    for key in ('method','basis','solvent','dispersion'):
        q.pop(key,None)
        if key in fields:
            q[key]=fields[key]
    if not linked:
        return
    q['optRoute']=first
    if _same_level(report) is True:
        return
    generated=_LEVEL.search(last)
    if not generated:
        return
    method,basis=(s.casefold() for s in generated.groups())
    if (report.get('energyKind') or '').casefold()!='e('+method+')':
        return
    # Only accept alternative input spellings if *both* steps independently
    # print the same standard basis, including the angular convention.
    split=quality._STEP.search(text).start()
    printed=set()
    sides=set()
    for m in _PRINTED_BASIS.finditer(text):
        printed.add((m[1].casefold(),m[2].strip().casefold()))
        sides.add(m.start()<split)
    if len(sides)!=2 or len(printed)!=1 or next(iter(printed))[0]!=basis:
        return
    original=_LEVEL.search(first)
    if original:
        requested,b=(s.casefold() for s in original.groups())
        # A Pople star basis is expanded by Gaussian, e.g. 6-31G* → 6-31G(d).
        pople=re.fullmatch(r'(6-31(?:1)?\+{0,2}g)(\*{1,2})',b)
        if not pople or basis!=pople[1]+('(d)' if pople[2]=='*' else '(d,p)'):
            return
    else:
        tokens=first.casefold().split()
        options=[x for x in tokens if x and method in (x,'r'+x,'u'+x,'ro'+x)]
        if basis not in tokens or len(options)!=1:
            return
        requested=options[0]
    if method in (requested,'r'+requested,'u'+requested,'ro'+requested):
        q.update(method=requested,basis=generated[2],linkedLevel=True)


def _frequency_scale(report):
    """Read Gaussian's Scale once per echoed route, including Opt Freq."""
    q = report.get('quality') or {}
    values = set()
    for route in (q.get('optRoute') or '', report.get('route') or ''):
        if not re.search(r'\bscale\b', route, re.I):
            continue
        matches = vibration._SCALE.findall(route)
        if len(matches) != 1 or re.search(r'\bscale\b', vibration._SCALE.sub('',route), re.I):
            return None
        value = chem._num(matches[0])
        if value is None or value <= 0:
            return None
        values.add(value)
    if len(values) > 1:
        return None
    return next(iter(values), 1.)


def _source(name, report, full):
    q = report.get('quality') or {}
    program = report.get('program') or ''
    route = q.get('optRoute') or report.get('route') or ''
    errors, warnings = [], []
    if report.get('sourceConflict') or report.get('clipped'):
        errors.append('来源发生变化或日志已截断，请读取完整日志')
    if report.get('status') != 'normal' or program not in ('Gaussian', 'ORCA'):
        errors.append('未确认 Gaussian 或 ORCA 正常结束')
    if not q:
        errors.append('缺少质检数据，请读取完整日志')
    if q.get('multipleTemperatures'):
        errors.append('检测到多个温度，请单独导入目标温度的计算及对应热化学表')
    elif q.get('mixed'):
        errors.append('存在多步计算或条件变化，无法确认能量来自同一步')
    if q.get('optimizationStopped'):
        errors.append('日志明确提示优化未收敛，无法作为驻点使用')
    if q.get('geometryNote') in _BAD_GEOMETRY:
        errors.append(q['geometryNote'])
    if re.search(r'\b(?:irc|scan|neb|counterpoise|oniom|td|tda|cis|casscf)\b', route, re.I):
        errors.append('暂不支持路径扫描、激发态或多层等特殊计算')
    if not full:
        warnings.append('本机摘要未复核原始能量行与坐标，定稿请导入完整日志。')
    if not report.get('composition'):
        errors.append('缺少可识别的完整元素组成')

    src = dict(name=name, program=program, composition=report.get('composition') or '',
               energyKind=report.get('energyKind') or '', charge=_integer(q.get('charge')),
               multiplicity=_integer(q.get('multiplicity')), standard=_standard(q.get('standard') or ''),
               warnings=warnings)
    for key in ('energy', 'enthalpy', 'gibbs'):
        src[key] = _number(report.get(key))
    for key in ('temperature', 'pressure'):
        val = _number(q.get(key))
        src[key] = val if val is not None and val > 0 else None
    for key in ('method', 'basis', 'dispersion', 'solvent', 'thermal'):
        src[key] = q.get(key) or ''
    if src['energy'] is None or not src['energyKind']:
        errors.append('缺少可靠的电子能')
    if not route or len(route) >= 320:
        warnings.append('计算关键词缺失或过长，请核对方法、基组、溶剂和色散。')
        src['solvent'] = src['dispersion'] = ''
    else:
        if src['solvent'] == '关键词未见 SCRF':
            src['solvent'] = ''
        if not re.search(r'\b(?:scrf|cpcm|smd|cosmo|alpb|cpcmx|ddcosmo)\b', route, re.I):
            src['solvent'] = '未见显式溶剂'
        elif re.search(r'\b(?:read|check|generic)\b', src['solvent'], re.I):
            src['solvent'] = ''
        if not src['dispersion']:
            src['dispersion'] = quality.intrinsic_dispersion(src['method'])
            if not src['dispersion'] and not re.search(
                    r'\b(?:empiricaldispersion|empdisp|gd[234]\w*|d[234]\w*|dftd\w*)\b', route, re.I):
                src['dispersion'] = '未见显式色散'
    # Block custom ORCA overrides for cached summaries as well as full logs.
    options = q.get('orcaOptions') or []
    if '%basis' in options:
        src['basis'] = ''
        warnings.append('请核实 ORCA 自定义基组。')
    if '%cpcm' in options:
        src['solvent'] = ''
        warnings.append('请核实 ORCA 自定义溶剂设置。')
    if '%method' in options:
        src['method'] = src['dispersion'] = ''
        warnings.append('请核实 ORCA 自定义方法和色散设置。')
    if re.fullmatch(r'gen(?:ecp)?|chkbasis', src['basis'], re.I):
        src['basis'] = ''
        warnings.append('自定义或继承的基组需要另行核对。')
    if program == 'Gaussian':
        # The totals already include the requested scaling. Distinguish
        # differing conventions without applying the correction a second time.
        if src['thermal']:
            scale = _frequency_scale(report)
            if scale is None:
                src['thermal'] = ''
                warnings.append('频率缩放因子不明确或前后不一致，请核对热化学条件。')
            elif scale != 1:
                src['thermal'] += ' · Scale=' + str(scale)
        method = re.sub(r'^(?:ro|r|u)(?=mp|ccsd|qcisd)', '', src['method'].lower())
        kind = src['energyKind'].upper()
        # Options may share the same parentheses as T, e.g. CCSD(T,Full).
        # The intermediate E(Corr) omits triples even if it has converged.
        ccsd = re.fullmatch(r'ccsd(?:\(([^()]*)\))?', method)
        triples = ccsd and 't' in (ccsd[1] or '').split(',')
        if ((method.startswith('mp2') and not kind.endswith('MP2'))
                or (ccsd and kind != ('CCSD(T)' if triples else 'E(CORR)'))
                or re.match(r'(?:mp[34]|qcisd|cbs|g[234])', method)):
            errors.append('未核实所请求方法的相关总能量，不能用中间步骤代替')
    if program == 'ORCA' and src['energyKind'] != 'FINAL SINGLE POINT ENERGY':
        errors.append('未确认 ORCA 最终单点总能量')
    if q.get('optRoute'):
        same_level = q.get('linkedLevel') or _same_level(report)
        if same_level is False:
            errors.append('内部频率步骤的方法或基组与优化不同')
        elif same_level is None:
            src['method'] = src['basis'] = ''
            warnings.append('请核实内部频率步骤与优化所用的方法、基组。')
        if not full:
            warnings.append('内部频率步骤与优化结构尚未对齐核验。')
    missing = [label for key, label in (('method','方法'),('basis','基组'),('solvent','溶剂模型'),
                                       ('dispersion','色散修正')) if not src[key]]
    if missing:
        warnings.append('未核实' + '、'.join(missing) + '，完成核对后才能比较能量。')
    if q.get('linkedTables'):
        warnings.append('优化段也打印了频率，仅核对自动频率步骤的末张表。')
    imag = report.get('imaginary')
    valid = isinstance(imag, list) and all(_number(v) is not None and v < 0 for v in imag)
    src['imaginary'] = list(imag) if valid else []
    if q.get('modeIssue'):
        warnings.append(q['modeIssue'] + '，请复核原始输出。')
    elif q.get('modeCountOK') and 'modeIssue' not in q:
        warnings.append('旧摘要未核对频率表内容，请重新质检或导入完整日志。')
    src['freqOK'] = bool(valid and report.get('hasFreq') and q.get('modeCountOK')
                         and q.get('modeIssue') == '' and not errors)
    src['issue'] = '。'.join(errors)
    return src


def _finish(src):
    if src['issue']:
        src['freqOK'] = False
    elif not src['freqOK']:
        src['warnings'].append('未核实完整频率表，请核对驻点类型。')
    if src['gibbs'] is not None and not src['standard']:
        src['warnings'].append('原文未明确 1 atm 或 1 M 标准态，未按压力或溶剂推定。')
    if src['gibbs'] is None and src['enthalpy'] is None:
        if src['energy'] is not None:
            src['warnings'].append('未读取到可靠的热化学总量，仅有电子能可供核对。')
        src['thermal'] = ''
    return src


def from_report(name, report):
    """Import only the numerical and method fields of an existing local summary."""
    return _finish(_source(name, report, False))


def _check_link(text, report):
    """Recognize only the automatic Gaussian Opt Freq step identified by quality."""
    split = quality._STEP.search(text)
    previous = None
    for marker in quality._GEOM.finditer(text, 0, split.start()):
        previous = marker
    if previous is None or not quality._GEOM.search(text, split.end()):
        return '内部频率步骤缺少可比对的坐标'
    table = text[previous.start():min(split.start(), previous.start()+150000)]
    if not transition._same_geometry(chem._geometry(table.splitlines(), 0, False), report['coordinates']):
        return '内部频率与优化结构不一致，原子对齐偏差超过 0.02 Å 或顺序不同'
    return ''


def _check_totals(text, src, linked):
    """Validate printed totals and ensure no subsequent SCF displaced their E."""
    gaussian = src['program'] == 'Gaussian'
    ends = frequencies = 0
    totals, corrections = {}, {}
    scf_kind = None
    for row in _RECORD.finditer(text):
        label, value = row[1].lower(), row[2].strip()
        if 'termination' in label or 'terminated' in label:
            ends += 1
        elif label.startswith('electronic energy'):
            if frequencies and not gaussian:
                m = re.fullmatch('(' + chem._FLOAT + r')\s+Eh', value, re.I)
                e = chem._num(m[1]) if m else None
                if e is None or abs(e - src['energy']) > 3e-6:
                    return 'ORCA 热化学表中的电子能与最终单点能量不符'
        elif ends > int(linked):
            return '正常结束后又出现计算数据，请单独导入目标步骤'
        elif 'frequencies' in label:
            frequencies += 1
        elif label.startswith(('scf done:', 'final single point')):
            if gaussian and frequencies:
                return '频率表后又出现电子能，无法确认热校正来自同一步'
            if totals or gaussian != label.startswith('scf'):
                return '电子能与热化学数据或程序来源不一致'
            m = chem._ENERGY.match(row.group().strip())
            if not m or chem._num(m[3]) is None:
                return '电子能格式不完整'
            tail = m.string[m.end():].strip()
            if tail and not re.fullmatch(r'(?:' + _EH + r'\s*)?(?:after\s+\d+\s+cycles?.*)?', tail, re.I):
                return '电子能单位或收敛状态不明确'
            if scf_kind and scf_kind != m[1]:
                return '同一日志包含多种 SCF 能量类型'
            scf_kind = m[1]
        else:
            key = 'gibbs' if 'free energ' in label else 'enthalpy'
            correction = label.startswith('thermal correction')
            target = corrections if correction else totals
            unit = r'(?:\s*' + _EH + r')?' if gaussian else r'\s+' + _EH
            m = re.fullmatch(r'(?:\.{2,}|:|=)?\s*(' + chem._FLOAT + ')' + unit, value, re.I)
            number = chem._num(m[1]) if m else None
            if gaussian != label.endswith('=') or (key in target and target[key] != number):
                return '含不同程序或多组热化学数据'
            target[key] = number
    if not 1 <= ends <= 1 + int(linked) or frequencies > 1:
        return '检测到多次计算或多份频率表，请单独导入目标步骤'
    if gaussian and re.fullmatch(r'E(?:R|U|RO)?MP2|CCSD\(T\)|E\(CORR\)', src['energyKind'], re.I):
        # EUMP2 is often printed at the end of an E2 line, after the SCF.
        last = None
        for match in chem._HIGH_ENERGY.finditer(text):
            last = match
        if last is None or not re.match(r'[ \t]*(?:' + _EH + r'[ \t]*)?(?:\n|$)', text[last.end():last.end()+48], re.I):
            return '相关总能量的单位无法确认'
    for key in ('gibbs', 'enthalpy'):
        if key not in totals and src[key] is None:
            continue
        total = totals.get(key)
        if total is None or total != src[key]:
            src[key] = None
            src['warnings'].append(('自由能' if key == 'gibbs' else '焓') + '总量或单位无法确认，已忽略。')
        elif key in corrections and corrections[key] is None:
            src[key] = None
            src['warnings'].append(('自由能' if key == 'gibbs' else '焓') + '热校正数值或单位异常，已忽略对应总量。')
        elif corrections.get(key) is not None and src['energy'] is not None:
            # Gaussian prints both totals and thermal corrections to six decimals.
            if abs(src['energy'] + corrections[key] - total) > 3e-6:
                return '热校正与电子能之和不符，无法确认属于同一步'
    return ''


def parse(name, raw):
    """Parse a bounded complete text file, returning no raw text or coordinates."""
    if not isinstance(raw, (bytes, bytearray)):
        raise ValueError('请选择 Gaussian 或 ORCA 文本日志。')
    text = transition._decode(raw)
    start = count = 0
    for marker in quality._START.finditer(text):
        start, count = marker.start(), count+1
    text = text[start:]
    report = state.analyze(dict(text=text, clipped=False))
    q = report.get('quality') or {}
    if report['program']=='Gaussian' and q and not q.get('mixed'):
        _full_conditions(text,report,q)
    src = _source(name, report, True)
    if count > 1:
        src['warnings'].append('文件包含多次程序启动，仅使用末次运行。')
    declared = {_standard(m[1]) for m in _STANDARD.finditer(text)}
    if len(declared) > 1:
        src['issue'] = '日志包含不同的标准态声明'
    linked = bool(q.get('optRoute'))
    if not src['issue'] and linked:
        src['issue'] = _check_link(text, report)
    if not src['issue'] and linked and q.get('linkedTables'):
        # Opt=CalcAll can print a preliminary harmonic analysis. A second
        # table is usable only in the verified internal step and only when
        # that step has its own electronic energy preceding its modes.
        cut = quality._STEP.search(text).start()
        final = text[cut:]
        if not src['method'] or not src['basis']:
            src['issue'] = '无法单独确认内部频率步骤的电子能或优化结束状态'
        else:
            src['issue'] = _check_totals(final, src, False)
    elif not src['issue']:
        src['issue'] = _check_totals(text, src, linked)
    if count<=1:
        vibration.extract(src, report, text, raw)
    return _finish(src)

