"""Construct explicit Gaussian checkpoint handoffs in a single PBS allocation."""
import json
import math
import re

try:
    from .chem import _ELEMENTS
except ImportError:
    from chem import _ELEMENTS

_NUM = re.compile(r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eEdD][-+]?\d{1,3})?')
_LEVEL = re.compile(r'([a-z][a-z0-9_+.-]*(?:\([a-z0-9,]+\))?)/'
                    r'([a-z0-9][a-z0-9_+.*-]*(?:\([a-z0-9,+*-]+\))?)')
_ANCILLARY = ('scf','integral','int','grid','empiricaldispersion','empdisp','scrf','nosymm',
              'nosymmetry','symmetry','pop','density','stable','gfinput','gfprint','output',
              '5d','6d','7f','10f','pressure','temperature','scale','maxdisk','polar')
_READ = re.compile(r'\b(?:read\w*|cards?|gen(?:ecp)?|chkbasis|oldchk|external|allcheck|chk|'
                   r'genchk|restart|qst[23]|modredundant|addredundant|rcfc|irc|scan|oniom|'
                   r'counterpoise|optimize|saddle|include|fragment|generic|zmatrix|only|mix)\b')
_NAMES = {'opt':'结构优化','freq':'频率核验','sp':'单点能'}


def _route(value, initial=False):
    """Only permit an explicit method/basis and self-contained job options."""
    if not isinstance(value,str) or not value.strip() or len(value)>800:
        raise ValueError('请逐步指定方法、基组及所需的计算选项。')
    if initial:
        value=re.sub(r'^#(?:[pnt](?=\s))?\s*','',value,flags=re.I)
    elif len(value)>200:
        raise ValueError('频率和单点路线分别限 200 个字符。')
    if not re.fullmatch(r'[a-zA-Z0-9 _(),.+*/=\t-]+',value) or value.count('/')!=1:
        raise ValueError('请为每步明确给出单个方法/基组，后续步骤无需填写 # 或任务类型。')
    route=re.sub(r'\s*([=,/])\s*',r'\1',value.lower().strip())
    if _READ.search(route):
        raise ValueError('此模板不支持读取外部数据、复杂约束、多结构或自定义基组。')
    opt=level=None
    connectivity=False
    for token in route.split():
        pair=_LEVEL.fullmatch(token)
        if pair:
            if pair[1].split('(')[0] in ('external','opt','freq','sp','geom','guess','oniom','irc','td'):
                raise ValueError('请明确给出方法/基组。')
            level=token
            continue
        kw=re.fullmatch(r'([a-z0-9]+)(?:=?\(([a-z0-9_+.,=*-]+)\)|=([a-z0-9_+.*-]+))?',token)
        if not kw:
            raise ValueError('请检查路线选项的拼写和括号。')
        key=kw[1]
        if initial and key=='opt' and opt is None:
            opt=(kw[2] or kw[3] or '').split(',')
            for term in opt:
                if term and not re.fullmatch(
                        r'ts|calcfc|calcall|noeigentest|eigentest|tight|verytight|cartesian|'
                        r'redundant|gdiis|gediis|rfo|no(?:micro|trustupdate)|'
                        r'(?:maxcycles?|maxstep|recalcfc|maxpoints)=[1-9][0-9]*',term):
                    raise ValueError('优化选项不适合自动交接，请使用独立的标准 Opt 或 Opt=(TS,CalcFC) 等路线。')
        elif initial and token=='geom=connectivity':
            connectivity=True
        elif key not in _ANCILLARY or key=='stable' or re.search(r'\b(?:opt|freq|sp|geom|guess)\b',token):
            raise ValueError('不支持路线参数 '+key[:32]+'。首步只做优化，后续只填方法、基组和自包含的计算选项。')
    if not level or (initial and opt is None):
        raise ValueError('首步需要显式 Opt，所有步骤均需明确方法和基组。')
    return ('ts' if opt and 'ts' in opt else 'min'),connectivity


def _number(s):
    return bool(_NUM.fullmatch(s) and math.isfinite(float(s.lower().replace('d','e'))))


