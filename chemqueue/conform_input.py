"""Bounded, read-only imports of one complete conformer per selected file."""
import hashlib
import math
import re
import threading
from types import SimpleNamespace

import chem
import energy
import ester_local
import matrix_evidence
import quality
import transition
import vibration

_IO = threading.Lock()
_END = re.compile(r'^[ \t]*(Normal termination of Gaussian\b|\**[ \t]*ORCA TERMINATED NORMALLY\b)[^\n]*', re.I | re.M)
_COUNT = re.compile(r'^[ \t]*(?:NAtoms[ \t]*=|Number of atoms[ \t]*\.{2,})[ \t]*([0-9]{1,7})\b', re.I | re.M)
_IDS = re.compile(r'^[ \t]*(\d+)[ \t]+[-+]?\d+[ \t]+', re.M)
_FREQ = re.compile(r'\b(?:freq|numfreq|anfreq)\b', re.I)


def _suffix(name):
    if (not isinstance(name, str) or not name.strip() or len(name) > 512
            or not name.rpartition('.')[0] or re.search(r'[/\\:\x00-\x1f\x7f\ud800-\udfff]', name)):
        raise ValueError('请使用不含路径的文件名。')
    return transition._suffix(name)


def _atoms(atoms):
    transition._validate(atoms)
    for i,a in enumerate(atoms):
        if any(math.dist(a[1:],atoms[j][1:]) <= 0.35 for j in range(i)):
            raise ValueError('结构中存在重叠或过近原子，请核对坐标及单位。')
    return atoms


def _last_table(text, program):
    # chem.analyze intentionally falls back to a previous complete orientation
    # in live previews. A structure paired with the final energy must not.
    first = last = None
    for header in quality._GEOM.finditer(text):
        first, last = first or header, header
    if last is None:
        raise ValueError('没有找到以 Å 为单位的完整坐标表。')
    orca = program == 'ORCA'

    def table(marker):
        block = text[marker.start():marker.start()+150000]
        if marker.group().strip().lower().startswith('cartesian') != orca:
            raise ValueError('日志中的程序与坐标格式不匹配。')
        rows = chem._geometry(block.splitlines(), 0, orca)
        if not rows or len(rows)>512:
            raise ValueError('坐标表不完整或超过 512 个原子。')
        if not orca:
            ids = (m[1] for m in _IDS.finditer(block))
            if any(next(ids,None) != str(i+1) for i in range(len(rows))):
                raise ValueError('坐标表原子编号不连续。')
        return rows

    atoms = table(last)
    if first != last and [a[0] for a in table(first)] != [a[0] for a in atoms]:
        raise ValueError('首末结构的原子数或元素顺序不一致。')
    if any(int(m[1]) != len(atoms) for m in _COUNT.finditer(text)):
        raise ValueError('末态坐标数与日志记录的原子数不一致。')
    return _atoms(atoms)


def _log(name, raw, text):
    start = quality._START.search(text)
    if start and quality._START.search(text,start.end()):
        raise ValueError('日志存在多次启动，请单独导入目标计算。')
    if chem._ERROR.search(text) or quality._OPT_STOP.search(text):
        raise ValueError('日志含异常终止或优化未收敛标记。')
    end = None
    for end in _END.finditer(text):
        pass
    if not end:
        raise ValueError('未确认日志正常结束，请提供完整日志。')
    orca = 'orca' in end[1].lower()
    tail = text[end.end():].strip()
    if tail and not (orca and re.fullmatch(r'TOTAL RUN TIME[^\n]*',tail,re.I)):
        raise ValueError('终止标记后还有内容，请单独提供目标计算的完整日志。')
    if orca:
        route = ' '.join(m[1].split('#',1)[0] for line in re.finditer(r'(?m)^[ \t]*(?:\||!)[^\n]*',text)
                         if (m:=chem._ORCA_ROUTE.match(line.group().strip())))
    else:
        route = next(vibration.routes(text),'')
    if not route:
        raise ValueError('未找到计算关键词，请确认日志开头完整。')
    target = quality._target(route)
    if (target or chem._STEP.search(text)) and not matrix_evidence._OPT_DONE.search(text):
        raise ValueError('优化日志缺少明确的收敛标记，请核实末态。')
    atoms = _last_table(text, 'ORCA' if orca else 'Gaussian')
    # Keep exactly the same convention, correction checks, and raw fingerprint
    # as the reaction profile importer (including automatic Opt Freq links).
    src = energy._parse(name,raw)['source']
    if src['issue']:
        raise ValueError(src['issue']+'。请核对完整日志。')
    if (_FREQ.search(route) or src['gibbs'] is not None) and not src['freqOK']:
        raise ValueError('频率表缺失或不完整，无法核实该构象。')
    notes=[]
    if src['freqOK']:
        n = len(src['imaginary'])
        if n > 1 or (target and n != int(target=='ts')):
            raise ValueError('虚频数与驻点类型不符，请先质检并核实结构。')
        role = 'ts' if n else 'min'
        if not target:
            notes.append('按频率表初判驻点类型，未核对独立优化的收敛与结构对应。')
        if n:
            notes.append('含一个虚频，需人工确认振型及反应方向。')
    else:
        role = target or 'unknown'
        if not target:
            notes.append('没有优化和完整频率证据，仅作输入几何与电子能参考。')
    notes.extend(src['warnings'])
    return dict(atoms=atoms,source=src,role=role,notes=notes,
                charge=src['charge'],multiplicity=src['multiplicity'])


