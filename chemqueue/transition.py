"""Read-only structure import and verification, scoped to this dashboard process."""
import base64
from collections import OrderedDict
import io
import json
import math
import re
import secrets
import threading
import time

import chem
import ester_local
import quality

ROLES = ('reactant','guess','ts','product','forward','reverse','optForward','optReverse')
LIMIT = 48*1024**2
_GATE = threading.Lock()
_STORAGE = threading.Lock()
_IRC = ('forward','reverse')
_OPT = ('ts','optForward','optReverse')
_FREQ = dict(frequency='ts',frequencyF='optForward',frequencyR='optReverse')


def _suffix(name):
    ext = name.lower().rsplit('.',1)[-1]
    if name.lower().endswith('.com.txt'):
        return 'com'
    if ext not in ('com','gjf','xyz','log','gout','out'):
        raise ValueError('请选择 XYZ、Gaussian 输入或 Gaussian / ORCA 计算日志。')
    return ext


def _validate(atoms):
    if not isinstance(atoms,list) or not 1 <= len(atoms) <= 512:
        raise ValueError('需要包含 1 至 512 个原子的完整结构。')
    if any(len(a)!=4 or a[0]=='X' or chem._symbol(a[0])!=a[0] or
           any(not math.isfinite(v) or abs(v)>1e5 for v in a[1:]) for a in atoms):
        raise ValueError('请核对元素、坐标范围和虚原子。')
    return atoms


def _xyz_frames(text):
    stream=io.StringIO(text)
    frames=[]
    while True:
        line=stream.readline()
        if not line:
            break
        if not line.strip():
            continue
        if not re.fullmatch(r'\d{1,4}',line.strip()) or not 1<=int(line)<=512 or not stream.readline():
            raise ValueError('XYZ 每帧应有原子数、注释行和完整坐标，最多 512 个原子。')
        atoms=[]
        for i in range(int(line)):
            el,x,y,z=ester_local._atom(stream.readline()).split()
            atoms.append([el,float(x),float(y),float(z)])
        if frames and [a[0] for a in atoms]!=[a[0] for a in frames[0]['atoms']]:
            raise ValueError('轨迹中各帧的元素或顺序发生变化。')
        if len(frames)>=5000 or len(frames)*len(atoms)>400000:
            raise ValueError('轨迹过大，请先减少帧数。')
        frames.append(dict(point=len(frames)+1,atoms=_validate(atoms),energy=None))
    if not frames:
        raise ValueError('未找到 XYZ 结构。')
    if len(frames)>50:
        frames=[frames[round(i*(len(frames)-1)/49)] for i in range(50)]
    return frames


def _decode(raw):
    if not 0<len(raw)<=LIMIT or b'\0' in raw:
        raise ValueError('请使用非空文本文件，单个文件不超过 48 MiB。')
    for enc in ('utf-8-sig','gb18030'):
        try:
            return raw.decode(enc).replace('\r\n','\n').replace('\r','\n')
        except UnicodeDecodeError:
            pass
    raise ValueError('请将文件另存为 UTF-8 或 GB18030。')


def _level(text,report,q):
    """Use the reaction-profile reader's rules for implicit and inherited settings."""
    import energy_sources
    full=dict(report,quality=q.copy())
    if report['program']=='Gaussian' and not q.get('mixed'):
        energy_sources._full_conditions(text,full,full['quality'])
    source=energy_sources._source('',full,True)
    fields={k:source.get(k) or '' for k in ('method','basis','solvent','dispersion')}
    fields['levelKnown']=all(fields.values()) and (
        not q.get('optRoute') or full['quality'].get('linkedLevel') is True or energy_sources._same_level(full) is True)
    fields['method']=' / '.join(x for x in (fields['method'],fields['basis']) if x)
    return fields


