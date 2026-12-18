"""Lazy, source-indexed Gaussian optimization playback. Does not write to the ledger."""
from collections import OrderedDict
import hashlib
import math
import re
import secrets
import threading
from types import SimpleNamespace

import chem
import transition


# Only match bounded line starts. Raw offsets include CRLF and all leading whitespace.
_EVENT = re.compile(
    rb'^[ \t]*(?:(?P<route>\#)|(?P<section>Entering Gaussian System\b|--Link1--|'
    rb'Proceeding to internal job step number|Link1:[ \t]*Proceeding)|'
    rb'(?P<end>Normal termination of Gaussian|Error termination)|'
    rb'(?P<orient>Standard|Input|Z-Matrix)[ \t]+orientation[ \t]*:|'
    rb'(?P<count>NAtoms=[ \t]*[0-9]{1,8})|(?P<scf>SCF Done:)|'
    rb'(?P<step>Step number[ \t]+[0-9]{1,8})\b|(?P<done>Optimization completed)|'
    rb'(?P<stop>Optimization stopped|Number of steps exceeded)|'
    rb'(?P<conv>(?:Max(?:imum)?|RMS)[ \t]+(?:Force|Displacement)\b))', re.I | re.M)
_COORD = re.compile(rb'^[ \t]*[0-9]{1,6}[ \t]+[+-]?[0-9]{1,5}[ \t]+')
_DASH = re.compile(rb'-{4,}')
_CYCLES = re.compile(r'\bafter\s+(\d{1,9})\s+cycles?', re.I)
_NUMBER = re.compile(chem._FLOAT.encode('ascii'))
_OPT = re.compile(rb'(?<![A-Za-z0-9_])opt(?:imize)?(?=[\s=(/,)]|$)', re.I)
_GATE = threading.Lock()
_MAX_STEPS = 10000


def _line(raw, pos, limit=1024):
    end = raw.find(b'\n',pos,pos+limit)
    return raw[pos:(end if end>=0 else pos+limit)].strip().decode('ascii','replace')


def _table(raw, offset):
    """Read the bounded Å table at exactly this orientation, never an earlier one."""
    if type(offset) is not int or not 0<=offset<len(raw):
        return []
    start=offset
    coords=[]
    angstrom=False
    for n in range(522):
        end=raw.find(b'\n',start,start+512)
        if end<0:
            if len(raw)-start>512:
                return []
            end=len(raw)
        line=bytes(raw[start:end]).strip()
        start=end+1
        if not line:
            return []
        if coords and _DASH.fullmatch(line):
            return coords
        if not coords and n<8 and not _COORD.match(line):
            angstrom=angstrom or b'angstrom' in line.lower()
            continue
        values=line.split()
        if (not angstrom or len(values) not in (5,6) or not values[0].isdigit()
            or len(values[0])>6 or int(values[0])!=len(coords)+1 or len(coords)>=512
            or not values[1].isdigit() or len(values[1])>3):
            return []
        number=int(values[1])
        if (not 0<number<len(chem._ELEMENTS) or
                len(values)==6 and not re.fullmatch(rb'[+-]?\d{1,5}',values[2]) or
                not all(_NUMBER.fullmatch(v) for v in values[-3:])):
            return []
        xyz=[chem._num(v.decode('ascii','replace')) for v in values[-3:]]
        if any(v is None or abs(v)>1e5 for v in xyz):
            return []
        coords.append([chem._ELEMENTS[number],*xyz])
    return []


def frame(raw,step):
    """Get one complete geometry in file order. A missing geometry stays missing."""
    result=_table(raw,step.get('offset'))
    return result if len(result)==step.get('atoms') else []


def _boundaries(raw,pos):
    # Gaussian wraps route lines but prints a hyphen rule before the title.
    snippet=bytes(raw[pos:pos+4096]).decode('ascii','replace')
    if not chem._GAUSSIAN_ROUTE.match(snippet):
        return None
    return chem.gaussian_route(snippet.splitlines()).encode('ascii','replace') or None


