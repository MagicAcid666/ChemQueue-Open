"""Verified Gaussian optimization, frequency and single-point composites.

Use full stage logs only. A composite retains native thermal conditions; the
profile engine applies its own per-molecule standard-state conversion later.
"""
import hashlib
import json
import math
import re

import chem
import energy_sources
import quality
import state
import transition
import vibration


_LEVEL = ('method','basis','dispersion','solvent','energyKind')
_THERMAL = ('temperature','pressure','standard','thermal')
_REQUIRED = ('program','composition','charge','multiplicity','freqOK','imaginary',
             'energy','enthalpy','gibbs') + _LEVEL + _THERMAL
_LABEL = dict(opt='优化',freq='频率',sp='单点')
_LIMIT = 0.02
_END = re.compile(r'^[ \t]*Normal termination of Gaussian\b[^\n]*',re.I|re.M)
_FAILURE = re.compile(r'Error termination|Optimization stopped|Convergence failure *--|'
                      r'Aborting the run|Number of steps exceeded|Segmentation (?:violation|fault)',re.I)
_DONE = re.compile(r'^[ \t]*Optimization completed\b',re.M|re.I)
_NATOMS = re.compile(r'^[ \t]*NAtoms=[ \t]*(\d+)\b',re.M|re.I)
_HASH = re.compile(r'[a-f0-9]{64}')


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _check_table(text, atoms):
    # chem._geometry falls back to the preceding table if the last one is
    # truncated. Never use that fallback as evidence for a handoff.
    last=None
    for header in quality._GEOM.finditer(text):
        last=header
    if last is None or not 2<=len(atoms)<=9999:
        raise ValueError('缺少可核对的坐标表。')
    lines=text[last.start():last.start()+256*(len(atoms)+8)].splitlines()
    table=chem._geometry(lines,0,False)
    if table!=atoms or any(a[0]=='X' for a in table):
        raise ValueError('末张坐标表不完整或含无法识别的原子。')
    indices=[line.split()[0] for line in lines[:len(atoms)+7]
             if re.match(r'^\s*\d+\s+[-+]?\d+\s+',line)]
    if indices[:len(atoms)]!=[str(i+1) for i in range(len(atoms))]:
        raise ValueError('坐标表原子编号重复或顺序异常。')
    if any(int(m[1])!=len(atoms) for m in _NATOMS.finditer(text)):
        raise ValueError('原子数与坐标表不一致。')


def _route(text):
    """Join Gaussian's fixed-width route echo without splitting a keyword."""
    route=next(chem.gaussian_routes(text),None)
    if route is None:
        raise ValueError('未识别 Gaussian 路线。')
    if not route or len(route)>=320:
        raise ValueError('路线过长或未完整识别，无法核对计算条件。')
    route=re.sub(r'\s*([=,/])\s*',r'\1',route)
    if len(list(energy_sources._LEVEL.finditer(route)))!=1:
        raise ValueError('请使用包含一组明确方法和基组的独立计算。')
    return route


def infer_target(opt:bytes)->str:
    """Determine the planned stationary-point type from one standalone Opt route."""
    text=transition._decode(opt)
    route=_route(text)
    target=quality._target(route)
    routes=chem.gaussian_routes(text)
    next(routes,None)
    if (not target or re.search(r'\b(?:sp|freq)\b',route,re.I)
            or quality._STEP.search(text) or next(routes,None)):
        raise ValueError('无法从优化日志确认驻点类型，请核对独立 Opt 或 Opt=(TS,…) 路线。')
    return target


def _check_method(src):
    # Correlated methods have already been checked against their own final
    # energy labels. For an SCF energy require the printed method, not just a
    # plausible value in the presence of an unrelated method in the route.
    method=src['method'].casefold().replace('-','')
    if re.fullmatch(r'(?:u|r|ro)?(?:mp2|ccsd)(?:\([^()]*\))?',method):
        return
    label=re.fullmatch(r'e\(([^()]+)\)',src['energyKind'].casefold().replace('-',''))
    if not label:
        raise ValueError('未能匹配所请求的方法与最终能量。')
    aliases={'pbe0':'pbe1pbe','pbe':'pbepbe'}
    method=aliases.get(method,method)
    if label[1] not in (method,'r'+method,'u'+method,'ro'+method):
        raise ValueError('计算方法与 SCF 能量标记不一致，无法确认最终能量。')


def _check_thermo(text):
    """A damaged printed correction or displaced electronic energy is ambiguous."""
    frequencies=False
    seen=set()
    for row in energy_sources._RECORD.finditer(text):
        key=row[1].casefold()
        if key.startswith('harmonic frequencies'):
            frequencies=True
        elif key=='scf done:' and frequencies:
            raise ValueError('频率表后又出现电子能，无法确认热校正来自同一步。')
        elif key.startswith(('thermal correction','sum of electronic')):
            if not frequencies or key in seen:
                raise ValueError('热化学表重复或顺序异常，无法确定所属计算。')
            seen.add(key)
            if key.startswith('thermal correction to gibbs'):
                value=re.fullmatch('('+chem._FLOAT+r')(?:\s*'+energy_sources._EH+r')?',row[2].strip(),re.I)
                if not value or chem._num(value[1]) is None:
                    raise ValueError('自由能热校正数值或单位异常。')