def _single(text,role):
    starts=list(quality._START.finditer(text))
    if starts:
        text=text[starts[-1].start():]
    report=chem.analyze(text)
    atoms=_validate(report['coordinates'])
    q=quality.extract(text,report)
    normal=report['status']=='normal'
    notes=[]
    if len(starts)>1:
        notes.append('日志包含多次启动，仅分析末次运行。')
    if not normal:
        notes.append('未确认程序正常结束，结构仅供查看。')
    mixed=bool(q.get('mixed'))
    if q.get('optRoute'):
        split=quality._STEP.search(text)
        prior=list(quality._GEOM.finditer(text,0,split.start()))
        if prior:
            last=chem._geometry(text[prior[-1].start():split.start()][:150000].splitlines(),0,False)
            if not _same_geometry(last,atoms):
                mixed=True
                notes.append('内部频率步骤与优化结束时的坐标不一致。')
    if mixed:
        notes.append('日志包含多步计算或条件变化，需核对优化、频率和坐标是否属于同一结构。')
    converged=bool(re.search(r'(?im)^[ \t]*(?:Optimization completed\b|(?:\*+\s*)?THE OPTIMIZATION HAS CONVERGED\b)',text))
    optimized=bool(normal and not mixed and converged and q.get('target')==('ts' if role=='ts' else 'min'))
    freq=bool(normal and not mixed and q.get('modeCountOK'))
    if role in _OPT:
        if not optimized:
            notes.append('尚未核实相应的优化收敛记录。')
        if not freq:
            notes.append('缺少完整可信的频率表。')
        if report['imaginary'] and not report['modes']:
            notes.append('未读到与结构对应的虚频位移向量。')
    result=dict(atoms=atoms,program=report['program'],normal=normal,optimized=optimized,
                complete=normal and not mixed,freqOK=freq,imaginary=report['imaginary'],
                modes=report['modes'],frequencies=report['frequencies'],notes=notes,
                charge=q.get('charge'),multiplicity=q.get('multiplicity'),
                **_level(text,report,q))
    if re.search(r'\bQST[23]\b',q.get('optRoute') or report.get('route',''),re.I):
        notes.append('QST 多结构输入，请单独指定初猜和两侧目标结构。')
    elif role in _OPT and not mixed and q.get('target') in ('ts','min'):
        header=quality._GEOM.search(text)
        if header:
            part=text[header.start():header.start()+150000].splitlines()
            first=chem._geometry(part,0,part[0].strip().lower().startswith('cartesian'))
            if first and [a[0] for a in first]==[a[0] for a in atoms]:
                result['startAtoms']=first
    return result


def _irc_level(text):
    """Do not silently assign one direction's surface to another in a combined file."""
    result=None
    for route in chem.gaussian_routes(text):
        if not re.search(r'\birc\b',route,re.I):
            continue
        report=dict(program='Gaussian',route=route)
        fields={}
        quality._conditions('',report,fields)
        current=_level('',report,fields)
        if result is not None and result!=current:
            return dict(program='Gaussian',levelKnown=False)
        result=current
    return dict(program='Gaussian',**(result or dict(levelKnown=False)))


def _paths(text,role):
    import irc_reader
    parsed=irc_reader.read(text)
    paths=[p for p in parsed['paths'] if p.get('frames')]
    notes=list(parsed.get('warnings') or [])
    if not paths:
        raise ValueError('没有可核对的 IRC 坐标。请单独导入正反向 XYZ 或含完整路径坐标的日志。'+' '.join(notes)[:240])
    level=_irc_level(text)
    out={}
    for p in paths:
        direction=p['direction']
        assigned=direction
        if direction not in _IRC:
            if len(paths)!=1 or role not in _IRC:
                raise ValueError('方向未标明，请用正向或反向栏分别载入每条路径。')
            assigned=role
        if role!='irc' and role!=assigned:
            continue
        if assigned in out:
            raise ValueError('同一方向有多条轨迹，请拆分日志后分别核对。')
        frames=p['frames']
        for f in frames:
            _validate(f['atoms'])
        if any([a[0] for a in f['atoms']]!=[a[0] for a in frames[0]['atoms']] for f in frames):
            raise ValueError('路径中的元素顺序或原子数不一致。')
        comment=([p['warning']] if p.get('warning') else [])+[n for n in notes if n not in (p.get('warning') or '')]
        if direction=='unknown':
            comment.append('方向由导入栏指定，日志中缺少明确标识。')
        complete=bool(p.get('complete') and direction in _IRC and len(frames)>1)
        entry=dict(atoms=frames[-1]['atoms'],frames=frames,normal=complete,complete=complete,
                   optimized=False,freqOK=False,notes=comment,charge=p.get('charge'),multiplicity=p.get('multiplicity'),**level)
        if frames[0].get('point')==0:
            entry['startAtoms']=frames[0]['atoms']
        out[assigned]=entry
    if not out:
        raise ValueError('识别的 IRC 方向与选中栏不符。可改选另一方向或使用“自动分向”。')
    return out


