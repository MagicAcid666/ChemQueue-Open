"""Create a VMD view in a private ChemQueue wavefunction directory."""
import math
from pathlib import Path
import re
import stat
import subprocess

try:
    from .chem import _ELEMENTS
except ImportError:
    from chem import _ELEMENTS


_BOHR_ANGSTROM = 0.529177210544
_DATA = {'mo': 'orbital.cub', 'density': 'density.cub', 'esp': 'density.cub',
         'structure': 'molecule.xyz', 'cube': 'input.cub'}


def _file(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or not info.st_size or
            getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError('请核对可视化所需的本地文件。')
    return path


def _lines(file):
    while True:
        line = file.readline(4097)
        if not line:
            return
        if len(line) > 4096 or b'\0' in line:
            raise ValueError('数据行过长或文件不是文本格式。')
        yield line.strip()


def _xyz(path):
    """Read the current geometry from the last FCHK record. Never use its title as code."""
    def array(lines, count):
        values = []
        while len(values) < count:
            values.extend(next(lines).split())
        if len(values) != count:
            raise ValueError()
        return values

    atoms = coords = None
    n = 0
    try:
        with _file(path).open('rb') as fh:
            rows = iter(_lines(fh))
            for line in rows:
                if line.startswith(b'Number of atoms'):
                    n = int(re.fullmatch(rb'Number of atoms\s+I\s+(\d+)', line)[1])
                    if not 1 <= n <= 100000:
                        raise ValueError()
                    atoms = coords = None
                elif line.startswith(b'Atomic numbers'):
                    if not n or int(re.fullmatch(rb'Atomic numbers\s+I\s+N=\s*(\d+)', line)[1]) != n:
                        raise ValueError()
                    atoms = [int(v) for v in array(rows, n)]
                    if any(not 0 < z < len(_ELEMENTS) for z in atoms):
                        raise ValueError()
                elif line.lower().startswith(b'current cartesian coordinates'):
                    if not n or int(re.fullmatch(rb'Current cartesian coordinates\s+R\s+N=\s*(\d+)', line, re.I)[1]) != 3*n:
                        raise ValueError()
                    coords = [float(v.upper().replace(b'D', b'E')) * _BOHR_ANGSTROM for v in array(rows, n*3)]
                    if any(not abs(v) < 1e6 for v in coords):
                        raise ValueError()
        if not atoms or not coords:
            raise ValueError()
    except (TypeError, StopIteration, ValueError, OverflowError):
        raise ValueError('无法提取完整的 FCHK 原子序数和笛卡尔坐标，请核对文件及虚拟原子。') from None
    rows = [str(n), 'ChemQueue | current geometry | angstrom']
    for i, z in enumerate(atoms):
        rows.append('%-2s % .10f % .10f % .10f' % (_ELEMENTS[z], *coords[3*i:3*i+3]))
    return '\n'.join(rows) + '\n'


def _cube(path):
    """Check a manually supplied cube before passing it to the 32-bit viewer."""
    def fields(lines, size):
        values = next(lines).split()
        if len(values) != size or not all(math.isfinite(float(v)) for v in values):
            raise ValueError()
        return values

    try:
        with _file(path).open('rb') as fh:
            lines = iter(_lines(fh))
            next(lines)
            next(lines)
            origin = next(lines).split()
            count = int(origin[0])
            if (not 1 <= abs(count) <= 100000 or len(origin) not in (4, 5)
                    or not all(math.isfinite(float(v)) for v in origin[1:])
                    or (len(origin) == 5 and int(origin[4]) != 1)):
                raise ValueError()
            size = 1
            for _ in range(3):
                row = fields(lines, 4)
                length = int(row[0])
                if length < 2 or not any(float(v) for v in row[1:]):
                    raise ValueError()
                size *= length
            for _ in range(abs(count)):
                if not 0 < int(fields(lines, 5)[0]) < len(_ELEMENTS):
                    raise ValueError()
            datasets = 1
            if count < 0:
                # Gaussian orbital cubes include a list of dataset numbers.
                ids = next(lines).split()
                datasets = int(ids[0])
                if not 1 <= datasets <= 256:
                    raise ValueError()
                while len(ids) < datasets+1:
                    ids.extend(next(lines).split())
                if len(ids) != datasets+1 or not all(int(v) > 0 for v in ids[1:]):
                    raise ValueError()
                size *= datasets
            if size > 32*1024**2:
                raise ValueError()
            for line in lines:
                values = line.split()
                size -= len(values)
                if size < 0 or not all(math.isfinite(float(v)) for v in values):
                    raise ValueError()
            if size:
                raise ValueError()
            return datasets
    except (StopIteration, IndexError, ValueError, OverflowError):
        raise ValueError('Cube 文件的原子、网格或数据不完整，或超出本机 VMD 的显示范围。') from None


def _script(mode, value):
    if mode not in _DATA or type(value) not in (float, int) or not 1e-37 <= value < 1e30:
        raise ValueError('请选择可视化方式并输入正的等值面数值。')
    level = format(value, '.12g')
    fmt = 'xyz' if mode == 'structure' else 'cube'
    lines = [f'# ChemQueue {mode} {level}', 'if {[vmdinfo dispdev] ne "TEXT"} {menu main on}',
             'color Display Background white',
             'display projection Orthographic', 'display depthcue off', 'axes location Off',
             f'mol new {_DATA[mode]} type {fmt} waitfor all',
             'mol modstyle 0 top CPK 0.78 0.20 28 20', 'mol modcolor 0 top Element',
             'mol modmaterial 0 top AOShiny']

    def surface(iso, color, material):
        lines.extend([f'mol representation Isosurface {iso} 0 0 0 1 1',
                      'mol color '+color, 'mol material '+material, 'mol addrep top'])

    if mode == 'mo':
        surface(level, 'ColorID 3', 'AOChalky')
        surface('-'+level, 'ColorID 0', 'AOChalky')
    elif mode == 'density':
        surface(level, 'ColorID 10', 'Transparent')
    elif mode == 'esp':
        lines.extend(['mol addfile esp.cub type cube waitfor all', 'color scale method BWR'])
        surface(level, 'Volume 1', 'Opaque')
        lines.append('mol scaleminmax top 1 -0.05 0.05')
    lines.extend(['display resetview', 'display update'])
    return '\n'.join(lines)+'\n'


def prepare(directory: Path, mode: str, isovalue: float) -> Path:
    directory = Path(directory).resolve(strict=True)
    script = _script(mode, isovalue)
    xyz = _xyz(directory/'input.fchk') if mode == 'structure' else None
    if mode in ('cube', 'mo', 'density'):
        datasets = _cube(directory/_DATA[mode])
        if datasets != 1 and mode != 'cube':
            raise ValueError('该 Cube 包含多组数据，请先选取单个轨道，或仅加载结构和格点。')
    elif mode == 'esp':
        # Only the local Multiwfn runner can produce a paired ESP view.
        # The runner has already validated both arrays and their grids.
        _file(directory/'density.cub')
        _file(directory/'esp.cub')
    dst = directory/'view.tcl'
    if xyz:
        with (directory/'molecule.xyz').open('x', encoding='ascii', newline='\n') as fh:
            fh.write(xyz)
    with dst.open('x', encoding='ascii', newline='\n') as fh:
        fh.write(script)
    return dst


def launch(exe: Path, directory: Path) -> None:
    directory = Path(directory).resolve(strict=True)
    exe = _file(Path(exe))
    import sys
    if not exe.is_absolute() or exe.name.lower() not in (('vmd','vmd_macosxarm64','vmd_macosxx86_64') if sys.platform=='darwin' else ('vmd.exe',)):
        raise ValueError('请核对 VMD 安装目录。')
    view = _file(directory/'view.tcl')
    try:
        with view.open('rb') as fh:
            data = fh.read(4096).decode('ascii')
        _, _, mode, value = data.splitlines()[0].split()
        if data != _script(mode, float(value)):
            raise ValueError()
    except (IndexError, ValueError):
        raise ValueError('视图脚本与 ChemQueue 模板不符，请重新生成。') from None
    _file(directory/_DATA[mode])
    if mode == 'esp':
        _file(directory/'esp.cub')
    try:
        # An explicit startup file bypasses the default vmd.rc. Keep both
        # command-line arguments and in-script paths independent of user names.
        subprocess.Popen([str(exe), '-nt', '-startup', 'view.tcl'], cwd=str(directory),
                         shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except OSError:
        raise ValueError('未能启动本机 VMD，已保留数据及视图脚本。') from None
