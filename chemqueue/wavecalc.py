"""Run fixed Multiwfn 3.8 recipes on an isolated input.fchk copy."""
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time


_TIMEOUT = 15 * 60
_LOG_LIMIT = 8 * 1024**2


def _recipe(mode, orbital):
    # Quality 2 covers the whole molecule with ~512k points. Select it
    # separately for ESP too: option 1 would build a different, coarser grid.
    if mode == 'mo':
        if type(orbital) is not int or not 1 <= orbital <= 999999:
            raise ValueError('请填写 1 到 999999 之间的 Multiwfn 轨道编号。')
        return f'200\n3\n{orbital}\n2\n1\n0\nq\n', [(f'orb{orbital:06d}.cub', 'orbital.cub')]
    if mode not in ('density', 'esp'):
        raise ValueError('请选择分子轨道、电子密度或静电势。')
    steps = '5\n1\n2\n2\n0\n'
    outputs = [('density.cub', 'density.cub')]
    if mode == 'esp':
        steps += '5\n12\n2\n2\n0\n'
        outputs.append(('totesp.cub', 'esp.cub'))
    return steps + 'q\n', outputs


def _check(cancelled):
    if cancelled.is_set():
        raise ValueError('已取消本次波函数分析。')


def _grid(path, cancelled):
    """Check a single-field Multiwfn cube before publishing it to VMD."""
    bad = 'Multiwfn 的 ' + path.name + ' 数据异常或不完整，请检查 multiwfn.log。'
    if not path.is_file() or path.is_symlink() or not 0 < path.stat().st_size <= 64*1024**2:
        raise ValueError(bad)
    with path.open('rb') as src:
        def row(count):
            fields = src.readline(1025).split()
            if len(fields) != count:
                raise ValueError(bad)
            try:
                numbers = (int(fields[0]), *map(float, fields[1:]))
            except ValueError:
                raise ValueError(bad) from None
            if not all(map(math.isfinite, numbers)):
                raise ValueError(bad)
            return numbers

        for _ in range(2):
            if not src.readline(1025).endswith(b'\n'):
                raise ValueError(bad)
        origin = row(4)
        if not 1 <= origin[0] <= 100000:
            raise ValueError(bad)
        axes = tuple(row(4) for _ in range(3))
        for i, axis in enumerate(axes):
            if axis[0] < 2 or axis[i+1] <= 0 or any(x for k,x in enumerate(axis[1:]) if k!=i):
                raise ValueError(bad)
        total = math.prod(axis[0] for axis in axes)
        if total > 2_000_000:
            raise ValueError(bad)
        atoms = tuple(row(5) for _ in range(origin[0]))
        if any(not 0 <= atom[0] <= 118 for atom in atoms):
            raise ValueError(bad)
        count = 0
        nonzero = False
        for n, line in enumerate(src):
            if n % 1024 == 0:
                _check(cancelled)
            if len(line) > 1024:
                raise ValueError(bad)
            try:
                values = list(map(float, line.split()))
            except ValueError:
                raise ValueError(bad) from None
            count += len(values)
            if count > total or not all(map(math.isfinite, values)):
                raise ValueError(bad)
            nonzero = nonzero or any(values)
        if count != total or not nonzero:
            raise ValueError(bad)
        return origin, axes, atoms


def _run(exe, scratch, instructions, logfile, cancelled):
    env = dict(os.environ, Multiwfnpath=str(exe.parent), OMP_NUM_THREADS='2',
               OMP_THREAD_LIMIT='2', TEMP=str(scratch), TMP=str(scratch))
    args = [str(exe), os.path.join('..', 'input.fchk'), '-nt', '2', '-isilent', '1',
            '-iaddprefix', '0', '-cubegenpath', 'none', '-ESPrhoiso', '0']
    with instructions.open('rb') as src, logfile.open('xb') as log:
        _check(cancelled)
        proc = subprocess.Popen(args, cwd=scratch, env=env, stdin=src, stdout=log,
                                stderr=subprocess.STDOUT, shell=False,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        expires = time.monotonic() + _TIMEOUT
        try:
            while proc.poll() is None:
                _check(cancelled)
                if time.monotonic() >= expires:
                    raise ValueError('Multiwfn 计算超过 15 分钟，已停止。可改为交互分析。')
                if logfile.stat().st_size > _LOG_LIMIT:
                    raise ValueError('Multiwfn 日志过大，已停止。请核对输入和菜单版本。')
                cancelled.wait(.15)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    _check(cancelled)
    if logfile.stat().st_size > _LOG_LIMIT:
        raise ValueError('Multiwfn 日志过大，请核对输入和菜单版本。')
    messages = logfile.read_bytes().lower()
    if b'orbitals you selected exceeded valid range' in messages:
        raise ValueError('所选轨道超出此文件的有效范围，请在 Multiwfn 中核对轨道编号。')
    if proc.returncode or b'forrtl: severe' in messages or b'\n error:' in messages:
        raise ValueError('Multiwfn 计算失败，请检查 multiwfn.log。')


def generate(exe: Path, directory: Path, mode: str, orbital: int, cancelled: threading.Event) -> list[str]:
    """Return only verified cube basenames. The caller owns the fresh job directory."""
    _check(cancelled)
    recipe, outputs = _recipe(mode, orbital)
    exe = exe.resolve(strict=True)
    directory = directory.resolve(strict=True)
    source = directory / 'input.fchk'
    if source.is_symlink() or not source.is_file() or not source.stat().st_size:
        raise ValueError('缺少本次分析的 input.fchk 副本。')
    instructions, logfile = directory / 'multiwfn.inp', directory / 'multiwfn.log'
    if any(os.path.lexists(directory / name) for _,name in outputs) or os.path.lexists(logfile):
        raise ValueError('分析目录中已有结果，请新建分析。')
    if shutil.disk_usage(directory).free < 64 * 1024**2:
        raise ValueError('请为 Multiwfn 网格和日志预留至少 64 MiB 的可用空间。')
    with instructions.open('xb') as f:
        f.write(recipe.encode('ascii'))
    # The worker may leave partial files even on a zero exit status. Keep all
    # such files private until both fields and their shared geometry pass.
    with tempfile.TemporaryDirectory(prefix='grid-', dir=directory) as temp:
        scratch = Path(temp).resolve(strict=True)
        if scratch.parent != directory:
            raise ValueError('分析临时目录异常。')
        _run(exe, scratch, instructions, logfile, cancelled)
        grids = [_grid(scratch / name, cancelled) for name,_ in outputs]
        if len(grids) == 2 and grids[0] != grids[1]:
            raise ValueError('密度与静电势的原子或网格不一致，请核对 multiwfn.log。')
        _check(cancelled)
        for raw, final in outputs:
            (scratch / raw).rename(directory / final)
    return [name for _,name in outputs]