def _stage(key,raw,target):
    text=transition._decode(raw)
    end=_END.search(text)
    if not end or text[end.end():].strip() or _FAILURE.search(text):
        raise ValueError('未确认正常结束或含额外计算。')
    start=quality._START.search(text)
    if (start and quality._START.search(text,start.end())) or quality._STEP.search(text):
        raise ValueError('检测到多次启动或多个步骤，请核对单独的阶段日志。')
    route=_route(text)
    opt=quality._target(route)
    has_freq=bool(re.search(r'\bfreq\b',route,re.I))
    has_sp=bool(re.search(r'\bsp\b',route,re.I))
    if key=='opt':
        if opt!=target or has_freq or has_sp or not _DONE.search(text):
            raise ValueError('未确认优化收敛或驻点类型与计划不一致。')
    elif (opt or has_freq!=(key=='freq') or has_sp!=(key=='sp')):
        raise ValueError('日志中的任务类型与阶段不符。')

    # The same full-log source and total-energy checks as energy_sources.parse.
    # Keep the geometry until the three-way alignment has completed.
    report=state.analyze(dict(text=text,clipped=False))
    if report['program']!='Gaussian' or not report.get('quality'):
        raise ValueError('缺少可核对的 Gaussian 输出。')
    if route!=report['route']:
        report['route']=route
        report['quality']=quality.extract(text,report)
    src=energy_sources._source(key,report,True)
    reason=src['issue'] or energy_sources._check_totals(text,src,False)
    if reason:
        raise ValueError(reason)
    if any(not src[k] for k in _LEVEL):
        raise ValueError('方法、基组、色散或溶剂设置无法核实。')
    _check_method(src)
    if src['charge'] is None or not src['multiplicity'] or src['multiplicity']<1:
        raise ValueError('缺少电荷或多重度。')
    _check_table(text,report['coordinates'])
    if key=='freq':
        if not src['freqOK']:
            raise ValueError(report['quality'].get('modeIssue') or '振动频率表缺失或不完整。')
        if len(src['imaginary'])!=int(target=='ts'):
            raise ValueError('虚频数与计划驻点类型不符。')
        if energy_sources._frequency_scale(report) is None:
            raise ValueError('无法核实频率缩放因子。')
        if src['gibbs'] is None or not src['thermal']:
            raise ValueError('缺少可核对的总自由能，无法提取热校正。')
        _check_thermo(text)
        if not src['temperature'] or not 1<=src['temperature']<=5000:
            raise ValueError('缺少有效的热化学温度。')
        declared={energy_sources._standard(m[1]) for m in energy_sources._STANDARD.finditer(text)}
        if (declared and declared!={src['standard']}) or '' in declared:
            raise ValueError('标准态声明不一致或暂不支持。')
        if src['standard']=='atm' and src['pressure'] is not None and abs(src['pressure']-1)>1e-6:
            raise ValueError('温压信息与 1 atm 标准态不一致。')
        vibration.extract(src,report,text,raw)
        energy_sources._finish(src)
    elif report['hasFreq'] or src['gibbs'] is not None or src['enthalpy'] is not None:
        raise ValueError('阶段含额外的频率或热化学计算。')
    return src,report['coordinates']


def _fingerprint(pair):
    return _sha((pair['freq']['sha256']+pair['sp']['sha256']).encode('ascii'))


def _evidence(row):
    # Digest only immutable scientific fields (excluding provenance, display
    # labels and manual overrides). This detects edits, not malicious forgery.
    pair=row['pair']
    data={k:row[k] for k in _REQUIRED}
    if 'vibration' in row:
        data['vibration']=row['vibration']
    data.update(target=pair['target'],deviation=pair['deviation'])
    data['opt']=pair['opt']['sha256']
    for key in ('freq','sp'):
        fields=('sha256','energy')+_LEVEL
        if key=='freq':
            fields+=('gibbs','enthalpy')+_THERMAL
        data[key]={k:pair[key][k] for k in fields}
    # JSON/JS round trips erase distinctions such as 1.0 versus 1.
    def canon(value):
        if isinstance(value,dict):
            return {k:canon(v) for k,v in value.items()}
        if isinstance(value,list):
            return [canon(v) for v in value]
        if type(value) in (int,float):
            return float(value).hex() if value else '0x0.0p+0'
        return value
    return _sha(json.dumps(canon(data),sort_keys=True,separators=(',',':')).encode('ascii'))


