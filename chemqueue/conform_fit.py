"""Bounded conformer matching for local inspection, coordinates in angstrom.

All transforms sent to the viewer are proper rotations. The improper fit is
only a diagnostic. A 'candidate' is never a decision to merge two records.
"""
from collections import Counter, defaultdict, deque
from heapq import heappush, heappop
from itertools import permutations, product
import math

import chem
from quality import _RADII

_MAX_ATOMS = 512
_MAX_MAPS = 256
_MAX_TRIALS = 40000
_MAX_AXIAL = 1024


class _Check(Exception):
    """No reliable automated correspondence in this case."""


def _elements(rows):
    if not isinstance(rows, (list, tuple)) or len(rows) > _MAX_ATOMS or not rows:
        raise _Check('每份结构需有 1–512 个原子。')
    for row in rows:
        if (not isinstance(row, (list, tuple)) or len(row) != 4 or
                row[0] not in chem._ELEMENTS[1:] or
                not all(type(x) in (float, int) and abs(x) <= 1.e5 for x in row[1:])):
            raise _Check('请检查坐标、元素和原子单位。')
    return [row[0] for row in rows]


def _graph(elements, xyz):
    import numpy as np
    if any(el not in _RADII for el in elements):
        raise _Check('含未支持连接判断的元素，请人工核对。')
    r = np.array([_RADII[e] for e in elements])
    d = np.linalg.norm(xyz[:, None] - xyz, axis=2)
    np.fill_diagonal(d, np.inf)
    if np.any(d <= .35):
        raise _Check('有原子重叠或相距不足 0.35 Å，请核实单位和坐标。')
    ratio = d/(r[:, None]+r)
    edges = [set(np.flatnonzero(row <= 1.22).tolist()) for row in ratio]
    if any(len(row) > 8 for row in edges):
        raise _Check('局部配位数异常，请核对连接。')
    # Near the drawing cutoff even a small distortion can change the topology.
    borderline = bool(np.any((ratio >= 1.18) & (ratio <= 1.28)))
    pending, seen = [0], {0}
    while pending:
        todo = edges[pending.pop()] - seen
        pending.extend(todo)
        seen.update(todo)
    heavy = [i for i, el in enumerate(elements) if el != 'H']
    if heavy:
        for i, el in enumerate(elements):
            if el == 'H' and (len(edges[i]) != 1 or elements[next(iter(edges[i]))] == 'H'):
                raise _Check('氢的归属不明确，可能存在质子转移或桥氢，请核对。')
    core = heavy or list(range(len(elements)))
    members = set(core)
    hyd = {i:sorted(edges[i]-members) for i in core}
    if any(len(group) > 4 for group in hyd.values()):
        raise _Check('氢原子排列过多，请核对连接。')
    return core, {i:edges[i]&members for i in core}, hyd, borderline, len(seen) < len(elements)


def _colors(symbols, graphs):
    """Refine both graphs to the same partition by neighborhood counts."""
    colors = [{},{}]
    classes = []
    work = deque()

    def add(cell):
        key = len(classes)
        classes.append(cell)
        work.append(key)
        for side,i in cell:
            colors[side][i] = key

    initial = defaultdict(set)
    for side,(core,adj,h,*_) in enumerate(graphs):
        for i in core:
            initial[symbols[side][i],len(h[i]),len(adj[i])].add((side,i))
    for cell in initial.values():
        add(cell)

    # A splitter touches only its neighbors. After it has been processed,
    # its daughters' counts imply the remaining count by subtraction. Thus
    # only newly separated cells must be queued, not the entire graph.
    while work:
        splitter = classes[work.popleft()]
        counts = Counter((side,k) for side,i in splitter for k in graphs[side][1][i])
        grouped = {}
        for (side,i),n in counts.items():
            bucket = grouped.setdefault(colors[side][i],{})
            bucket.setdefault(n,set()).add((side,i))
        for key,bucket in grouped.items():
            cell = classes[key]
            # Leave the largest subcell in place, including vertices that
            # have zero neighbors in this splitter.
            largest = max(bucket,key=lambda n:len(bucket[n]))
            untouched = len(cell)-sum(map(len,bucket.values()))
            keep = largest if len(bucket[largest]) > untouched else 0
            if keep and len(bucket)==1 and not untouched:
                continue
            if keep and untouched:
                bucket[0] = cell.difference(*bucket.values())
            for n,part in bucket.items():
                if n!=keep:
                    cell.difference_update(part)
                    add(part)
    if Counter(colors[0].values()) != Counter(colors[1].values()):
        raise _Check('重原子连接或氢的归属不同，可能发生质子转移，请核对。')
    return colors