def index_log(raw):
    """Index optimizer steps, not SCF or orientation records. No coordinate arrays retained."""
    if not isinstance(raw,(bytes,bytearray)) or not 0<len(raw)<=transition.LIMIT or b'\x00' in raw:
        raise ValueError('请选择非空的 Gaussian 计算文本，单个文件不超过 48 MiB。')
    steps=[]
    segments=[]
    warnings=[]
    segment=None
    current=None
    route=None
    symbols=None
    atom_count=None
    pending={}
    skipped=0
    previous_end=False
    for match in _EVENT.finditer(raw):
        pos=match.start()
        tag=match.lastgroup
        if tag in ('section','route','end'):
            if tag=='route':
                keywords=_boundaries(raw,pos)
                if keywords is None:
                    continue
            if pending.get('scfCount') and route is not False:
                skipped+=1
            pending={}
            atom_count=current=segment=symbols=None
            previous_end=tag=='end'
            route=bool(_OPT.search(keywords)) if tag=='route' else None
            continue
        if previous_end or route is False:
            continue
        if tag=='orient':
            # Input and Standard orientation normally describe the same geometry.
            # A later table invalidates a prior one even when the later table is cut.
            pending=dict(offset=pos,source=match['orient'].decode('ascii'),
                         ambiguous=bool(pending.get('ambiguous') or pending.get('scfCount')))
            current=None
        elif tag=='count':
            atom_count=int(match['count'].split(b'=')[1])
        elif tag=='scf':
            line=_line(raw,pos)
            found=chem._ENERGY.match(line)
            cycles=_CYCLES.search(line)
            # A bad final record must not silently fall back to a preceding SCF.
            valid=found and (found.end()==len(line) or line[found.end()].isspace())
            pending['energy']=chem._num(found[3]) if valid else None
            pending['cycles']=int(cycles[1]) if cycles else None
            pending['scfCount']=pending.get('scfCount',0)+1
        elif tag=='step':
            number=int(match['step'].split()[-1])
            if len(steps)>=_MAX_STEPS or number>1000000:
                raise ValueError('优化步数过多或编号异常，请拆分日志后再读取。')
            if segment is None or steps[-1]['step']>=number or segment['status']!='open':
                if len(segments)>=128:
                    raise ValueError('优化段过多，请拆分后再读。')
                segment=dict(segment=len(segments)+1,begin=len(steps),status='open',explicit=bool(route))
                segments.append(segment)
                symbols=None
            slot=len(steps)
            notes=[]
            coords=_table(raw,pending.get('offset'))
            shape=[a[0] for a in coords]
            if pending.get('ambiguous'):
                coords=[]
                notes.append('一个优化步前出现多组独立坐标和 SCF，无法唯一配对。')
            elif not coords:
                notes.append('没有该步的完整 Å 坐标，未沿用其他步。')
            elif ((atom_count is not None and atom_count!=len(coords)) or
                  (symbols is not None and symbols!=shape)):
                coords=[]
                notes.append('该步的原子数或元素顺序与本段不符。')
            if coords and symbols is None:
                symbols=shape
            energy=pending.get('energy') if not pending.get('ambiguous') else None
            if energy is None:
                notes.append('该步没有可确认的 SCF 能量。')
            current=dict(index=slot,segment=len(segments),step=number,energy=energy,
                         offset=pending.get('offset') if coords else None,pos=pos,atoms=len(coords),
                         scfCount=pending.get('scfCount',0),cycles=pending.get('cycles'),
                         source=pending.get('source',''),conv=[None]*4,status='step',notes=notes)
            steps.append(current)
            pending={}
            segment['end']=slot
        elif tag=='conv' and current is not None:
            conv=chem._CONV.fullmatch(_line(raw,pos))
            if conv:
                slot=int(conv[1].lower()=='rms')+2*int(conv[2].lower()=='displacement')
                current['conv'][slot]=dict(value=chem._num(conv[3]),threshold=chem._num(conv[4]),
                                           ok=conv[5].upper()=='YES')
        elif tag in ('done','stop') and current is not None:
            current['status']=segment['status']='completed' if tag=='done' else 'stopped'
    if not steps:
        raise ValueError('未找到 Gaussian 优化步号。请提供含 Step number 的 Opt 日志，单点、独立频率和 ORCA 暂不适用。')
    if not any(s['atoms'] for s in steps):
        raise ValueError('没有可配对的完整优化帧。请核对坐标、单位和原子编号，每帧最多支持 512 个真实原子。')
    if skipped or pending.get('offset') is not None or pending.get('scfCount'):
        warnings.append('未获得对应优化步号的记录不列为新帧。')
    if len(segments)>1:
        warnings.append('存在多个优化段，已按日志边界和步号重置分开，仅可在同一段内比较。')
    for s in steps:
        if not all(s['conv']):
            s['notes'].append('收敛表不完整，缺项留空。')
    for seg in segments:
        rows=steps[seg['begin']:seg['end']+1]
        seg.update(frames=sum(bool(s['atoms']) for s in rows),
                   gap=any(b['step']!=a['step']+1 for a,b in zip(rows,rows[1:])),
                   count=len(rows))
    return dict(steps=steps,segments=segments,warnings=warnings)