def parse(name,raw,role):
    ext=_suffix(name)
    text=_decode(raw)
    if role not in ROLES+('irc',)+tuple(_FREQ):
        raise ValueError('未选择结构用途。')
    if ext in ('log','out','gout'):
        if role in _IRC+('irc',):
            return _paths(text,role)
        selected=_single(text,role)
        result={role:selected}
        if role=='ts' and selected.get('startAtoms') and selected['startAtoms']!=selected['atoms']:
            result['guess']=dict(atoms=selected['startAtoms'],label=name+' · 优化首帧',initial=True)
        return result
    if role=='irc' or role in _FREQ:
        raise ValueError('此处需要计算日志。XYZ 路径请分别载入正向或反向。')
    fields=dict(normal=False,complete=False,optimized=False,freqOK=False,imaginary=[],modes=[])
    if ext!='xyz':
        deck=ester_local.parse_deck(text)
        text=deck['xyz']
        fields.update(charge=deck['charge'],multiplicity=deck['spin'])
    frames=_xyz_frames(text)
    if role in _IRC:
        fields.update(frames=frames,notes=['按指定方向读取，坐标文件不证明 IRC 收敛或端点已优化。'])
    elif len(frames)>1:
        raise ValueError('请使用单帧结构，多帧 XYZ 应载入 IRC 方向栏。')
    fields['atoms']=frames[-1]['atoms']
    return {role:fields}


def _rotation(a,b):
    """Proper rigid rotation from a to b in matching atom order."""
    import numpy as np
    def centered(rows):
        x=np.array([r[1:] for r in rows],dtype=float)
        return x-x.mean(axis=0)
    left,right=centered(a),centered(b)
    u,_,v=np.linalg.svd(left.T@right)
    if np.linalg.det(u@v)<0:
        u[:,-1]*=-1
    rot=u@v
    return rot,float(np.linalg.norm(left@rot-right,axis=1).max())


def _same_geometry(a,b):
    return bool(a and [r[0] for r in a]==[r[0] for r in b] and _rotation(a,b)[1]<=.02)


