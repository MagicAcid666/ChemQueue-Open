"""One orthographic VMD scene for three atom-matched wavefunctions."""
from collections import OrderedDict
import hashlib
from pathlib import Path
import re
import subprocess
import threading

import wavecalc
import waveview

_ROLES = ('R', 'TS', 'P')
_VALID = ('structure', 'mo', 'density', 'esp')
_VIEWS = OrderedDict()
_LOCK = threading.Lock()


def _folder(path):
    path = Path(path).absolute()
    if path.resolve(strict=True) != path or not path.is_dir() or getattr(path.lstat(), 'st_file_attributes', 0) & 0x400:
        raise ValueError('三联视图需要原始本机工作目录。')
    return path


def _digest(path):
    file = waveview._file(path)
    if file.stat().st_size > 64 * 1024**2:
        raise ValueError('视图文件大小异常。')
    h = hashlib.sha256()
    with file.open('rb') as fp:
        for buf in iter(lambda: fp.read(1024**2), b''):
            h.update(buf)
    return h.hexdigest()


def _indices(rows, spin, orbitals):
    if not isinstance(orbitals, (list, tuple)) or len(orbitals) != 3:
        raise ValueError('请为 R、TS 和 P 分别指定轨道编号。')
    result = []
    for row, role, n in zip(rows, _ROLES, orbitals):
        separate = row['unrestricted']
        if separate or row['multiplicity'] > 1:
            if spin not in ('alpha', 'beta'):
                raise ValueError('开壳层或非限制性波函数必须明确选择 α 或 β 自旋。')
        elif spin != 'paired':
            raise ValueError('限制性闭壳层请使用配对空间轨道。')
        if type(n) is not int or not 1 <= n <= row['orbitals']:
            raise ValueError(f'{role} 的轨道编号须为 1 到 {row["orbitals"]} 的整数。')
        # Multiwfn lists all unrestricted alpha MOs before all beta MOs.
        # Restricted open-shell wavefunctions share the same spatial MOs.
        absolute = n + (row['orbitals'] if separate and spin == 'beta' else 0)
        if absolute > 999999:
            raise ValueError('轨道编号超出本机 Multiwfn 输出范围。')
        result.append(absolute)
    return result


def _spin_check(log, count):
    text = waveview._file(log).read_bytes()
    records = re.findall(rb'(?im)^[ \t]*Orbitals from\s+(\d+) to\s+(\d+) are (alpha|beta),', text)
    if [(int(lo), int(hi), tag) for lo, hi, tag in records] != [
            (1, count, b'alpha'), (count+1, count*2, b'beta')]:
        raise ValueError('Multiwfn 自旋轨道范围与检查点不符，已停止交付。')


def _transforms(rows, mode):
    """Transform atoms AND volumes by rotating the molecule's display matrix."""
    import numpy as np
    from transition import _rotation
    ref = rows[1]['atoms']
    transforms, radius = [], 0.
    for i, row in enumerate(rows):
        atoms = row['atoms']
        if [a[0] for a in atoms] != [a[0] for a in ref]:
            raise ValueError('三份波函数的原子顺序不一致。')
        coord = np.array([a[1:] for a in atoms], dtype=float)
        center = coord.mean(axis=0)
        radius = max(radius, float(np.max(np.linalg.norm(coord - center, axis=1))))
        rot = np.eye(3) if i == 1 else _rotation(atoms, ref)[0]
        # VMD uses column vectors. Our Kabsch implementation uses rows.
        transforms.append((center, rot.T))
    return transforms, radius + (1.2 if mode == 'structure' else 2.0)


def _v(v):
    return '{' + ' '.join(format(float(x), '.12g') for x in v) + '}'


def _script(rows, mode, iso, limit, spin, orbitals):
    transforms, radius = _transforms(rows, mode)
    filename = waveview._DATA[mode]
    fmt = 'xyz' if mode == 'structure' else 'cube'
    lines = ['# ChemQueue | R  TS  P | common orthographic camera',
             'if {[vmdinfo dispdev] ne "TEXT"} {menu main on}',
             'display update off', 'display resize 1152 504',
             'color Display Background white', 'display projection Orthographic',
             'display depthcue off', 'axes location Off']
    if mode == 'esp':
        lines.append('color scale method BWR')

    def surface(level, color, material):
        lines.extend([f'mol representation Isosurface {level:.12g} 0 0 0 1 1',
                      'mol color ' + color, 'mol material ' + material, 'mol addrep top'])

    for i, role in enumerate(_ROLES):
        name = role + (f' {spin} {orbitals[i]}' if mode == 'mo' else '')
        lines.extend([f'set cq{i} [mol new {role}/{filename} type {fmt} waitfor all]',
                      f'mol rename $cq{i} {{{name}}}', 'mol modstyle 0 top CPK 0.78 0.20 28 20',
                      'mol modcolor 0 top Element', 'mol modmaterial 0 top AOShiny'])
        if mode == 'mo':
            surface(iso, 'ColorID 3', 'AOChalky')
            surface(-iso, 'ColorID 0', 'AOChalky')
        elif mode == 'density':
            surface(iso, 'ColorID 10', 'Transparent')
        elif mode == 'esp':
            lines.append(f'mol addfile {role}/esp.cub type cube waitfor all')
            surface(iso, 'Volume 1', 'Opaque')
            lines.append(f'mol scaleminmax top 1 {-limit:.12g} {limit:.12g}')
    # Set these AFTER all mol new commands. Each load may reset the camera.
    lines.extend(['display resetview', 'display height 3.0', 'display update on', 'display update'])
    scale = format(0.44 / radius, '.12g')
    scaling = f'{{{scale} 0 0 0}} {{0 {scale} 0 0}} {{0 0 {scale} 0}} {{0 0 0 1}}'
    for i, (center, rot) in enumerate(transforms):
        matrix = ' '.join(_v([*row, 0]) for row in rot) + ' {0 0 0 1}'
        lines.extend([f'molinfo $cq{i} set center_matrix [list [transoffset {_v(-center)}]]',
                      f'molinfo $cq{i} set rotate_matrix [list {{{matrix}}}]',
                      f'molinfo $cq{i} set scale_matrix [list {{{scaling}}}]',
                      f'molinfo $cq{i} set global_matrix [list [transoffset {{{(i-1)*1.04:.12g} 0 0}}]]'])
    # Keep labels independent of the molecular transforms, so rotating the
    # three structures together cannot sweep the captions through their atoms.
    lines.extend(['set overlay [mol new]',
                  'mol rename $overlay {R | TS | P}',
                  'molinfo $overlay set {center_matrix rotate_matrix scale_matrix global_matrix} '
                  '[list [transidentity] [transidentity] [transidentity] [transidentity]]',
                  'graphics $overlay materials off', 'graphics $overlay color black',
                  'graphics $overlay text {-1.06 -0.53 0} R size 1.25 thickness 2',
                  'graphics $overlay text {-0.038 -0.53 0} TS size 1.25 thickness 2',
                  'graphics $overlay text {1.02 -0.53 0} P size 1.25 thickness 2',
                  'mol fix $overlay', 'mol top $cq1', 'display update'])
    return '\n'.join(lines) + '\n'