def xyz(atoms,title):
    transition._validate(atoms)
    return str(len(atoms))+'\n'+' '.join(title.splitlines())+'\n'+''.join(
        f'{s}  {x}  {y}  {z}\n' for s,x,y,z in atoms)


def measure(atoms,ids):
    """Distance, angle or signed dihedral for an ordered 1-based selection."""
    if (len(ids) not in (2,3,4) or not all(type(i) is int and 1<=i<=len(atoms) for i in ids)
            or len(set(ids))!=len(ids)):
        return None
    points=[atoms[i-1][1:] for i in ids]
    if len(ids)==2:
        return math.dist(*points)
    def diff(x,y):
        return [i-j for i,j in zip(x,y)]
    def dot(x,y):
        return sum(i*j for i,j in zip(x,y))
    def scaled(x,n):
        return [i*n for i in x]
    a,b,c=points[:3]
    v=diff(a,b)
    ax=diff(c,b)
    if min(math.hypot(*v),math.hypot(*ax))<1e-9:
        return None
    axis=scaled(ax,1/math.hypot(*ax))
    if len(ids)==3:
        return math.degrees(math.acos(min(1.,max(-1.,dot(v,axis)/math.hypot(*v)))))
    w=diff(points[3],c)
    v,w=(diff(row,scaled(axis,dot(row,axis))) for row in (v,w))
    if min(math.hypot(*v),math.hypot(*w))<1e-9:
        return None
    x,y,z=axis
    p,q,r=v
    return math.degrees(math.atan2(dot([y*r-z*q,z*p-x*r,x*q-y*p],w),dot(v,w)))


def _align(atoms,baseline):
    """Translate and rotate only. The original atom indices remain fixed."""
    if not baseline or [a[0] for a in atoms]!=[a[0] for a in baseline]:
        return None
    import numpy as np
    target,source=[np.asarray([r[1:] for r in rows],dtype=float) for rows in (baseline,atoms)]
    origin=target.mean(axis=0)
    source-=source.mean(axis=0)
    try:
        u,_,v=np.linalg.svd(source.T@(target-origin))
    except np.linalg.LinAlgError:
        return None
    if np.linalg.det(u@v)<0:
        u[:,-1]*=-1
    fitted=source@(u@v)+origin
    distance=np.linalg.norm(fitted-target,axis=1)
    return dict(aligned=[[a[0],*p] for a,p in zip(atoms,fitted.tolist())],
                rmsd=float(np.sqrt(np.mean(distance**2))),maximum=float(distance.max()),
                peak=int(distance.argmax())+1,distance=distance.tolist())


def _example():
    """Simulate an oscillating peroxide optimization with 12 Berny updates."""
    rows=[' #P opt RHF/3-21G',' -----------------------------']
    deltas=(18,8,12,4.5,6.1,2.4,2.9,1.2,.48,.11,.02,0)
    for k,d in enumerate(deltas,1):
        bend=(d/55)*(-1)**k
        half=.74+bend*.27
        phi=math.radians(111+d*1.7*(-1)**k)
        atoms=[[8,-half,0,0],[8,half,0,0],[1,-half-.22,.97,0],
               [1,half+.22,.97*math.cos(phi),.97*math.sin(phi)]]
        rows.extend([' Standard orientation:', ' ------------------------------',
                     ' Center   Atomic    Atomic     Coordinates (Angstroms)',
                     ' Number   Number     Type       X       Y      Z',
                     ' ------------------------------'])
        rows.extend(' %d  %d  0  %.8f  %.8f  %.8f'%(i+1,*a) for i,a in enumerate(atoms))
        rows.extend([' ------------------------------',' NAtoms= 4',
                     ' SCF Done:  E(RHF) =  %.12f A.U. after %d cycles'%(-150+d/627.509474,17-k),
                     ' Step number  %d out of a maximum of 60'%k])
        for j,(label,t) in enumerate(zip(('Maximum Force','RMS     Force','Maximum Displacement','RMS     Displacement'),
                                         (.00045,.0003,.0018,.0012))):
            val=t*(.36+(d**.7)*(3+j))
            rows.append(' %s   %.7f   %.7f  %s'%(label,val,t,'YES' if val<t else 'NO'))
    return ('\n'.join(rows+[' Optimization completed.', ' Normal termination of Gaussian 16.',''])).encode('ascii')


