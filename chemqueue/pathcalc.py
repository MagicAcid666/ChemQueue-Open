"""Fixed Multiwfn analysis of a single isolated step of a reaction path."""
import math
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import threading

import wavecalc
from waves import _stamp

# Built-in free-atom densities; export normalized Hirshfeld charges and the
# full Mayer matrix. The short terminal bond list omits small signed entries.
_RECIPE = b'7\n1\n1\ny\n0\n9\n1\ny\n0\nq\n'
_FILES = ('pathcalc.inp', 'pathcalc.log', 'input.chg', 'bndmat.txt')
_ERROR = 'Multiwfn 结果缺失、格式不符或数值异常，请核对 pathcalc.log。'


def _require(ok):
    if not ok:
        raise ValueError(_ERROR)


def _read(path, limit):
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400
             and info.st_nlink == 1 and 0 < info.st_size <= limit)
    with path.open('rb') as file:
        data = file.read(limit+1)
    _require(len(data) == info.st_size)
    return data.decode('ascii', 'replace')


def _number(token):
    try:
        number = float(token)
    except ValueError:
        raise ValueError(_ERROR) from None
    _require(math.isfinite(number))
    return number


def _charges(log, table, atoms):
    version = re.search(r'(?m)^\s*Version (3\.8[^\r\n]{0,90})', log)
    net = re.search(r'Net charge:\s*(\S+)\s+Expected multiplicity:', log)
    _require(version and net and 'Citation of Hirshfeld method:' in log
             and 'Total valences and free valences defined by Mayer:' in log
             and 'saved to input.chg' in log and 'outputted to bndmat.txt' in log
             and log.count('Final atomic charges:') == 1)
    raw, final = log.split('Final atomic charges:')
    _require(raw.count('Hirshfeld charge of atom') == len(atoms))
    rows = re.findall(r'(?m)^ *Atom +(\d+)\( *([A-Za-z]+) *\): +(\S+)', final.split('Calculation took')[0])
    data = table.splitlines()
    _require(len(rows) == len(data) == len(atoms))
    charges = []
    for i, (symbol, row, line) in enumerate(zip(atoms, rows, data), 1):
        fields = line.split()
        _require(len(fields) == 5 and fields[0] == row[1] == symbol and row[0] == str(i))
        _, _, _, value = map(_number, fields[1:])
        _require(abs(value - _number(row[2])) <= 5.1e-9)
        charges.append(value)
    _require(abs(math.fsum(charges) - _number(net[1])) < 1e-5)
    return charges, version[1].strip()


def _section(lines, n, pairs, cancelled):
    # Multiwfn writes successive sets of five columns, each with its own
    # one-based column header and all rows. Verify both triangles.
    matrix = [[] for _ in range(n)]
    for start in range(1, n+1, 5):
        wavecalc._check(cancelled)
        columns = list(map(str, range(start, min(n+1, start+5))))
        _require(next(lines, '').split() == columns)
        for i, row in enumerate(matrix, 1):
            fields = next(lines, '').split()
            _require(len(fields) == len(columns)+1 and fields[0] == str(i))
            row.extend(map(_number, fields[1:]))
    for i, row in enumerate(matrix):
        _require(all(abs(row[j] - matrix[j][i]) <= 1e-7 for j in range(i)))
    return [matrix[i-1][j-1] for i, j in pairs]


def _bonds(text, n, pairs, cancelled):
    lines = iter(line.strip() for line in text.splitlines() if line.strip())
    _require(next(lines, '').startswith('Note: The diagonal elements'))
    first = next(lines, '').strip('* ')
    if first == 'Bond order matrix':
        result = _section(lines, n, pairs, cancelled)
    else:
        _require(first == 'Bond order matrix for alpha electrons')
        alpha = _section(lines, n, pairs, cancelled)
        _require(next(lines, '').strip('* ') == 'Bond order matrix for beta electrons')
        beta = _section(lines, n, pairs, cancelled)
        _require(next(lines, '').strip('* ') == 'Bond order matrix for all electrons')
        result = _section(lines, n, pairs, cancelled)
        # The last section is a different definition, not the Mayer total.
        _require(all(abs(a+b-total) <= 2.1e-8 for a,b,total in zip(alpha,beta,result)))
        _require(next(lines, '').strip('* ') == 'Bond order matrix from mixed density')
        _section(lines, n, (), cancelled)
    _require(next(lines, None) is None)
    return result


def calculate(exe: Path, directory: Path, atoms: list[str], pairs: list[tuple[int,int]],
              cancelled: threading.Event) -> dict:
    """Run on directory/input.fchk, keeping validated tables and the original log."""
    wavecalc._check(cancelled)
    n = len(atoms)
    if not 1 <= n <= 512 or any(not isinstance(pair, (list, tuple)) or len(pair) != 2
            or any(type(i) is not int or not 1 <= i <= n for i in pair)
            or pair[0] == pair[1] for pair in pairs):
        raise ValueError('请核对波函数原子数和键级原子对编号。')
    exe = exe.resolve(strict=True)
    directory = directory.resolve(strict=True)
    source = directory/'input.fchk'
    stamp = _stamp(source)
    if any(os.path.lexists(directory/name) for name in _FILES):
        raise ValueError('分析目录已有电荷或键级输出，请新建分析。')
    if shutil.disk_usage(directory).free < 32 * 1024**2:
        raise ValueError('请为电荷、键级矩阵和日志预留至少 32 MiB 的可用空间。')
    instructions, log = directory/_FILES[0], directory/_FILES[1]
    with instructions.open('xb') as stream:
        stream.write(_RECIPE)
    with tempfile.TemporaryDirectory(prefix='population-', dir=directory) as temp:
        scratch = Path(temp).resolve(strict=True)
        _require(scratch.parent == directory)
        try:
            wavecalc._run(exe, scratch, instructions, log, cancelled)
        except ValueError as exc:
            raise ValueError(str(exc).replace('multiwfn.log', 'pathcalc.log')) from None
        try:
            charges, version = _charges(_read(log, wavecalc._LOG_LIMIT),
                                        _read(scratch/'input.chg', 128*1024), atoms)
            bonds = _bonds(_read(scratch/'bndmat.txt', 20*1024**2), n, pairs, cancelled)
        except FileNotFoundError:
            raise ValueError(_ERROR) from None
        wavecalc._check(cancelled)
        if _stamp(source) != stamp:
            raise ValueError('分析期间波函数副本已更改，请重新选择。')
        for name in _FILES[2:]:
            (scratch/name).rename(directory/name)
    return dict(charges=charges, bonds=bonds, version=version)

