"""Read-only sources and reproducible, user-ordered reaction profiles."""
import hashlib
import json
import math
import re
import threading
from collections import Counter

import energy_math
import energy_sources
import transition

_IO = threading.Lock()
_MISSING = {'method','basis','solvent','dispersion','thermal','standard',
            'pressure','temperature','charge','multiplicity'}
_NUMERIC = {'pressure','temperature','charge','multiplicity'}
_ID = re.compile('[a-zA-Z0-9_-]{1,64}')
_TEXT = {'name','program','energyKind','method','basis','solvent','dispersion',
         'thermal','standard','origin','fingerprint','composition','issue'}
_NUMBERS = _NUMERIC | {'energy','enthalpy','gibbs'}
_CONTROL = re.compile(r'[\x00-\x1f\x7f\ud800-\udfff]')


def _example():
    # Integer kcal/mol offsets relative to A+B for independent verification.
    sources = {}
    def make(key, name, de, dg, ts=False, half=False):
        c = energy_math._UNITS['kcal/mol']
        f = .5 if half else 1
        sources[key] = dict(name=name, origin='教学示例', program='Gaussian',
            energyKind='SCF', composition='C2H4' if half else 'C4H8', charge=0,
            multiplicity=1, method='B3LYP', basis='6-31G(d)', dispersion='无', solvent='气相',
            energy=-157*f+de/c, gibbs=-156.94*f+dg/c, enthalpy=-156.90*f+(de+2*dg)/3/c,
            temperature=298.15, pressure=1.0, standard='atm', thermal='RRHO',
            freqOK=True, imaginary=[-452.0] if ts else [], warnings=[], issue='')
    make('a','A',0,0,half=True)
    make('b','B',0,0,half=True)
    make('t1','TS1',12,18,True)
    make('i','INT',-9,-4)
    make('t2','TS2',4,9,True)
    make('p','P',-18,-11)
    make('tb','TSb',16,22,True)
    make('pb','P′',-13,-7)
    # Deliberately soft modes on the first TS make the ranking sensitive
    # to the cutoff. All spectra here are synthetic and explicitly labelled.
    import vibration
    for key,row in sources.items():
        fingerprint = hashlib.sha256(('ChemQueue-QH-example-1-'+key).encode()).hexdigest()
        row['fingerprint'] = fingerprint
        n = 12 if key in ('a','b') else 30
        modes = row['imaginary'] + {'t1':[10.,15.,20.,30.],'p':[75.],'i':[48.,84.]}.get(key,[])
        modes.extend(120.+91*i for i in range(n-len(modes)))
        vibration.attach(row,modes,False,fingerprint)
    def channel(name, *ids):
        steps = [dict(name='A + B',kind='min',parts=[
            dict(count=1,members=[dict(id=k,deg=1)]) for k in ('a','b')])]
        for key in ids:
            steps.append(dict(name=sources[key]['name'],kind='ts' if key.startswith('t') else 'min',
                              parts=[dict(count=1,members=[dict(id=key,deg=1)])]))
        return dict(name=name,steps=steps)
    return dict(sources=sources,plan=dict(title='两条竞争反应路径',reference=[0,0],
        channels=[channel('逐步反应','t1','i','t2','p'),channel('直接反应','tb','pb')],
        unit='kcal/mol',standard='native',temperatures=[]))


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result or key in ('__proto__','constructor','prototype'):
            raise ValueError('无效或重复的字段。')
        result[key] = value
    return result


def _real(token):
    value = float(token)
    if not math.isfinite(value):
        raise ValueError('数值超出范围。')
    return value


def _integer(token):
    if len(token)>20:
        raise ValueError('整数超出范围。')
    return int(token)