def _mappings(ca, cb, ga, gb):
    core, a = ga[:2]
    b = gb[1]
    groups = {}
    for j in gb[0]:
        groups.setdefault(cb[j], []).append(j)
    # Prefer a constrained anchor, then grow a connected fragment. This
    # avoids trying the Cartesian product of all indistinguishable sites.
    order, visited, heap = [], set(), []
    def rank(x):
        return (-len(a[x]&visited),len(groups[ca[x]]),-len(a[x]),x)
    for i in core:
        heappush(heap,rank(i))
    while heap:
        i = heappop(heap)[-1]
        if i in visited:
            continue
        order.append(i)
        visited.add(i)
        for j in a[i]-visited:
            heappush(heap,rank(j))
    results, mapped, used = [], {}, set()
    trials = 0

    def search(depth):
        nonlocal trials
        if depth == len(order):
            if len(results) >= _MAX_MAPS:
                raise _Check('等价原子映射超过搜索上限，请人工核对。')
            results.append([mapped[i] for i in core])
            return
        i = order[depth]
        required = {mapped[n] for n in a[i] if n in mapped}
        for j in groups[ca[i]]:
            trials += 1
            if trials > _MAX_TRIALS:
                raise _Check('对称映射搜索超限，请人工核对。')
            if j in used or b[j]&used != required:
                continue
            used.add(j)
            mapped[i] = j
            search(depth+1)
            del mapped[i]
            used.remove(j)
    search(0)
    if not results:
        raise _Check('连接关系不一致，未找到保持元素和邻接的对应。')
    return results


def _rotations(source, target):
    """Batched row-vector Kabsch fits, including an improper diagnostic."""
    import numpy as np
    u, _, v = np.linalg.svd(source.transpose(0, 2, 1) @ target)
    u[:, :, -1] *= np.where(np.linalg.det(u @ v) < 0, -1., 1.)[:, None]
    proper = u @ v
    u[:, :, -1] *= -1.
    return proper, u @ v


def _axial_fit(a, b, ga, gb, mapping, initial, axis):
    """Use terminal H to resolve free rotations of a point or a linear core."""
    import numpy as np
    core, _, ha = ga[:3]
    hb = gb[2]
    h = [i for parent in core for i in ha[parent]]
    groups = [hb[j] for j in mapping if hb[j]]
    right = [[i for group in perm for i in group]
             for perm in product(*(permutations(g) for g in groups))]
    indices = np.empty((len(right),len(a)),dtype=int)
    indices[:,core] = mapping
    indices[:,h] = right
    if len(core) == 1:
        # Both origins are the single heavy atom, no extra translation.
        rotations, _ = _rotations(b[indices[:,h]],a[h])
    else:
        # Optimize only the remaining roll about the fitted heavy axis.
        src = b[indices[:,h]] @ initial
        ref = a[h]
        cosine = (src*ref).sum(axis=(1,2))-((src@axis)*(ref@axis)).sum(axis=1)
        sine = np.cross(src,ref).sum(axis=1) @ axis
        angle = np.arctan2(sine,cosine)[:,None,None]
        x,y,z = axis
        skew = np.array([[0,-z,y],[z,0,-x],[-y,x,0]])
        rotations = initial @ (np.eye(3)+ (1-np.cos(angle))*(skew@skew)-np.sin(angle)*skew)
    err = ((b[indices[:,h]] @ rotations-a[h])**2).sum(axis=(1,2))
    k = int(err.argmin())
    return indices[k], rotations[k], float(err[k])


