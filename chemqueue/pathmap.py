"""Read Gaussian formatted checkpoints and verify one TS-indexed path.

FCHK record definitions follow Gaussian's Structure of the Formatted
Checkpoint File (https://tungsten.ch.uj.edu.pl/doc/g09doc/g09ur/f_formchk.htm).
Only coordinates and short shell tables need to stay in memory.
"""
import hashlib
import math
from pathlib import Path
import re
import struct

import chem
import transition
import waves


_BOHR = .529177210903
_SCALARS = {
    'Number of atoms', 'Charge', 'Multiplicity', 'Number of electrons',
    'Number of alpha electrons', 'Number of beta electrons',
    'Number of basis functions', 'Number of independent functions',
    'Number of contracted shells', 'Number of primitive shells',
}
_TABLES = {
    'Atomic numbers': 'I', 'Current cartesian coordinates': 'R', 'Nuclear charges': 'R',
    'Shell types': 'I', 'Number of primitives per shell': 'I', 'Shell to atom map': 'I',
    'Coordinates of each shell': 'R',
}
_PRIMITIVES = ('Primitive exponents', 'Contraction coefficients', 'P(S=P) Contraction coefficients')
_MATRICES = (*_PRIMITIVES, 'Alpha MO coefficients', 'Beta MO coefficients',
             'Alpha Orbital Energies', 'Beta Orbital Energies', 'Total SCF Density', 'Spin SCF Density')
_LABELS = ('反应物', '过渡态', '产物')


def _records(file, digest, cancelled):
    def line():
        raw = file.readline(4096)
        if len(raw) >= 4096 or b'\x00' in raw:
            raise ValueError('格式化检查点含有异常行或二进制数据。')
        digest.update(raw)
        return raw

    line()  # title, potentially in the user's local encoding
    header = line().decode('ascii', 'replace').strip()
    fields = re.split(r'\s{2,}', header)
    if len(fields) != 3 or not all(fields) or '\ufffd' in header:
        raise ValueError('无法确认格式化检查点中的计算方法或基组。')
    info = dict(method=fields[1], basis=fields[2])
    seen, data, lengths, hashes = set(), {}, {}, {}
    while True:
        if cancelled is not None and cancelled.is_set():
            raise ValueError('波函数读取已取消。')
        row = line()
        if not row:
            break
        if not row.strip():
            continue
        label = row[:40].decode('ascii', 'replace').strip().replace('independant', 'independent')
        kind = row[43:44].decode('ascii', 'replace')
        value = row[44:].strip()
        if not label or not kind or kind not in 'IRCHL' or row[40:43] != b'   ':
            raise ValueError('格式化检查点的记录不完整，请重新执行 formchk。')
        relevant = label in _SCALARS or label in _TABLES or label in _MATRICES
        if relevant:
            if label in seen:
                raise ValueError('检查点中存在重复字段（'+label+'）')
            seen.add(label)
        if not value.startswith(b'N='):
            if relevant:
                if label not in _SCALARS or kind != 'I' or not re.fullmatch(rb'[+-]?\d{1,12}', value):
                    raise ValueError('格式化检查点中的整数信息异常（'+label+'）')
                data[label] = int(value)
            continue
        size = value[2:].strip()
        if not size.isdigit() or len(size) > 12 or label in _SCALARS:
            raise ValueError('格式化检查点数组长度异常（'+label+'）')
        length = int(size)
        if relevant:
            lengths[label] = length
            if kind != _TABLES.get(label, 'R'):
                raise ValueError('格式化检查点数组类型异常（'+label+'）')
        if label in _TABLES:
            # Even a packed lower-triangular density of one-digit values and
            # delimiters takes at least nbasis² bytes. Each shell contributes
            # >= 1 basis function and has at most three coordinates.
            if length > 3 * math.isqrt(waves._LIMIT):
                raise ValueError('坐标或基组表过大，请核对格式。')
            data[label] = []
        if kind in 'CHL':
            cols = {'C': 5, 'H': 9, 'L': 72}[kind]
            for _ in range(0, length, cols):
                if cancelled is not None and cancelled.is_set():
                    raise ValueError('波函数读取已取消。')
                if not line():
                    raise ValueError('格式化检查点文本段已截断。')
            continue
        remaining = length
        fp = hashlib.sha256() if label in _PRIMITIVES else None
        nonzero = False
        while remaining:
            if cancelled is not None and cancelled.is_set():
                raise ValueError('波函数读取已取消。')
            raw = line().replace(b'D', b'E').replace(b'd', b'e')
            parts = raw.split()
            if not parts or len(parts) > remaining or (kind == 'I' and max(map(len,parts))>12):
                raise ValueError('检查点数组缺失或过长（'+label+'）')
            try:
                nums = list(map(int if kind == 'I' else float, parts))
            except (ValueError, OverflowError):
                raise ValueError('检查点数组不完整或数值无效（'+label+'）') from None
            if not all(map(math.isfinite, nums)):
                raise ValueError('检查点包含非有限数值（'+label+'）')
            if label in _TABLES:
                data[label].extend(nums)
            if fp:
                if label == 'Primitive exponents' and min(nums) <= 0:
                    raise ValueError('基组指数应为正数。')
                # Compare actual primitive data (including custom Gen bases)
                # without making a conventional line break part of the key.
                fp.update(struct.pack('!%dd' % len(nums), *nums))
            nonzero = nonzero or any(nums)
            remaining -= len(parts)
        if fp:
            hashes[label] = fp.hexdigest()
        if label in ('Alpha MO coefficients', 'Beta MO coefficients', 'Total SCF Density') and not nonzero:
            raise ValueError('波函数数据为空（'+label+'）')
    missing = (_SCALARS | set(_TABLES)) - seen
    if missing:
        raise ValueError('检查点缺少必要的原子或基组信息（'+sorted(missing)[0]+'）')
    return info, data, lengths, hashes


