"""Single-coordinate relaxed scans. No input editing, job submission or remote writes."""
import hashlib
import math
import re
import threading
from types import SimpleNamespace

import chem
import transition
from energy_math import _UNITS

_GATE=threading.Lock()
_NUM=chem._FLOAT
_ENERGY=re.compile(chem._ENERGY.pattern+r'(?=\s|$)',re.I)
_MAX=1500
_GSCAN=re.compile(r'(?im)^[ \t]*([BAD])\s+((?:\d{1,5}[ \t]+){2,4})S[ \t]+(\d{1,6})[ \t]+('+_NUM+r')(?=\s|$)')
_GFIELD=re.compile(r'(?im)^[ \t]*!\s*\w+\s+([RAD])\(([\d, ]+)\)[ \t]+\S+[ \t]+Scan\s*!')
_GSTEP=re.compile(r'\bStep number\s+\d+.*?\bon scan point\s+(\d{1,6})\s+out of\s+(\d{1,6})\b',re.I)
_OSTEP=re.compile(r'\bRELAXED SURFACE SCAN STEP\s+(\d{1,6})\b',re.I)
_OFIELD=re.compile(r'(?im)\b(Bond|Distance|Angle|Dihedral)\s*\(\s*([\d, ]+)\)\s*:\s*('+_NUM+r')')
_OROUTE=re.compile(r'(?im)^[ \t]*(?:\|\s*\d+>\s*)?([BAD])\s+((?:\d+[ \t]+){1,3}\d+)\s*=\s*('+_NUM+r')\s*,\s*('+_NUM+r')\s*,\s*(\d{1,6})')
_TYPES={'B':2,'D':4,'A':3,'R':2,'BOND':2,'DISTANCE':2,'ANGLE':3,'DIHEDRAL':4}


def _definition(match,orca=False):
    ids=[int(i)+int(orca) for i in re.findall(r'\d+',match[2])]
    if len(set(ids))!=len(ids) or not all(1<=i<=512 for i in ids) or len(ids)!=_TYPES[match[1].upper()]:
        raise ValueError('扫描原子编号无效，请核对一维定义。')
    return ids


def _atoms(lines,i,orca=False):
    # Never use the preceding geometry when this orientation was truncated.
    rows=[]
    for line in lines[i+1:i+522]:
        val=line.strip()
        if not val or val.startswith('---') or orca and val.startswith('>'):
            if rows:
                break
            continue
        fields=val.split()
        if orca:
            if len(fields)!=4:
                return []
            element=chem._symbol(fields[0])
        else:
            if not rows and val.lower().startswith(('center ','number ')):
                if re.search(r'\bBohrs?\b',val,re.I):
                    return []
                continue
            if len(fields) not in (5,6) or fields[0]!=str(len(rows)+1):
                return []
            element=chem._symbol(fields[1])
        xyz=[chem._num(v) for v in fields[-3:]]
        if not element or None in xyz or len(rows)>=512:
            return []
        rows.append([element]+xyz)
    else:
        return []
    try:
        return transition._validate(rows)
    except ValueError:
        return []


def _point(index,atoms=None,energy=None,converged=False,target=None):
    if not 1<=index<=_MAX:
        raise ValueError('仅支持 1 至 1500 个一维扫描点。')
    return dict(index=index,atoms=atoms or [],energy=energy,converged=converged,target=target)