def _object(b, key):
    try:
        raw = b[key]
        if not isinstance(raw,str) or len(raw)>3*1024**2:
            raise ValueError('无效的路径数据。')
        value = json.loads(raw, parse_constant=_real, parse_float=_real,
                           parse_int=_integer, object_pairs_hook=_pairs)
        if isinstance(value, dict):
            return value
    except (KeyError, ValueError, TypeError, RecursionError):
        pass
    raise ValueError('路径数据格式错误，请检查文件。')


def _text(value, size=512):
    return isinstance(value,str) and len(value)<=size and not _CONTROL.search(value)


def _validate_source(row):
    warnings = row.get('warnings',[])
    freqs = row.get('imaginary',[])
    if (not _text(row.get('name')) or not row['name'].strip()
            or not isinstance(warnings,list) or len(warnings)>32
            or not all(_text(w) for w in warnings)
            or type(row.get('freqOK',False)) is not bool
            or not isinstance(freqs,list) or len(freqs)>4096
            or any(type(v) not in (int,float) or not -1e10<=v<0 for v in freqs)):
        raise ValueError('请检查来源名称、提示和虚频数据。')
    for key in _TEXT.intersection(row):
        if not _text(row[key],2048 if key in ('composition','issue') else 512):
            raise ValueError('来源中的文本字段无效或过长。')
    for key in _NUMBERS.intersection(row):
        v=row[key]
        if v is not None and (type(v) not in (int,float) or abs(v)>1e10):
            raise ValueError('来源中的能量或计算条件必须为有效数值。')
    if row.get('standard','') not in ('','M','atm'):
        raise ValueError('来源中的标准态无效。')
    if 'job' in row:
        job=row['job']
        if not isinstance(job,dict) or any(not _text(job.get(k,'')) for k in ('user','id','runKey')):
            raise ValueError('作业来源标识无效。')


def _checked(sources):
    if len(sources)>256:
        raise ValueError('来源最多 256 项，请先筛选作业。')
    result={}
    for key, source in sources.items():
        if not _ID.fullmatch(key) or not isinstance(source,dict):
            raise ValueError('无效的来源编号。')
        row=source.copy()
        manual=row.pop('manual',{})
        _validate_source(row)
        row.pop('_qh_problem',None)
        if 'pair' in row or row.get('origin') in ('多步配对','本地配对'):
            import pair_import
            pair_import.validate(row)
        if not isinstance(manual,dict):
            raise ValueError('来源数据格式错误。')
        for field,val in manual.items():
            if field not in _MISSING or row.get(field) not in (None,''):
                raise ValueError('只允许补充原始日志中缺少的计算条件。')
            if field in _NUMERIC:
                if type(val) not in (int,float) or not abs(val)<1e6 or (
                        field in ('charge','multiplicity') and int(val)!=val) or (
                        field!='charge' and val<=0):
                    raise ValueError('请核实温度、压力、电荷和多重度。')
            elif (not _text(val,200) or not val.strip() or
                  field=='standard' and val not in ('atm','M')):
                raise ValueError('请核实标准态或补充的计算条件。')
            row[field]=val.strip() if isinstance(val,str) else val
        if manual:
            row['warnings']=[w for w in row.get('warnings',[]) if
                not ('standard' in manual and '原文未明确' in w)]+['计算条件含人工补充，请保留核对记录。']
        result[key]=row
    return result