def _validate(info, d, lengths, hashes):
    n, nb, no = d['Number of atoms'], d['Number of basis functions'], d['Number of independent functions']
    ns, nprim = d['Number of contracted shells'], d['Number of primitive shells']
    alpha, beta = d['Number of alpha electrons'], d['Number of beta electrons']
    charge, mult = d['Charge'], d['Multiplicity']
    if not (1 <= n <= 512 and 1 <= no <= nb and 1 <= ns <= nb and nprim >= ns):
        raise ValueError('检查点需含 1 至 512 个原子和有效的基组及轨道数。')
    if (not 0 <= beta <= alpha <= no or alpha < 1 or alpha + beta != d['Number of electrons']
            or alpha - beta + 1 != mult):
        raise ValueError('电子数、轨道数或自旋多重度不一致。')

    def require(label, expected):
        if lengths.get(label) != expected:
            raise ValueError('波函数缺少必要信息或数组长度不符（'+label+'）')

    require('Atomic numbers', n)
    require('Nuclear charges', n)
    require('Current cartesian coordinates', 3*n)
    for key in ('Shell types', 'Number of primitives per shell', 'Shell to atom map'):
        require(key, ns)
    require('Coordinates of each shell', 3*ns)
    require('Primitive exponents', nprim)
    require('Contraction coefficients', nprim)
    shells = d['Shell types']
    if -1 in shells or _PRIMITIVES[2] in lengths:
        require(_PRIMITIVES[2], nprim)
    functions = sum(4 if k == -1 else 1-2*k if k < 0 else (k+1)*(k+2)//2 for k in shells)
    counts = d['Number of primitives per shell']
    mapping = d['Shell to atom map']
    if (functions != nb or min(counts) < 1 or sum(counts) != nprim
            or set(mapping) != set(range(1, n+1))):
        raise ValueError('基组壳层、基函数数目或原子编号不一致。')
    require('Alpha MO coefficients', nb*no)
    require('Alpha Orbital Energies', no)
    require('Total SCF Density', nb*(nb+1)//2)
    if 'Spin SCF Density' in lengths:
        require('Spin SCF Density', nb*(nb+1)//2)
    unrestricted = 'Beta MO coefficients' in lengths or 'Beta Orbital Energies' in lengths
    if unrestricted and info['method'].upper().startswith('R'):
        raise ValueError('限制性方法与两套自旋轨道记录不符，请检查波函数来源。')
    if unrestricted or info['method'].upper().startswith('U'):
        require('Beta MO coefficients', nb*no)
        require('Beta Orbital Energies', no)
    z, q = d['Atomic numbers'], d['Nuclear charges']
    # Nuclear charges in ECP calculations already omit the core electrons.
    if (any(not 1 <= x < len(chem._ELEMENTS) or not 0 < v <= x for x,v in zip(z,q))
            or abs(sum(q) - charge - alpha - beta) > 1.e-5):
        raise ValueError('核电荷、原子序数和电子数不符，暂不支持虚原子。')
    xyz, shell_xyz = d['Current cartesian coordinates'], d['Coordinates of each shell']
    if any(abs(shell_xyz[3*i+j] - xyz[3*(k-1)+j]) > 2e-5 for i,k in enumerate(mapping) for j in range(3)):
        raise ValueError('基组中心与原子编号或坐标不匹配。')
    atoms = [[chem._ELEMENTS[x], *(v*_BOHR for v in xyz[3*i:3*i+3])] for i,x in enumerate(z)]
    basis_id = hashlib.sha256(repr((q,shells,mapping,counts,sorted(hashes.items()))).encode('ascii')).hexdigest()
    return dict(info, atoms=transition._validate(atoms), charge=charge, multiplicity=mult,
                alpha=alpha, beta=beta, unrestricted=unrestricted, orbitals=no, basisId=basis_id)


def read(path, cancelled=None):
    """Return metadata and Angstrom coordinates from one complete local FCH(K)."""
    path = Path(path)
    if path.suffix.lower() not in ('.fch', '.fchk'):
        raise ValueError('比较电荷与键级需要含轨道系数的 .fch 或 .fchk 文件。')
    before = waves._stamp(path)
    digest = hashlib.sha256()
    with path.open('rb') as file:
        info = _validate(*_records(file, digest, cancelled))
    if before != waves._stamp(path):
        raise ValueError('读取时检查点文件已变化，请重新选择。')
    return dict(info, sha256=digest.hexdigest())


def _geometry(xyz):
    import numpy as np
    return np.linalg.norm(xyz[:, None, :] - xyz[None, :, :], axis=2)


def _suspect_swap(ref, other):
    """Detect a marked improvement under element-preserving relabeling.

    This is a rejection test, never a license to reorder atoms. Equivalent sites
    cannot in general be identified from three isolated geometries.
    """
    import numpy as np
    ref_xyz = np.array([a[1:] for a in ref])
    xyz = np.array([a[1:] for a in other])
    base = np.linalg.norm(ref_xyz - xyz)
    if base < .02:
        return False
    symbols = np.asarray([a[0] for a in ref])
    same = symbols[:,None] == symbols[None,:]
    # Test the distances to every indexed atom, excluding the two exchanged
    # sites. This works even if a transposition spoils the initial rotation.
    a, b = _geometry(ref_xyz), _geometry(xyz)
    row_cost = (np.sum(a*a,axis=1)[:,None] + np.sum(b*b,axis=1)[None,:] - 2*a@b.T)
    gain = (row_cost.diagonal()[:,None] + row_cost.diagonal()[None,:]
            - row_cost - row_cost.T + 4*a*b)
    masks = np.triu(same, 1)
    if not masks.any():
        return False
    # A pair can have symmetric neighbourhoods but require a reflection to
    # exchange. Try the best swap in the proper rotation frame as well.
    gram = ref_xyz@xyz.T
    direct = 2*(gram + gram.T - gram.diagonal()[:,None] - gram.diagonal()[None,:])
    tests = []
    for score in (gain, direct):
        i,j = np.unravel_index(np.argmax(np.where(masks,score,-np.inf)),score.shape)
        if score[i,j] > .01:
            test = other.copy()
            test[i],test[j] = test[j],test[i]
            tests.append(test)
    # A reorder may involve more than two rows at once.
    distances = np.linalg.norm(ref_xyz[:,None,:] - xyz[None,:,:], axis=2)
    nearest = np.argmin(np.where(same, distances, np.inf), axis=1)
    if len(set(nearest)) == len(ref) and not np.array_equal(nearest,np.arange(len(ref))):
        tests.append([other[i] for i in nearest])
    for test in tests:
        rot,_ = transition._rotation(test,ref)
        result = np.linalg.norm((np.array([a[1:] for a in test])-xyz.mean(axis=0))@rot
                                - (ref_xyz-ref_xyz.mean(axis=0)))
        if result < .02 or (result + .35 < base and result < .7*base):
            return True
    return False


def _reference(label, row, ref):
    if not isinstance(ref,dict) or not transition._same_geometry(row['atoms'],ref.get('atoms')):
        raise ValueError(label+'与 TS / IRC 记录的原子顺序或坐标不符，请核对来源。')
    for field in ('charge','multiplicity'):
        if ref.get(field) is not None and ref[field] != row[field]:
            raise ValueError(label+'与 TS / IRC 记录中的电荷或多重度不符。')


def compare(rows, orders=None, references=None):
    """Check three records in R / TS / P order. Return a TS-frame rigid fit."""
    import numpy as np
    if not isinstance(rows,(list,tuple)) or len(rows)!=3 or not all(isinstance(row,dict) for row in rows):
        raise ValueError('请按反应物、过渡态、产物的顺序提供三份完整波函数。')
    ts = rows[1]
    ref = transition._validate(ts.get('atoms'))
    elements = [r[0] for r in ref]
    identity = list(range(1,len(ref)+1))
    if orders is not None and (not isinstance(orders,(tuple,list)) or len(orders)!=3 or
                               any(order is not None and order!=identity for order in orders)):
        raise ValueError('沿路径比较要求各文件沿用 TS 原始编号，不能自动重排。')
    if references is not None and (not isinstance(references,(tuple,list)) or len(references)!=3):
        raise ValueError('请按反应物、过渡态、产物的顺序提供 TS / IRC 记录。')
    aligned, rmsd, warnings = [], [], []
    target = np.asarray([a[1:] for a in ref])
    repeated = len(set(elements)) != len(elements)
    if repeated:
        warnings.append('有多个同元素原子，几何叠合无法唯一确认等价位点，请核实三份文件的原子编号。')
    for i, (label, row) in enumerate(zip(_LABELS,rows)):
        atoms = transition._validate(row.get('atoms'))
        if [r[0] for r in atoms] != elements:
            raise ValueError(label+'的元素或原子顺序与 TS 不一致，请使用相同编号。')
        for key in ('method','basis'):
            if (not isinstance(row.get(key),str) or not row[key].strip() or
                    not isinstance(ts.get(key),str) or row[key].casefold()!=ts[key].casefold()):
                raise ValueError(label+'的计算方法或基组与 TS 不一致。')
        for key in ('charge','multiplicity','alpha','beta','unrestricted','orbitals','basisId'):
            if key not in row or row[key]!=ts.get(key):
                raise ValueError(label+'与 TS 的电荷、电子数、自旋或基组信息不一致。')
        xyz = np.asarray([a[1:] for a in atoms])
        if np.any(np.triu(_geometry(xyz)<.25,1)):
            raise ValueError(label+'有原子相距不足 0.25 Å，请核对坐标。')
        if references is not None and references[i] is not None:
            _reference(label,row,references[i])
        if i == 1:
            points = target
        else:
            rotation,_ = transition._rotation(atoms, ref)
            points = (xyz-xyz.mean(axis=0))@rotation + target.mean(axis=0)
        fitted = [[el,*coords] for el,coords in zip(elements,points.tolist())]
        if i != 1 and repeated and _suspect_swap(ref, fitted):
            raise ValueError(label+'与 TS 疑似发生同元素原子调序，请核对原始编号和计算文件。')
        aligned.append(fitted)
        rmsd.append(float(np.sqrt(np.mean(np.sum((points-target)**2,axis=1)))))
    return dict(aligned=aligned, orders=[identity.copy() for _ in rows], rmsd=rmsd,
                warnings=warnings, needsConfirm=bool(warnings))