def _combine(ts,freq):
    """Only transfer a frequency table from a rigidly identical geometry."""
    import numpy as np
    if not freq.get('normal') or not freq.get('freqOK'):
        raise ValueError('独立频率日志需正常结束且频率数完整。')
    if [a[0] for a in ts['atoms']]!=[a[0] for a in freq['atoms']]:
        raise ValueError('频率与优化结构的元素顺序不一致，请核对原子编号。')
    for k,label in (('charge','电荷'),('multiplicity','多重度'),('program','计算程序'),
                    ('method','计算方法或基组'),('basis','基组'),('solvent','溶剂模型'),('dispersion','色散修正')):
        if (ts.get(k) is not None and freq.get(k) is not None and ts[k]!='' and freq[k]!='' and ts[k]!=freq[k] and
                str(ts[k]).upper().replace(' ','')!=str(freq[k]).upper().replace(' ','')):
            raise ValueError('优化和频率文件的'+label+'不一致，不能合并。')
    rot,maximum=_rotation(freq['atoms'],ts['atoms'])
    if maximum>.02:
        raise ValueError('频率与优化结构对齐后仍有原子相差超过 0.02 Å，不能合并。')
    modes=[dict(m,vectors=(np.asarray(m['vectors'])@rot).tolist()) for m in freq['modes']]
    notes=[n for n in ts.get('notes',[]) if '频率表' not in n and '位移向量' not in n]
    missing=any(r.get('levelKnown') is not True or r.get('charge') is None or r.get('multiplicity') is None
                for r in (ts,freq))
    if missing:
        notes.append('未能核实两份日志的全部计算条件，频率仅供复核。')
    result=dict(ts,imaginary=freq['imaginary'],frequencies=freq['frequencies'],modes=modes,
                freqOK=True,notes=notes,mergeUnverified=missing,label=ts['label']+' ＋ '+freq['label'])
    # An independent frequency replaces any previous TSFlow summary.
    result.pop('reportedImaginary',None)
    if 'reportedImaginary' in freq:
        result['reportedImaginary']=freq['reportedImaginary']
    return result


def _remote(s,b):
    user,path=b.get('user'),b.get('path','')
    if s.app.demo or user not in s.app.accounts or not path.startswith('/') or '\0' in path:
        raise ValueError('请先连接账号并选择计算文件。')
    name=path.rsplit('/',1)[-1]
    _suffix(name)
    def verify():
        with s.ledger.lock:
            j=quality._checked_job(s,b)
            if j['report'].get('sourceConflict'):
                raise ValueError('同名日志曾被替换，无法核对来源。')
        f=next((f for f in s.job_files(j)['files'] if f['kind']=='log' and f['path']==path),None)
        if not f or not f.get('stamp') or f['size']!=j['report']['size'] or f['mtime']!=j['report']['mtime']:
            raise ValueError('该日志与原记录不一致。请刷新后核对。')
        return f['stamp']
    stamp=verify() if b.get('id') else None
    size=None
    raw=bytearray()
    while True:
        part=s.app.accounts[user].call('resultPart',dict(path=path,offset=str(len(raw))))
        if not raw:
            size=part['size']
            stamp=stamp or part['stamp']
            if not 0<size<=LIMIT:
                raise ValueError('本次验证支持 48 MiB 以内的非空文件。')
        chunk=base64.b64decode(part['data'],validate=True)
        if (part['stamp']!=stamp or part['size']!=size or part['offset']!=len(raw)
                or part['name']!=name or not chunk or len(raw)+len(chunk)>size):
            raise ValueError('读取过程中远程文件发生变化，请重新核对。')
        raw.extend(chunk)
        if len(raw)==size:
            break
    if b.get('id') and verify()!=stamp:
        raise ValueError('远程文件已变化。')
    return name,raw


def _store(s):
    with _STORAGE:
        if not hasattr(s,'transition_data'):
            s.transition_data=OrderedDict()
        return s.transition_data


def _get(s,role,key):
    item=_store(s).get(key)
    if not item or item[0]!=role:
        raise ValueError('结构记录已失效，请重新载入。')
    return item[1]


def _save(s,roles,label,b=None):
    pool=_store(s)
    result={}
    for field,target in _FREQ.items():
        if field in roles:
            old=_get(s,target,b.get('base'))
            freq=dict(roles[field],label=roles[field].get('label') or label)
            roles={target:_combine(old,freq)}
            break
    for role,obj in roles.items():
        if role not in ROLES:
            raise ValueError('不支持的结构类型。')
        _validate(obj['atoms'])
        key=secrets.token_hex(16)
        obj.setdefault('label',label)
        pool[key]=(role,obj)
        result[role]=dict(obj,key=key)
    while len(pool)>48:
        pool.popitem(last=False)
    return result