def _workload(sources,plan):
    """Bound expansion when one imported log is reused at many steps/temperatures."""
    temps=plan.get('temperatures',[])
    if not isinstance(temps,list) or len(temps)>31:
        raise ValueError('请提供扫描温度列表，单次最多 31 个温度点。')
    if not _text(plan.get('title','')):
        raise ValueError('图名格式无效或过长。')
    def items(obj,key):
        value=obj.get(key,[]) if isinstance(obj,dict) else None
        if not isinstance(value,list) or not all(isinstance(x,dict) for x in value):
            raise ValueError('路径数据格式错误，请检查通道、状态和组分。')
        return value
    # Names also appear in diagnostic messages. Count repeats, not just unique IDs.
    costs={}
    for key,src in sources.items():
        size=len(json.dumps({k:v for k,v in src.items()
                             if k in _TEXT or k in ('imaginary','warnings')}))
        costs[key]=size+(len(src.get('warnings',[]))+4)*len(json.dumps(src['name']))+128
    remaining=24*1024**2//(len(temps)+1)
    for channel in items(plan,'channels'):
        for step in items(channel,'steps'):
            remaining-=1024
            for part in items(step,'parts'):
                remaining-=128
                for member in items(part,'members'):
                    key=member.get('id')
                    if not isinstance(key,str) or key not in costs:
                        raise ValueError('路径引用的来源已失效，请重新选择。')
                    remaining-=costs[key]
            if remaining<0:
                raise ValueError('路径与扫描数据过多，请减少状态、构象或温度点。')


def _filename(name):
    if not _text(name) or not name.lower().endswith(('.log','.out','.gout')):
        raise ValueError('请使用 Gaussian 或 ORCA 的 .log、.gout 或 .out 文件。')


def _parse(name,raw):
    _filename(name)
    src=energy_sources.parse(name,raw)
    src['fingerprint']=hashlib.sha256(raw).hexdigest()
    return dict(source=dict(src,origin='本地日志'))


def _archive(s,b):
    jobs=_object(b,'jobs')
    if len(jobs)>256:
        raise ValueError('单次最多载入 256 项。')
    rows=s.ledger.archive()['rows']
    paths=Counter((j['user'],p) for j in rows for p in
                  {j['report'].get('path'),j.get('batchLog')} if p)
    index={(j['user'],j['id'],j.get('runKey') or ''):j for j in rows}
    result={}
    for key,item in jobs.items():
        if not _ID.fullmatch(key) or not isinstance(item,dict):
            raise ValueError('无效的作业编号。')
        u,i,r=(str(item.get(k) or '') for k in ('user','id','runKey'))
        j=index.get((u,i,r))
        if not j or j['active'] or j['flag']!='normal':
            continue
        report=j['report']
        path=report.get('path')
        if (not path or paths[u,path]!=1 or report.get('sourceConflict') or
                j.get('batchLog') and path!=j['batchLog']):
            continue
        src=energy_sources.from_report(j['name'],report)
        result[key]=dict(src,origin='作业摘要',job=dict(user=u,id=i,runKey=r))
    return dict(sources=result)


def handle(s,op,b):
    if op=='energyPairList':
        import pair_import
        return pair_import.handle(s,op,b)
    if op=='energyExample':
        return _example()
    if op=='energyArchive':
        return _archive(s,b)
    if op=='energyCompute':
        sources=_checked(_object(b,'sources'))
        plan=_object(b,'plan')
        _workload(sources,plan)
        return energy_math.evaluate(sources,plan)
    if not _IO.acquire(False):
        raise ValueError('正在读取另一个日志，请稍后再试。')
    try:
        if op in ('energyPairRemote','energyPairUpload'):
            import pair_import
            return pair_import.handle(s,op,b)
        if op=='energyUpload':
            if not b.get('token'):
                _filename(b.get('name'))
            try:
                return transition._local(s,b,_parse)
            except (KeyError,TypeError,OverflowError):
                raise ValueError('无效的日志分块，请重新选择日志。') from None
        if op=='energyRead':
            if not b.get('id') or s.app.demo:
                raise ValueError('请指定已完成的真实作业。')
            with s.ledger.lock:
                j=s.job_record(b)
                if j['active'] or j['flag']!='normal':
                    raise ValueError('请选择已正常结束的作业。')
                path=j['report'].get('path') or ''
            name,raw=transition._remote(s,dict(b,path=path))
            src=_parse(name,raw)['source']
            src.update(origin='作业日志',job=dict(user=j['user'],id=j['id'],runKey=j.get('runKey') or ''))
            return dict(source=src)
        raise ValueError('不支持的能量操作。')
    finally:
        _IO.release()

