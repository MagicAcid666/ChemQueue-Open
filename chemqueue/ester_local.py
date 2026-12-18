"""Hand off scientific files to the installed Windows Ester Studio launcher."""
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import secrets
import stat
import subprocess
import threading

try:
    from .chem import _ELEMENTS
except ImportError:
    from chem import _ELEMENTS

from profiles import DATA as ROOT, local_tool
EXE = local_tool('ESTER','Ester-Studio.exe')
_PICK_LOCK = threading.Lock()
_SCIENCE = ('.gjf', '.com', '.inp', '.log', '.out', '.fch', '.fchk', '.xyz',
            '.extxyz', '.mol', '.sdf', '.pdb', '.cif', '.vasp', '.poscar',
            '.hess', '.molden', '.input', '.restart')
_OPENABLE = _SCIENCE + ('.es', '.sciyue')
_WRITABLE = ('.gjf', '.com', '.xyz', '.log', '.out', '.inp')
_MAX_TEXT = 16 * 1024 * 1024
_NUM = re.compile(r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[dDeE][-+]?\d{1,3})?', re.ASCII)
_SCRIPT = re.compile(
    r'^\s*(?:#!|@?echo(?:\s|$)|@?rem\s|@?(?:cmd|powershell|pwsh)(?:\.exe)?\s|'
    r'(?:bash|sh|wscript|cscript|start-process|invoke-expression|iex|python\d*)\s|'
    r'<(?:!doctype|html|script|svg)\b|-----BEGIN .*PRIVATE KEY)', re.I | re.M)


def _configured():
    path = os.environ.get('CHEMQUEUE_OPEN_ESTER')
    return bool(path and os.path.isabs(path) and EXE.is_file())


def _status():
    if not _configured():
        return dict(installed=False, version='', path='')
    folder = EXE.parent
    version = ''
    for manifest in (folder / 'runtime' / 'resources' / 'app' / 'package.json',
                     folder / 'installation-source.json'):
        try:
            val = json.loads(manifest.read_text(encoding='utf-8-sig')).get('version')
            if isinstance(val, str) and re.fullmatch(r'[0-9A-Za-z.+_-]{1,48}', val):
                version = val
                break
        except (AttributeError, OSError, ValueError):
            continue
    return dict(installed=True, version=version, path=str(EXE))


def _require_es():
    if not _configured():
        raise ValueError('请设置 CHEMQUEUE_OPEN_ESTER 指向原版 Ester Studio 可执行文件的绝对路径。')


def _launch(source=None):
    _require_es()
    argv = [str(EXE)]
    if source is not None:
        argv.append(str(source))
    try:
        subprocess.Popen(argv, cwd=str(EXE.parent), shell=False, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        raise ValueError('无法启动 Ester Studio。' +
                         (' 可在 ES 中手动打开 ' + str(source) if source else '')) from None
    return dict(path=str(source or EXE),
                message='已发送至 Ester Studio，请在其窗口确认导入。' if source else '已请求启动 Ester Studio。')


def _pick():
    import sys
    if sys.platform=='darwin':
        import mac_dialogs
        return mac_dialogs.choose('file',title='ChemQueue · 选择结构或计算文件')
    with _PICK_LOCK:
        try:
            import tkinter
            from tkinter import filedialog
            parent = tkinter.Tk()
            try:
                parent.withdraw()
                parent.attributes('-topmost', True)
                return filedialog.askopenfilename(
                    parent=parent, title='ChemQueue · 选择文件交给 Ester Studio',
                    filetypes=[('ES 项目与计算文件', tuple('*'+x for x in _OPENABLE)+('*.com.txt',)),
                               ('Ester Studio 项目', '*.es'),
                               ('Gaussian / ORCA', ('*.gjf', '*.com', '*.com.txt', '*.inp', '*.log', '*.out', '*.fch', '*.fchk')),
                               ('分子结构', ('*.xyz', '*.extxyz', '*.mol', '*.sdf', '*.pdb', '*.cif'))])
            finally:
                parent.destroy()
        except Exception:
            raise ValueError('无法打开系统文件选择窗口，请核对本机桌面环境。') from None


def _text(value):
    if not isinstance(value, str) or not value.strip() or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]', value):
        raise ValueError('请选择非空的计算化学文本文件。')
    if len(value) > _MAX_TEXT or len(value.encode('utf-8')) > _MAX_TEXT:
        raise ValueError('转换文本最多 16 MiB。大型结果可通过本地文件选择器打开。')
    raw = value.lstrip('\ufeff').replace('\r\n', '\n').replace('\r', '\n')
    if _SCRIPT.search(raw):
        raise ValueError('不能将脚本、网页或私钥作为计算文件发送。')
    return raw