def _fit(target, source, ga, gb, maps):
    import numpy as np
    core, _, ha = ga[:3]
    hb = gb[2]
    origin = target[core].mean(axis=0)
    a = target-origin
    b = source-source[gb[0]].mean(axis=0)
    index = np.array(maps)
    rot, reflected = _rotations(b[index],a[core])
    def errors(r):
        return np.sqrt(((b[index] @ r - a[core])**2).sum(axis=(1,2))/len(core))
    proper = errors(rot)
    mirror = float(errors(reflected).min())
    contenders = np.flatnonzero(proper <= proper.min()+1.e-8)
    has_h = len(core) != len(a)
    linear = False
    if has_h:
        _, spread, axes = np.linalg.svd(a[core],full_matrices=False)
        linear = len(core)==1 or spread[1] < 1.e-7
        if linear and len(contenders)*math.prod(math.factorial(len(g)) for g in ha.values()) > _MAX_AXIAL:
            raise _Check('线性骨架的氢原子排列超过搜索上限，请人工核对。')
    best = None
    for k in contenders:
        r = rot[k]
        if linear:
            order, r, h2 = _axial_fit(a,b,ga,gb,maps[k],r,axes[0])
        else:
            order = np.empty(len(a),dtype=int)
            order[core] = maps[k]
            h2 = 0.
            if has_h:
                placed = b @ r
                for i,j in zip(core,maps[k]):
                    if ha[i]:
                        # Parent-local permutations avoid a 6**N search for
                        # N methyl groups. Equivalent H cannot jump parents.
                        perms = np.array(list(permutations(hb[j])))
                        err = ((placed[perms]-a[ha[i]])**2).sum(axis=(1,2))
                        p = int(err.argmin())
                        order[ha[i]] = perms[p]
                        h2 += float(err[p])
        if best is None or h2 < best[0]-1.e-12:
            best = h2, order, r
            if h2 <= 1.e-12:
                break
    _, order, rotation = best
    aligned = b[order] @ rotation + origin
    errors = np.linalg.norm(aligned-target,axis=1)
    h = [i for parent in core for i in ha[parent]]
    return (order, aligned, float(np.sqrt(np.mean(errors[core]**2))),
            float(errors[core].max()), float(errors[h].max()) if h else None, mirror)


def _proton_ambiguity(a, b, ea, eb, ga, gb):
    """Equivalent heavy sites can hide a change of proton attachment."""
    import numpy as np
    ia, ib = ga[0], gb[0]
    if (len(a) == len(ia) or [ea[i] for i in ia] != [eb[i] for i in ib]
            or all(len(ga[2][i]) == len(gb[2][j]) for i,j in zip(ia,ib))):
        return False
    # If the original heavy numbering already fits well, do not silently
    # choose a graph automorphism that transfers a proton to a different site.
    target = a[ia]-a[ia].mean(axis=0)
    source = b[ib]-b[ib].mean(axis=0)
    rot, _ = _rotations(source[None],target)
    return bool(np.linalg.norm(source @ rot[0]-target,axis=1).max() < .25)


def _inverted(a, b, graph, colors):
    """Check local handedness as a global RMSD can hide one inverted center."""
    import numpy as np
    core, adj, h = graph[:3]
    ids = []
    for i in core:
        others = sorted(adj[i])+h[i]
        if (len(others) in (3,4) and len(h[i]) <= 1 and
                len({colors[j] for j in adj[i]}) == len(adj[i])):
            ids.append([i,*others[:3]])
    if not ids:
        return False
    def volume(xyz):
        pts = xyz[np.asarray(ids)]
        vec = pts[:,1:]-pts[:,:1]
        return np.linalg.det(vec/np.linalg.norm(vec,axis=2)[:,:,None])
    v, w = volume(a), volume(b)
    return bool(np.any((v*w < 0) & (np.minimum(abs(v),abs(w)) > .08)))