def _geometry(blocks,connectivity):
    if len(blocks)!=3+int(connectivity):
        raise ValueError('请使用包含标题、电荷与多重度、笛卡尔坐标的独立优化输入。')
    atoms=blocks[2].splitlines()
    if not 3<=len(atoms)<=10000 or not re.fullmatch(r'\s*[-+]?\d+\s+[1-9]\d*\s*',atoms[0]):
        raise ValueError('请核对电荷、多重度及原子数，频率核验至少需要两个原子。')
    for index,line in enumerate(atoms[1:],1):
        fields=line.split()
        if (len(fields) not in (4,5) or len(fields)==5 and fields[1]!='0'
                or not (fields[0].capitalize() in _ELEMENTS[1:] or
                        fields[0].isdigit() and 0<int(fields[0])<len(_ELEMENTS))
                or not all(_number(v) for v in fields[-3:])):
            raise ValueError('需要元素和三列笛卡尔坐标，不支持冻结原子、虚原子或坐标变量。')
        # Gaussian may interpret an integer X as the optional freeze code.
        # Leave the element, any explicit zero freeze code and whitespace intact.
        for match in reversed(list(re.finditer(r'\S+',line))[-3:]):
            if re.fullmatch(r'[+-]?[0-9]+',match[0]):
                line=line[:match.end()]+'.0'+line[match.end():]
        atoms[index]=line
    if connectivity:
        rows=blocks[3].splitlines()
        if len(rows)!=len(atoms)-1:
            raise ValueError('Geom=Connectivity 键连表与原子数不符。')
        for i,line in enumerate(rows,1):
            fields=line.split()
            if (not len(fields)%2 or fields[0]!=str(i) or
                    any(not v.isdigit() or not 0<int(v)<len(atoms) for v in fields[1::2]) or
                    any(not _number(v) for v in fields[2::2])):
                raise ValueError('请核对 Geom=Connectivity 键连表。')
    return '\n'.join(atoms)


def prepare(d):
    """Called after batch._input, so inherited resource lines are already checked."""
    try:
        spec=json.loads(d['pipeline'])
    except (KeyError,TypeError,ValueError,RecursionError):
        raise ValueError('多步计算配置无效。') from None
    if (not isinstance(spec,dict) or set(spec)-{'target','end','freq','sp'} or
            spec.get('target') not in ('min','ts') or spec.get('end') not in ('freq','sp')):
        raise ValueError('请选择稳定态或过渡态，以及最后的计算步骤。')
    steps=['opt','freq']+(['sp'] if spec['end']=='sp' else [])
    for key in steps[1:]:
        _route(spec.get(key))
    raw=d['content']
    if re.search(r'(?im)^\s*--\s*link1\s*--',raw):
        raise ValueError('多步模板需要单段优化输入，不能包含 Link1。')
    lines=raw.splitlines()
    resources=[]
    chk=None
    first=0
    for line in lines:
        if not line.lstrip().startswith('%'):
            break
        first+=1
        k,_,v=line.strip()[1:].partition('=')
        k=k.lower().strip()
        if k=='chk' and chk is None:
            chk=v.strip()
        elif k in ('mem','nproc','nprocshared'):
            resources.append(line)
        else:
            raise ValueError('仅允许一个本目录的 %Chk 和已核对的资源设置。')
    blocks=re.split(r'\n(?:[ \t]*\n)+','\n'.join(lines[first:]).strip())
    target,connectivity=_route(' '.join(blocks[0].splitlines()),True)
    if target!=spec['target']:
        raise ValueError('指定的驻点类型与原始 Opt 路线不符。请核对 Opt 或 Opt=(TS,CalcFC) 选项。')
    coordinates=_geometry(blocks,connectivity)
    d['coordinateFix']=coordinates!=blocks[2]
    if d['coordinateFix']:
        after_title=re.split(r'\n(?:[ \t]*\n)+',raw,maxsplit=2)[-1]
        if not after_title.startswith(blocks[2]):
            raise ValueError('无法安全定位坐标段，请核对输入中的空行。')
        start=len(raw)-len(after_title)
        raw=raw[:start]+coordinates+raw[start+len(blocks[2]):]
    name=d['name']
    if not chk:
        chk=name+'.opt.chk'
        raw='%Chk='+chk+'\n'+raw
    if chk.lower() in (name.lower()+'.freq.chk',name.lower()+'.sp.chk'):
        raise ValueError('首步 %Chk 与后续步骤文件名冲突，请改名。')
    stages=[dict(key='opt',label=_NAMES['opt'],input=d['input'],content=raw,log=name+'.opt.log',
                 chk=chk,previous='')]
    for key in steps[1:]:
        previous=stages[-1]['chk']
        stem=name+'.'+key
        route='#p '+spec[key].strip()+' '+('Freq' if key=='freq' else 'SP')+' Geom=AllCheck'
        text='\n'.join(['%OldChk='+previous,'%Chk='+stem+'.chk']+resources+[route,'',''])
        stages.append(dict(key=key,label=_NAMES[key],input=stem+'.gjf',content=text,
                           log=stem+'.log',chk=stem+'.chk',previous=previous))
    d.update(content=raw,stages=stages)