def _local(s,b,reader=None):
    slot='energy_upload' if reader else 'transition_upload'
    pending=getattr(s,slot,None)
    now=time.monotonic()
    if not b.get('token'):
        _suffix(b.get('name',''))
        size=int(b.get('size','0'))
        if not 0<size<=LIMIT:
            raise ValueError('文件需非空且不超过 48 MiB。')
        if pending and now-pending['at']<90:
            raise ValueError('有文件正在载入，请稍后重试。')
        pending=dict(token=secrets.token_urlsafe(24),at=now,size=size,payload=bytearray(),
                     name=b['name'],role=b.get('role'),base=b.get('base'))
        setattr(s,slot,pending)
    elif not pending or pending['token']!=b['token'] or now-pending['at']>90:
        raise ValueError('传输已过期，请重新选择文件。')
    try:
        if b.get('abort')=='1':
            setattr(s,slot,None)
            return {}
        raw=base64.b64decode(b['chunk'],validate=True)
        data=pending['payload']
        if not raw or len(raw)>1024**2 or int(b['offset'])!=len(data) or len(data)+len(raw)>pending['size']:
            raise ValueError('文件分块不连续，已取消。')
        data.extend(raw)
        pending['at']=now
        if len(data)<pending['size']:
            return dict(token=pending['token'])
        setattr(s,slot,None)
        if reader:
            return reader(pending['name'],data)
        return dict(roles=_save(s,parse(pending['name'],data,pending['role']),pending['name'],pending))
    except Exception:
        setattr(s,slot,None)
        raise


def handle(s,op,b):
    if not _GATE.acquire(False):
        raise ValueError('正在读取结构，请稍后重试。')
    try:
        if op=='pathUpload':
            return _local(s,b)
        if op=='pathRemote':
            name,raw=_remote(s,b)
            return dict(roles=_save(s,parse(name,raw,b['role']),b['user']+' · '+name,b))
        if op=='pathSources':
            if s.app.demo:
                return []
            import ts_bridge
            return ts_bridge.list_available()
        if op=='pathFlow':
            if s.app.demo:
                raise ValueError('离线演示请使用教学示例。')
            import ts_bridge
            data=ts_bridge.read(b.get('id'))
            if b.get('role') in _FREQ:
                if set(data['roles'])!={'ts'} or data['roles']['ts'].get('optimized'):
                    raise ValueError('请选一份独立频率计算。')
                return dict(roles=_save(s,{b['role']:data['roles']['ts']},'TSFlow',b),warnings=data.get('warnings',[]))
            return dict(roles=_save(s,data['roles'],'TSFlow'),warnings=data.get('warnings',[]),bonds=data.get('bonds',[]))
        import ts_eval
        if op=='pathExample':
            data=ts_eval.example()
            for direction in _IRC:
                d=data['roles'][direction]
                d['frames']=[dict(point=k,energy=None,atoms=[
                    [a[0]]+[x+(y-x)*k/12 for x,y in zip(a[1:],z[1:])]
                    for a,z in zip(d['startAtoms'],d['atoms'])]) for k in range(13)]
            for d in data['roles'].values():
                d['example']=True
            return dict(roles=_save(s,data['roles'],'教学示意'),bonds=data['bonds'])
        if op=='pathCheck':
            keys=json.loads(b['keys'])
            if not isinstance(keys,dict) or set(keys)-set(ROLES):
                raise ValueError('请选择有效的结构。')
            roles={k:_get(s,k,v) for k,v in keys.items()}
            if len({bool(x.get('example')) for x in roles.values()})>1:
                raise ValueError('示例与真实结构不能混用，请先清空示例。')
            return ts_eval.evaluate(roles,json.loads(b.get('bonds','[]')),json.loads(b.get('maps','{}')))
        if op=='pathDiscard':
            keys=json.loads(b['keys'])
            for key in keys:
                _store(s).pop(key,None)
            return True
        raise ValueError('未知的验证操作。')
    except (KeyError,TypeError,AttributeError,OverflowError):
        raise ValueError('请检查结构文件格式和原子编号。') from None
    finally:
        _GATE.release()