def _check_name(name):
    if (not isinstance(name,str) or not name.rpartition('.')[0] or len(name)>512 or
        re.search(r'[\\/\x00-\x1f:\ud800-\udfff]',name) or transition._suffix(name) not in ('log','gout','out')):
        raise ValueError('请选择 Gaussian 的 .log、.out 或 .gout 文件。')


def _save(store,name,raw,demo=False):
    _check_name(name)
    data=index_log(raw)
    token=secrets.token_urlsafe(20)
    digest=hashlib.sha256(raw).hexdigest()
    while len(store)>=2 or sum(len(rec[0]) for rec in store.values())+len(raw)>64*1024**2:
        store.popitem(last=False)
    store[token]=(raw,data['steps'],demo)
    return dict(token=token,name=name,sha256=digest,example=demo,size=len(raw),
                **data)


def _step(rows,b,key):
    value=b.get(key,'')
    if not re.fullmatch('[0-9]{1,6}',value) or int(value)>=len(rows):
        raise ValueError('轨迹帧超出范围，请重新选择。')
    return rows[int(value)]


def handle(s,op,b):
    if not _GATE.acquire(blocking=op=='trajDrop'):
        raise ValueError('正在读取另一条优化轨迹，请稍后重试。')
    try:
        if not hasattr(s,'trajectory'):
            s.trajectory=OrderedDict()
        store=s.trajectory
        if op=='trajUpload':
            if not b.get('token'):
                _check_name(b.get('name'))
            if not hasattr(s,'trajectory_upload'):
                s.trajectory_upload=SimpleNamespace()
            return transition._local(s.trajectory_upload,b,lambda n,raw:dict(data=_save(store,n,raw)))
        if op=='trajExample':
            return _save(store,'H₂O₂ · 振荡与收敛.log',_example(),True)
        if op=='trajRemote':
            path=b.get('path','')
            _check_name(path.rsplit('/',1)[-1])
            if set(b)-{'op','user','path','id','runKey'} or (b.get('id') and 'runKey' not in b):
                raise ValueError('请在原作业的分析页面重新选择日志。')
            name,raw=transition._remote(s,b)
            return _save(store,name,raw)
        token=b.get('token')
        if op=='trajDrop':
            store.pop(token,None)
            return {}
        if op!='trajFrame' or token not in store:
            raise ValueError('轨迹已释放，请重新读取日志。')
        raw,steps,demo=store[token]
        step=_step(steps,b,'index')
        ref=_step(steps,b,'reference')
        if ref['segment']!=step['segment']:
            raise ValueError('不能跨不同优化段比较。')
        atoms=frame(raw,step)
        baseline=frame(raw,ref)
        result=dict(index=step['index'],reference=ref['index'],atoms=atoms,baseline=baseline,
                    xyz='',fit=None)
        if atoms:
            title='ChemQueue | segment %d step %d'%(step['segment'],step['step'])
            if step['energy'] is not None:
                title+=' | SCF %.12f Eh'%step['energy']
            if demo:
                title+=' | DEMO'
            result['xyz']=xyz(atoms,title)
            if baseline:
                try:
                    result['fit']=_align(atoms,baseline)
                except (ImportError,ArithmeticError):
                    result['fit']=None
        return result
    except (TypeError,KeyError,IndexError,AttributeError,OverflowError):
        raise ValueError('优化轨迹格式异常，请重新选择原始日志。') from None
    finally:
        _GATE.release()