def _atom(line, gaussian=False):
    cols = line.split()
    if gaussian and len(cols) == 5 and cols[1] in ('0', '-1'):
        cols.pop(1)
    if len(cols) != 4 or not all(_NUM.fullmatch(x) for x in cols[1:]):
        raise ValueError('仅支持逐行列出元素及三个数值的笛卡尔坐标。')
    element = cols[0].capitalize()
    if re.fullmatch(r'[0-9]{1,3}', element) and 0 < int(element) < len(_ELEMENTS):
        element = _ELEMENTS[int(element)]
    if element not in _ELEMENTS[1:]:
        raise ValueError('坐标包含无法识别的元素或虚原子。')
    xyz = [x.replace('D', 'E').replace('d', 'e') for x in cols[1:]]
    if not all(math.isfinite(float(x)) for x in xyz):
        raise ValueError('原子坐标超出可用范围。')
    return ' '.join([element] + xyz)


def _xyz(raw):
    lines = raw.rstrip().splitlines()
    if not lines or not re.fullmatch('[1-9][0-9]{0,5}', lines[0].strip()):
        raise ValueError('标准 XYZ 第一行应为原子数。')
    if len(lines) != int(lines[0]) + 2:
        raise ValueError('请使用单帧 XYZ，包含原子数、注释行和对应数量的原子坐标。')
    return '\n'.join([lines[0].strip(), lines[1]] + [_atom(x) for x in lines[2:]]) + '\n'


def parse_deck(text):
    """Read one explicit Gaussian Cartesian geometry. spin is multiplicity."""
    raw = _text(text).strip()
    if re.search(r'(?im)^\s*--link1--\s*$', raw):
        raise ValueError('多步 Link1 输入请先选取其中一个单独的几何结构。')
    sections = re.split(r'\n[ \t]*\n(?:[ \t]*\n)*', raw)
    if len(sections) != 3:
        raise ValueError('只支持独立笛卡尔输入，不推断连接表、附加段或内坐标。')
    header, title, molecule = sections
    route = header.strip().splitlines()
    while route and route[0].lstrip().startswith(('%', '!')):
        route.pop(0)
    if not route or not route[0].strip().startswith('#'):
        raise ValueError('Gaussian 输入缺少计算路线。')
    flat = ''.join(''.join(route).lower().split())
    if re.search(r'units(?:=)?\(?[^( ]*(?:bohr|a\.?u\.?)|geom[=(].*?(?:connectivity|check|zmatrix)|oniom|external', flat):
        raise ValueError('仅支持以 Å 为单位的独立笛卡尔结构。')
    rows = molecule.splitlines()
    if len(rows) < 2 or not re.fullmatch(r'[+-]?[0-9]{1,4}\s+[1-9][0-9]{0,3}', rows[0].strip()):
        raise ValueError('请输入一组整数电荷和正整数自旋多重度。')
    charge, spin = map(int, rows[0].split())
    atoms = [_atom(row, gaussian=True) for row in rows[1:]]
    return dict(xyz='\n'.join([str(len(atoms)), ' '.join(title.split())] + atoms) + '\n',
                charge=charge, spin=spin)