def _total(pair,key):
    freq=pair['freq']
    return None if freq[key] is None else pair['sp']['energy']+(freq[key]-freq['energy'])


def combine(name:str,opt:bytes,freq:bytes,sp:bytes,target:str)->dict:
    """Produce one verified source per conformer, before any weighting."""
    if target not in ('min','ts'):
        raise ValueError('请明确指定极小值或过渡态。')
    pair=dict(target=target)
    stages={}
    coords={}
    for key,raw in zip(('opt','freq','sp'),(opt,freq,sp)):
        try:
            src,atoms=_stage(key,raw,target)
        except ValueError as exc:
            raise ValueError(_LABEL[key]+'阶段 · '+str(exc)) from None
        stages[key]=src
        coords[key]=atoms
        pair[key]=dict(sha256=_sha(raw))
        if key!='opt':
            for field in _LEVEL+('energy',):
                pair[key][field]=src[field]
        if key=='freq':
            for field in _THERMAL+('gibbs','enthalpy'):
                pair[key][field]=src[field]
    deviation=0.
    for a,b in (('opt','freq'),('opt','sp'),('freq','sp')):
        prefix=_LABEL[a]+'和'+_LABEL[b]
        if any(stages[a][k]!=stages[b][k] for k in ('charge','multiplicity')):
            raise ValueError(prefix+'的电荷或多重度不同。')
        if [v[0] for v in coords[a]]!=[v[0] for v in coords[b]]:
            raise ValueError(prefix+'的元素顺序或原子数不同。')
        _,distance=transition._rotation(coords[a],coords[b])
        if not math.isfinite(distance) or distance>_LIMIT:
            raise ValueError(prefix+'的结构偏差超过 0.02 Å，无法确认是同一构象。')
        deviation=max(deviation,distance)
    pair['deviation']=deviation
    row=dict(stages['freq'],name=name,pair=pair,fingerprint=_fingerprint(pair))
    for field in _LEVEL+('energy',):
        row[field]=stages['sp'][field]
    for field in ('gibbs','enthalpy'):
        row[field]=_total(pair,field)
    row['warnings']+=stages['sp']['warnings']
    if all(stages['freq'][k].casefold()==stages['sp'][k].casefold() for k in _LEVEL):
        row['warnings'].append('单点与频率采用相同理论级别，请确认是否符合预期。')
    if 'vibration' in row:
        v=row['vibration']
        vibration.attach(row,v['frequencies'],v['linear'],v['sha256'])
    pair['evidence']=_evidence(row)
    validate(row)
    return row


def _numeric(value):
    return type(value) in (int,float) and -1e10<value<1e10


def _valid(row):
    pair=row['pair']
    if not isinstance(pair,dict) or pair['target'] not in ('min','ts'):
        return False
    if row['program']!='Gaussian' or row.get('issue') or row['freqOK'] is not True:
        return False
    if not isinstance(row['imaginary'],list) or len(row['imaginary'])!=int(pair['target']=='ts'):
        return False
    if any(not _numeric(v) or v>=0 for v in row['imaginary']):
        return False
    if not _numeric(pair['deviation']) or not 0<=pair['deviation']<=_LIMIT:
        return False
    for key in ('opt','freq','sp'):
        if not isinstance(pair[key],dict) or not _HASH.fullmatch(pair[key]['sha256']):
            return False
    if len({pair[k]['sha256'] for k in ('opt','freq','sp')})!=3:
        return False
    for stage in (pair['freq'],pair['sp']):
        if not _numeric(stage['energy']):
            return False
        for k in _LEVEL:
            text=stage[k]
            if (not isinstance(text,str) or not text.strip() or len(text)>512 or
                    re.search(r'[\x00-\x1f\x7f\ud800-\udfff]',text)):
                return False
    if any(row[k]!=pair['sp'][k] for k in _LEVEL+('energy',)):
        return False
    f=pair['freq']
    if (any(row[k]!=f[k] for k in _THERMAL) or not f['thermal'] or
            f['standard'] not in ('','atm','M') or not _numeric(f['temperature'])
            or not 1<=f['temperature']<=5000 or (f['pressure'] is not None and
            (not _numeric(f['pressure']) or f['pressure']<=0))):
        return False
    for k in ('gibbs','enthalpy'):
        if k=='enthalpy' and f[k] is None and row[k] is None:
            continue
        if not _numeric(f[k]) or not _numeric(row[k]) or row[k]!=_total(pair,k):
            return False
    if 'vibration' in row:
        vibration.validate(row)
    return row['fingerprint']==_fingerprint(pair) and pair['evidence']==_evidence(row)


def validate(row):
    """Validate a saved composite before missing conditions are supplied manually."""
    try:
        if _valid(row):
            return
    except (KeyError,TypeError,ValueError,OverflowError,RecursionError):
        pass
    raise ValueError('频率与单点配对记录不完整或组合数值已变化，请重新读取原始日志。')