def prepare(exe: Path, directory: Path, mode: str, iso: float, spin: str,
            orbitals: list[int], cancelled: threading.Event, *, limit=0.05, progress=None,
            expected=None) -> dict:
    """Use only the validated copies in the caller's private R, TS and P folders."""
    import pathmap
    from waves import _stamp
    if mode not in _VALID:
        raise ValueError('请选择结构、轨道、电子密度或静电势视图。')
    if any(type(v) not in (int, float) or not 1e-12 <= v <= 100 for v in (iso, limit)):
        raise ValueError('等值面和色标上限须在 1e-12 到 100 之间。')
    wavecalc._check(cancelled)
    root = _folder(directory)
    folders = [_folder(root / role) for role in _ROLES]
    if (root / 'view.tcl').exists():
        raise ValueError('目录已有视图，请新建本次分析。')
    sources = [waveview._file(folder/'input.fchk') for folder in folders]
    stamps = [_stamp(source) for source in sources]
    rows = [pathmap.read(source, cancelled) for source in sources]
    if expected is not None and list(expected) != [row['sha256'] for row in rows]:
        raise ValueError('波函数副本摘要与本次比较不符，请重新载入。')
    pathmap.compare(rows)
    if mode == 'mo':
        indices = _indices(rows, spin, orbitals)
    else:
        spin, orbitals, indices = '', [], []
    script = _script(rows, mode, iso, limit, spin, orbitals)
    files = {}
    for i, folder in enumerate(folders):
        wavecalc._check(cancelled)
        if progress:
            progress(f'正在准备 {_ROLES[i]} 的 VMD 视图（{i+1}/3）…')
        if _stamp(sources[i]) != stamps[i]:
            raise ValueError('波函数副本在准备视图时发生变化。')
        if mode == 'structure':
            paths = ['molecule.xyz']
            with (folder/'molecule.xyz').open('x', encoding='ascii', newline='\n') as out:
                out.write(waveview._xyz(folder/'input.fchk'))
        else:
            paths = wavecalc.generate(exe, folder, mode, indices[i] if indices else 0, cancelled)
            if mode == 'mo' and rows[i]['unrestricted']:
                _spin_check(folder/'multiwfn.log', rows[i]['orbitals'])
        if _stamp(sources[i]) != stamps[i]:
            raise ValueError('波函数副本在生成视图时发生变化。')
        for name in paths:
            files[f'{_ROLES[i]}/{name}'] = _digest(folder/name)
    wavecalc._check(cancelled)
    with (root/'view.tcl').open('x', encoding='ascii', newline='\n') as out:
        out.write(script)
    files['view.tcl'] = hashlib.sha256(script.encode('ascii')).hexdigest()
    with _LOCK:
        _VIEWS[root] = files
        while len(_VIEWS) > 12:
            _VIEWS.popitem(last=False)
    return dict(mode=mode, iso=iso, spin=spin, orbitals=list(orbitals), indices=indices,
                limit=limit, script='view.tcl', files=files.copy())


def launch(vmd: Path, directory: Path):
    root = _folder(directory)
    exe = waveview._file(Path(vmd))
    import sys
    if not exe.is_absolute() or exe.name.lower() not in (('vmd','vmd_macosxarm64','vmd_macosxx86_64') if sys.platform=='darwin' else ('vmd.exe',)):
        raise ValueError('请核对本机 VMD 安装目录。')
    with _LOCK:
        files = _VIEWS.get(root)
    if not files:
        raise ValueError('请先在本次会话生成三联视图。')
    for role in _ROLES:
        _folder(root / role)
    if any(_digest(root / name) != value for name, value in files.items()):
        raise ValueError('视图脚本或数据发生了变化，请重新生成。')
    try:
        subprocess.Popen([str(exe), '-nt', '-startup', 'view.tcl'], cwd=str(root), shell=False,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        raise ValueError('未能启动本机 VMD，可核对安装后重试。') from None