def _gaussian(text):
    specs=list(_GSCAN.finditer(text))
    labels=list(_GFIELD.finditer(text))
    if len(specs)>1 or not (specs or labels):
        raise ValueError('请提供含一条 B、A 或 D 扫描定义的 Gaussian 弛豫扫描日志。')
    ids=_definition((specs or labels)[0])
    if any(_definition(m)!=ids for m in labels):
        raise ValueError('发现不同扫描坐标，暂不支持多维扫描。')
    stride=chem._num(specs[0][4]) if specs else None
    count=int(specs[0][3])+1 if specs else None
    lines=text.splitlines()
    points=[]
    geom=energy=None
    current=None
    level=None
    for i,line in enumerate(lines):
        textline=line.strip()
        if textline.lower() in ('standard orientation:','input orientation:','z-matrix orientation:'):
            current=None
            geom=i
            energy=None
        elif textline.startswith('SCF Done:'):
            current=None
            m=_ENERGY.match(textline)
            if m:
                if level and level!=m[1].strip():
                    raise ValueError('扫描中的 SCF 能量类型发生变化。')
                level=m[1].strip()
            energy=chem._num(m[3]) if m else None
        elif textline.lower().startswith('step number'):
            m=_GSTEP.search(line)
            if m:
                n,total=int(m[1]),int(m[2])
                if count is None:
                    count=total
                if total!=count or n>total or points and points[-1]['index']>n:
                    raise ValueError('扫描步号或总点数冲突，请分开导入每个方向。')
                p=_point(n,_atoms(lines,geom) if geom is not None else [],energy)
                if points and n==points[-1]['index'] and not points[-1]['converged']:
                    points[-1]=p
                else:
                    points.append(p)
                current=p
            else:
                current=None
            energy=geom=None
        elif textline.startswith('Optimization completed') and current is not None:
            current['converged']=True
            current=None
        elif textline.startswith('Optimization stopped'):
            current=None
    return points,ids,count,stride,'Gaussian · SCF'


def _orca(text):
    marks=list(_OSTEP.finditer(text))
    if not marks or len(marks)>_MAX:
        raise ValueError('请提供含 RELAXED SURFACE SCAN STEP 的 ORCA 一维扫描日志。')
    specs=list(_OROUTE.finditer(text,0,marks[0].start()))
    if len(specs)>1:
        raise ValueError('只支持一条 ORCA 扫描坐标。')
    ids=_definition(specs[0],True) if specs else None
    count=int(specs[0][5]) if specs else None
    stride=None
    if count and count>1:
        start,end=map(chem._num,(specs[0][3],specs[0][4]))
        if None not in (start,end):
            stride=(end-start)/(count-1)
    points=[]
    for k,mark in enumerate(marks):
        n=int(mark[1])
        if points and points[-1]['index']>n or count and n>count:
            raise ValueError('ORCA 步号冲突，请分开导入每个方向。')
        block=text[mark.end():marks[k+1].start() if k+1<len(marks) else len(text)]
        fields=list(_OFIELD.finditer(block[:780]))
        target=None
        if len(fields)>1:
            raise ValueError('检测到多条扫描坐标。')
        if fields:
            positions=_definition(fields[0],True)
            # A full reversal preserves the bond, the angle centre and the
            # signed dihedral. A permutation or cyclic shift need not.
            if ids and positions!=ids and positions!=ids[::-1]:
                raise ValueError('扫描坐标编号发生变化。')
            ids=ids or positions
            target=chem._num(fields[0][3])
        converged=False
        geom=None
        energy=None
        lines=block.splitlines()
        for i,line in enumerate(lines):
            val=line.strip().upper()
            if 'THE OPTIMIZATION HAS CONVERGED' in val:
                converged=True
                # Do not reuse the last optimization cycle on a truncated step.
                geom=energy=None
            elif 'DID NOT CONVERGE' in val or 'HAS NOT CONVERGED' in val:
                converged=False
            elif 'FINAL ENERGY EVALUATION AT THE STATIONARY POINT' in val:
                geom=energy=None
            elif val.startswith('CARTESIAN COORDINATES (ANG'):
                geom=i
                energy=None
            elif val.startswith('FINAL SINGLE POINT ENERGY'):
                m=_ENERGY.match(val)
                energy=chem._num(m[3]) if m else None
            elif 'RELAXED SURFACE SCAN DONE' in val:
                break
        points.append(_point(n,_atoms(lines,geom,True) if geom is not None else [],energy,converged,target))
    return points,ids,count,stride,'ORCA · FINAL SINGLE POINT ENERGY'