def parse(name,raw):
    ext = _suffix(name)
    if not isinstance(raw,(bytes,bytearray)):
        raise ValueError('请使用原始计算文本。')
    text = transition._decode(raw)
    if ext in ('log','gout','out'):
        result = _log(name,raw,text)
    else:
        if ext == 'xyz':
            deck = dict(xyz=ester_local._xyz(text.lstrip()),charge=None,spin=None)
        else:
            deck = ester_local.parse_deck(text)
        atoms = _atoms(transition._xyz_frames(deck['xyz'])[0]['atoms'])
        result = dict(atoms=atoms,source=None,role='unknown',charge=deck['charge'],
                      multiplicity=deck['spin'],notes=['仅含几何结构，未核实优化收敛、驻点类型及能量。'])
    result.update(name=name,sha256=hashlib.sha256(raw).hexdigest())
    return result


def _archive(s,b):
    extra={'stage','sha256','batch','folder','manifest'} if 'stage' in b else set()
    if (s.app.demo or not b.get('user') or not b.get('id') or 'runKey' not in b
            or set(b)-{'op','user','id','runKey'}-extra or any(not isinstance(b.get(k),str) for k in extra)):
        raise ValueError('请从项目中的真实作业选择来源。')
    def lookup():
        j = s.job_record(b)
        if (j['active'] or j['flag']!='normal' or j['report'].get('status')!='normal'
                or j.get('exitStatus') not in (None,0)):
            raise ValueError('请选择已离队且正常结束的作业。')
        return j['report'].get('path') or ''
    path=lookup()
    if not path or _suffix(path.rsplit('/',1)[-1]) not in ('log','gout','out'):
        raise ValueError('未找到原作业对应的计算日志。')
    # _remote revalidates account, job instance, unique path, recorded size,
    # mtime and server file identity before and after the bounded chunk read.
    if extra:
        import pair_remote
        name,raw=pair_remote.read_conformer(s,b)
    else:
        name,raw=transition._remote(s,dict(b,path=path))
    item=parse(name,raw)
    if lookup()!=path:
        raise ValueError('原作业已变化，请刷新后重新选择。')
    item['source'].update(origin='作业日志',job={k:b[k] for k in ('user','id','runKey')})
    return dict(item=item)


def handle(s,op,b):
    if not _IO.acquire(False):
        raise ValueError('正在读取另一份构象文件，请稍后重试。')
    try:
        if op=='cfArchive':
            return _archive(s,b)
        if op!='cfUpload':
            raise ValueError('不支持的构象导入操作。')
        if not b.get('token'):
            _suffix(b.get('name'))
        # Separate upload slots prevent a token for an unrelated import from
        # ever completing a conformer or vice versa.
        if not hasattr(s,'conform_upload'):
            s.conform_upload=SimpleNamespace()
        try:
            return transition._local(s.conform_upload,b,lambda n,raw:dict(item=parse(n,raw)))
        except (KeyError,TypeError,OverflowError):
            raise ValueError('构象文件分块无效，请重新选择。') from None
    finally:
        _IO.release()