def _validated(name, text, structure=False):
    if (not isinstance(name, str) or not name or len(name)>180 or name.startswith('.')
            or name.rstrip(' .')!=name or re.search(r'[<>:"/\\|?*\x00-\x1f\x7f\ud800-\udfff]', name)
            or PureWindowsPath(name).is_reserved()):
        raise ValueError('请输入单个文件名，不要包含路径或系统保留字符。')
    ext = '.xyz' if structure else PureWindowsPath(name).suffix.lower()
    if ext not in _WRITABLE:
        raise ValueError('文本交接支持 .xyz、.gjf、.com、.inp、.log 和 .out。')
    raw = _text(text)
    if ext == '.xyz':
        raw = _xyz(raw)
    elif ext in ('.gjf', '.com'):
        if not re.match(r'^\s*(?:[!%][^\n]*\n\s*)*#[^\n]*[a-zA-Z]', raw):
            raise ValueError('文件中未找到 Gaussian 计算路线。')
        ext = '.gjf'
    elif ext == '.inp':
        if not re.search(r'(?im)^\s*(?:![A-Za-z ]|\*\s*xyz\b|%(?:pal|scf|geom)\b)', raw):
            raise ValueError('未识别 ORCA 输入。')
    elif not re.search(r'(?im)Gaussian|ORCA|SCF Done:|Standard orientation:|Frequencies\s+--|FINAL SINGLE POINT ENERGY|Error termination|O\s+R\s+C\s+A', raw):
        raise ValueError('未识别 Gaussian 或 ORCA 结果。')
    stem = re.sub(r'[^\w.-]+', '_', PureWindowsPath(name).stem).strip('._')[:75]
    return stem or 'structure', ext, raw


def _exchange(stem, ext, raw):
    _require_es()
    folder = ROOT / 'local' / 'exchange'
    try:
        for p in (folder.parent, folder):
            p.mkdir(exist_ok=True)
            if p.resolve() != p:
                raise ValueError('交接目录不能是链接或重定向目录。')
        path = folder / (stem + '-' + secrets.token_hex(10) + ext)
        with path.open('xb') as f:
            f.write(raw.encode('utf-8'))
    except OSError:
        raise ValueError('无法在本机新建 ES 交接副本，请检查目录和磁盘空间。') from None
    return _launch(path)


def _existing(path, *, project=False):
    if (not isinstance(path, Path) or not path.is_absolute() or str(path).startswith(('\\\\', '//'))
            or ':' in path.name or path.is_symlink()):
        raise ValueError('请选择本机已有的普通文件。')
    ext = path.suffix.lower()
    com_copy = path.name.lower().endswith('.com.txt')
    if ext not in (_OPENABLE if project else _SCIENCE) and not com_copy:
        raise ValueError('该文件类型不适合用 Ester Studio 打开。')
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or not info.st_size:
            raise ValueError('请选择非空文件，项目请选择 .es 入口。')
        if com_copy or ext == '.com':
            if info.st_size > _MAX_TEXT:
                raise ValueError('Gaussian 输入过大，请核对格式。')
            raw = path.read_bytes()
            try:
                data = raw.decode('utf-8-sig')
            except UnicodeDecodeError:
                data = raw.decode('gb18030')
            return _exchange(*_validated(path.name[:-4] if com_copy else path.name, data))
    except (OSError, UnicodeError):
        raise ValueError('无法读取文件。请检查路径和文本编码。') from None
    return _launch(path)


def open_result(path):
    """Only for a Path produced by ChemQueue's download engine, never an HTTP path."""
    return _existing(path)


def handle(op, body, demo=False):
    if op == 'esStatus':
        return dict(installed=False,version='',path='') if demo else _status()
    if op not in ('esPick', 'esOpen', 'esStructure', 'esInput'):
        raise ValueError('未知的 Ester Studio 操作。')
    if op in ('esStructure', 'esInput'):
        xyz = op == 'esStructure'
        name = body.get('name') or ('structure.xyz' if xyz else '')
        args = _validated(name, body.get('xyz' if xyz else 'content'), xyz)
    if demo:
        return dict(path='', message='离线演示，未写入文件或启动 Ester Studio。', demo=True)
    if op == 'esOpen':
        return _launch()
    if op == 'esPick':
        _require_es()
        chosen = _pick()
        if not chosen:
            return dict(path='', message='已取消选择。', cancelled=True)
        return _existing(Path(chosen), project=True)
    return _exchange(*args)