def _angles(a, b, graph):
    import numpy as np
    core, adj, hyd = graph[:3]
    ids = []
    for j in core:
        for k in sorted(adj[j]):
            if j >= k:
                continue
            starts, ends = sorted(adj[j]-{k}) or hyd[j], sorted(adj[k]-{j}) or hyd[k]
            outer = next(((i,l) for i in starts for l in ends if i!=l),None)
            if outer:
                ids.append([outer[0],j,k,outer[1]])
    if not ids:
        return []
    def angles(xyz):
        i,j,k,l = xyz[np.asarray(ids)].transpose(1,0,2)
        def norm(v):
            return np.linalg.norm(v,axis=1)
        axis = (k-j)/norm(k-j)[:,None]
        u, v = np.cross(axis,i-j), np.cross(axis,l-k)
        # Skip ill-defined dihedral angles at nearly collinear bonds.
        valid = (norm(u) > .1*norm(i-j)) & (norm(v) > .1*norm(l-k))
        angle = np.degrees(np.arctan2((np.cross(u,v)*axis).sum(axis=1),(u*v).sum(axis=1)))
        return valid, angle
    va, x = angles(a)
    vb, y = angles(b)
    changes = abs((x-y+180)%360-180)
    top = sorted(np.flatnonzero(va & vb),key=lambda n:-round(float(changes[n]),8))
    return [dict(ids=[i+1 for i in ids[n]],a=float(x[n]),b=float(y[n]),delta=float(changes[n]))
            for n in top[:6]]


def compare(left, right, threshold=.2):
    """Return a screening suggestion and an explicit one-based left→right map.

    RMSD and max refer to non-H atoms. No coordinate averaging, reflection
    or rewriting of the inputs is done. Angles are reported in degrees.
    """
    if type(threshold) not in (int,float) or not 0 < threshold <= 1.e5:
        raise ValueError('请提供有效的正数 RMSD 阈值。')
    out = dict(order=[],aligned=[],rmsd=None,max=None,mirror=None,hydrogen=None,dihedrals=[])
    def report(status, reason):
        return dict(out,status=status,reason=reason)
    try:
        import numpy as np
        ea, eb = _elements(left), _elements(right)
        if Counter(ea)!=Counter(eb):
            return report('incompatible','元素组成或原子数不同。')
        a,b = (np.array([r[1:] for r in rows],dtype=float) for rows in (left,right))
        ga,gb = _graph(ea,a),_graph(eb,b)
        ca,cb = _colors((ea,eb),(ga,gb))
        mappings = _mappings(ca,cb,ga,gb)
        order, fitted, rmsd, maximum, hmax, mirror = _fit(a,b,ga,gb,mappings)
    except _Check as exc:
        return report('review',str(exc))
    except ImportError:
        return report('review','本机缺少 NumPy，未完成叠合。')
    except np.linalg.LinAlgError:
        return report('review','未能可靠地完成刚体配准。')
    out.update(order=(order+1).tolist(),aligned=[[e,*p] for e,p in zip(ea,fitted.tolist())])
    if all(el=='H' for el in ea):
        out.update(hydrogen=maximum)
        return report('review','结构不含重原子，仅展示全氢叠合。')
    torsions = _angles(a,fitted,ga)
    out.update(rmsd=rmsd,max=maximum,hydrogen=hmax,mirror=mirror,dihedrals=torsions)
    if (mirror+1.e-6 < .5*rmsd and mirror < .1) or _inverted(a,fitted,ga,ca):
        return report('review','疑似镜像或局部立体构型翻转，仅显示正旋转叠合。')
    if ga[4] or gb[4]:
        return report('review','检测到多个分离片段，请核对连接与片段对应。')
    if ga[3] or gb[3]:
        return report('review','原子间距接近连接判据边界，请核对实际成键。')
    if _proton_ambiguity(a,b,ea,eb,ga,gb):
        return report('review','原重原子编号可直接叠合，但氢归属改变，请核对质子位置。')
    if rmsd > threshold+1.e-9:
        return report('different','重原子 RMSD 超过阈值。')
    if maximum > min(.5,2*threshold)+1.e-9:
        return report('different','局部重原子位移过大，请核对。')
    if hmax is not None and hmax > .35:
        return report('review','氢原子位置相差超过 0.35 Å，请核对质子位置或转子取向。')
    if torsions and torsions[0]['delta'] > 25:
        return report('different','关键二面角变化超过 25°。')
    return report('candidate','重原子叠合符合阈值，请核对原子映射和立体构型。')