def process(points,ids,count,stride,program):
    from trajectory import measure
    if not points or not ids:
        raise ValueError('未能识别一维弛豫扫描的步号和坐标定义。')
    total=count or points[-1]['index']
    if not 1<=total<=_MAX or len(points)>_MAX:
        raise ValueError('扫描过长，最多解析 1500 点。')
    if stride is not None and (not 1e-10<abs(stride)<=360 or len(ids)==4 and abs(stride)>=180):
        raise ValueError('扫描步长无效或二面角方向有歧义。')
    padded=[]
    previous=0
    for p in points:
        padded.extend(_point(i) for i in range(previous+1,p['index']))
        padded.append(p)
        previous=p['index']
    padded.extend(_point(i) for i in range(previous+1,total+1))
    if len(padded)>_MAX or sum(len(p['atoms']) for p in points)>160000:
        raise ValueError('扫描体积过大，请拆分后逐份打开。')
    last=None
    symbols=None
    valid=[]
    for p in padded:
        atoms=p['atoms']
        if atoms:
            sequence=tuple(a[0] for a in atoms)
            if symbols is None:
                symbols=sequence
            if sequence!=symbols:
                raise ValueError('扫描中原子数或元素顺序发生变化。')
        value=measure(atoms,ids)
        x=value
        if value is not None:
            if len(ids)==4 and last:
                anchor=last['x']+(stride or 0)*(p['index']-last['index'])
                x+=360*round((anchor-value)/360)
        label=('缺失结构' if not atoms else '坐标未定义' if value is None else '未确认收敛' if not p['converged']
               else '能量缺失' if p['energy'] is None else '已收敛')
        ok=label=='已收敛'
        p.update(value=value,x=x,ok=ok,label=label,peak=False,link=False,relative=None)
        if ok:
            last=p
            valid.append(p['energy'])
    if not any(p['value'] is not None for p in padded):
        raise ValueError('扫描坐标与结构不匹配或几何退化。')
    zero=min(valid) if valid else None
    for i,p in enumerate(padded):
        if not p['ok']:
            continue
        p['relative']=(p['energy']-zero)*_UNITS['kcal/mol']
        if i:
            prev=padded[i-1]
            if prev['ok'] and prev['index']+1==p['index']:
                dx=p['x']-prev['x']
                p['link']=abs(dx)>1.e-6 and (stride is None or (
                    dx*stride>0 and abs(dx-stride)<=max(.002 if len(ids)==2 else .08,abs(stride)*.45)))
    for i in range(1,len(padded)-1):
        left,p,right=padded[i-1:i+2]
        if p['link'] and right['link'] and (p['x']-left['x'])*(right['x']-p['x'])>0:
            p['peak']=p['energy']>max(left['energy'],right['energy'])+1.e-10
    return dict(points=padded,ids=ids,unit='Å' if len(ids)==2 else '°',zero=zero,program=program,
                stride=stride,valid=len(valid),peaks=sum(p['peak'] for p in padded))


def parse(name,raw):
    if transition._suffix(name) not in ('log','out','gout') or not 0<len(raw)<=transition.LIMIT:
        raise ValueError('请提供不超过 48 MiB 的 Gaussian 或 ORCA 日志。')
    text=transition._decode(raw)
    if _OSTEP.search(text):
        parsed=_orca(text)
    else:
        parsed=_gaussian(text)
    return dict(process(*parsed),sha256=hashlib.sha256(raw).hexdigest(),name=name,example=False)


def _example(reverse):
    # Idealized four-centre model along a dihedral. Both energies and geometry are illustrative.
    points=[]
    for i in range(13):
        n=12-i if reverse else i
        theta=math.radians(n*30)
        atoms=[['H',-.48,.84,0],['O',0.,0.,0.],['O',1.46,0.,0.],['H',1.94,.84*math.cos(theta),.84*math.sin(theta)]]
        e=-150.+(.004+.003*math.cos(2*theta)+.0008*math.cos(theta)+(.00025*math.sin(theta) if reverse else 0))
        if reverse and i==3:
            continue
        points.append(_point(i+1,atoms,e,not (reverse and i==5)))
    return dict(process(points,[1,2,3,4],13,-30. if reverse else 30.,'教学示例 · 模拟能量'),
                name='HOOH · '+('反扫' if reverse else '正扫'),sha256='',example=True)


def handle(s,op,b):
    if op=='scanExample':
        return [_example(False),_example(True)]
    if not _GATE.acquire(False):
        raise ValueError('正在读取另一份扫描，请稍后再试。')
    try:
        if op=='scanRemote':
            return dict(result=parse(*transition._remote(s,b)))
        if op=='scanUpload':
            if not hasattr(s,'scan_upload'):
                s.scan_upload=SimpleNamespace()
            return transition._local(s.scan_upload,b,lambda n,raw:dict(result=parse(n,raw)))
        raise ValueError('无效的扫描请求。')
    finally:
        _GATE.release()

