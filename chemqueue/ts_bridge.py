"""Read-only import of completed TSFlow results from the local v2 job store.

No paths are accepted from ChemQueue. TSFlow can externalize selected JSON
fields; each is read only at its fixed job-relative path and verified first.
"""
from contextlib import closing
import hashlib
import json
import math
import sqlite3

import quality
import tsflow_local as flow


_DATA = flow._ROOT / 'data'
_LIMIT = 48 * 1024 * 1024
_FREQ = 'frequency_analysis'
_EXTERNAL = {
    'irc_frames': 'irc-trajectory-json',
    'irc_endpoint_a_relaxation': 'endpoint-a-relaxation-json',
    'irc_endpoint_b_relaxation': 'endpoint-b-relaxation-json',
}
_LABEL = dict(reactant='反应物', product='产物', guess='TS 初猜', ts='过渡态候选',
              forward='正向 IRC', reverse='反向 IRC', optForward='正向端点优化',
              optReverse='反向端点优化')


def _db():
    if not flow._configured():
        raise ValueError('请先配置 TSFlow 原版目录。')
    p = _DATA / 'jobs.sqlite3'
    if p.resolve(strict=True) != p or not p.is_file():
        raise ValueError('TSFlow 数据目录异常。')
    # A closed WAL database can otherwise create new sidecars when reopened.
    wal = p.with_name(p.name+'-wal')
    shm = p.with_name(p.name+'-shm')
    for sidecar in (wal, shm):
        if sidecar.resolve() != sidecar:
            raise ValueError('TSFlow 任务库的辅助文件路径异常。')
    if wal.exists() and not shm.exists():
        raise ValueError('TSFlow 任务库正在切换状态，请稍后刷新。')
    options = '?mode=ro' if wal.exists() else '?mode=ro&immutable=1'
    conn = sqlite3.connect(p.as_uri()+options, uri=True, timeout=2)
    try:
        conn.execute('PRAGMA query_only=ON')
        conn.execute('PRAGMA trusted_schema=OFF')
    except sqlite3.Error:
        conn.close()
        raise
    return conn


def list_available(demo=False):
    if demo:
        return []
    items = []
    try:
        with closing(_db()) as db:
            for job_id, calculation, name in db.execute("""
                    SELECT id, json_extract(request_json,'$.calculation') AS calc,
                           json_extract(request_json,'$.structure.name')
                    FROM jobs WHERE status='succeeded' AND result_json IS NOT NULL
                    AND json_valid(request_json) AND calc IN (?,?)
                    ORDER BY updated_at DESC, id LIMIT 100""", (flow._TS, _FREQ)):
                try:
                    flow._id(job_id)
                except ValueError:
                    continue
                items.append(dict(id=job_id, calculation=calculation,
                                  name=name[:255] if isinstance(name,str) and name else job_id[:8]))
    except (sqlite3.Error, OSError, ValueError, RuntimeError):
        return []
    return items


def _artifact(job_id, key, index, remaining):
    artifact = _EXTERNAL[key]
    refs = [r for r in index if isinstance(r,dict) and r.get('artifact_id') == artifact]
    if len(refs) != 1:
        raise ValueError()
    ref = refs[0]
    filename = artifact+'.json'
    size = ref.get('size_bytes')
    if (ref.get('relative_path') != job_id+'/'+filename or ref.get('media_type') != 'application/json'
            or type(size) is not int or not 0 < size <= remaining):
        raise ValueError()
    path = _DATA / 'artifacts' / job_id / filename
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError()
    with path.open('rb') as stream:
        raw = stream.read(size+1)
    if len(raw) != size or hashlib.sha256(raw).hexdigest() != ref.get('sha256'):
        raise ValueError()
    return json.loads(raw), size


def _load(job_id, warnings):
    with closing(_db()) as db:
        row = db.execute("""
            SELECT request_json,result_json,result_external_fields_json,artifacts_json
            FROM jobs WHERE id=? AND status='succeeded' AND result_json IS NOT NULL
            AND length(CAST(request_json AS BLOB))+length(CAST(result_json AS BLOB))
                +length(CAST(coalesce(artifacts_json,'') AS BLOB))
                +length(CAST(coalesce(result_external_fields_json,'') AS BLOB))<=?""",
            (job_id,_LIMIT)).fetchone()
    if not row:
        raise ValueError('未找到已完成的 TSFlow 结果，或文件过大。请刷新任务列表。')
    req, res = json.loads(row[0]), json.loads(row[1])
    external, index = json.loads(row[2] or '[]'), json.loads(row[3] or '[]')
    if not all(isinstance(obj,dict) for obj in (req,res)) or not all(
            isinstance(obj,list) for obj in (external,index)):
        raise ValueError('TSFlow 任务记录格式异常。')
    remaining = _LIMIT - sum(len((value or '').encode('utf-8')) for value in row)
    for key in _EXTERNAL:
        if key not in external:
            continue
        res.pop(key, None)
        try:
            res[key], size = _artifact(job_id, key, index, remaining)
            remaining -= size
        except (ValueError, OSError, RecursionError, RuntimeError):
            warnings.append('TSFlow 的一份 IRC 附件缺失、过大或校验失败，已跳过。')
    return req, res


def _number(v):
    return type(v) in (float, int) and abs(v) < 1e12 and math.isfinite(v)


def _triple(v):
    return isinstance(v,list) and len(v)==3 and all(_number(x) and abs(x)<=1e5 for x in v)


def _structure(raw, key, ref=None):
    if not isinstance(raw,dict):
        raise ValueError('TSFlow 缺少'+_LABEL[key]+'坐标。')
    entries = raw.get('atoms')
    charge, spin = raw.get('charge'), raw.get('spin')
    if (not isinstance(entries,list) or not 1 <= len(entries) <= 512 or type(charge) is not int
            or type(spin) is not int or spin < 1):
        raise ValueError('请检查 TSFlow 结构及电荷和多重度，验证支持 1 至 512 个原子。')
    atoms = []
    for atom in entries:
        if (not isinstance(atom,dict) or not isinstance(atom.get('symbol'),str)
                or atom['symbol'] not in flow._Z or not _triple(atom.get('position'))):
            raise ValueError('TSFlow 的元素或坐标不完整。')
        atoms.append([atom['symbol'], *atom['position']])
    if ref and (charge != ref['charge'] or spin != ref['multiplicity']
                or [a[0] for a in atoms] != [a[0] for a in ref['atoms']]):
        raise ValueError('TSFlow 结构的元素、原子顺序或电荷与多重度不一致。')
    return dict(atoms=atoms, charge=charge, multiplicity=spin, label='TSFlow · '+_LABEL[key],
                complete=True, normal=True, optimized=False, freqOK=False,
                imaginary=[], frequencies=[], modes=[])


def _frequency(ts, req, res, standalone, warnings):
    freq = res.get('frequencies_cm1')
    if not isinstance(freq,list) or not freq or len(freq) > 3*len(ts['atoms']) or not all(map(_number,freq)):
        warnings.append('TSFlow 未提供可用的频率列表。')
        return
    # Keep even the weak negative frequencies omitted by TSFlow's configured
    # threshold. The displacement belongs only to its first *reported* mode.
    neg = [x for x in freq if x < 0]
    ts.update(frequencies=freq, imaginary=neg)
    reported = res.get('imaginary_frequencies_cm1')
    ordered = iter(neg)
    if not isinstance(reported,list) or any(not _number(f) or f not in ordered for f in reported):
        warnings.append('TSFlow 的虚频摘要与完整频率列表不一致，需复核。')
        return
    if neg != reported:
        warnings.append('已保留 TSFlow 虚频摘要中未列出的负频，请核对弱虚频与阈值。')
        # Preserve ALL negative frequencies as the raw evidence. Only the
        # reported subset is associated with TSFlow's primary displacement.
        ts['reportedImaginary']=reported[:]
    n = len(ts['atoms'])
    mode = res.get('primary_imaginary_mode')
    if (reported and isinstance(mode,list) and len(mode)==n and all(map(_triple, mode))
            and any(any(v) for v in mode)):
        ts['modes'] = [dict(frequency=reported[0],vectors=mode)]
    elif neg:
        warnings.append('TSFlow 未提供与虚频对应的完整位移向量。')
    active = res.get('active_atom_indices' if standalone else 'frequency_active_atom_indices')
    rigid = 5 if n >= 2 and quality._linear(ts['atoms']) else 6
    params = req.get('parameters', {})
    limit = params.get('maximum_hessian_asymmetry', .05) if isinstance(params,dict) else None
    residual = res.get('hessian_asymmetry_relative')
    if (not isinstance(active,list) or not all(type(i) is int for i in active)
            or sorted(active) != list(range(n)) or res.get('rigid_body_projection_applied') is not True
            or res.get('rigid_mode_count') != rigid or len(freq) != 3*n-rigid
            or not _number(limit) or not _number(residual) or not 0 <= residual <= limit <= 1
            or (not standalone and (res.get('frequency_scope') != 'full'
                    or res.get('frequency_analysis_performed') is not True
                    or res.get('hessian_quality_valid') is not True))):
        warnings.append('未确认完整体系的振动模式数或 Hessian 质量，频率仅供查看。')
        return
    ts['freqOK'] = True


def _same(a, b):
    return len(a)==len(b) and all(x[0]==y[0] and math.dist(x[1:],y[1:]) <= 1e-5 for x,y in zip(a,b))


def _relax(roles, key, side, data, warnings):
    if not isinstance(data,dict) or data.get('performed') is not True:
        warnings.append(_LABEL[key]+'缺少端点优化结果。')
        return
    role = 'optForward' if key=='forward' else 'optReverse'
    try:
        start = _structure(data.get('initial_structure'),role,roles[key])
        opt = _structure(data.get('relaxed_endpoint_structure'),role,roles[key])
        if data.get('endpoint') != 'endpoint_'+side or not _same(start['atoms'],roles[key]['atoms']):
            raise ValueError()
    except ValueError:
        warnings.append(_LABEL[role]+'的起点与该侧 IRC 末点无法核对，已跳过。')
        return
    good = bool(data.get('converged') is True and not data.get('error')
                and data.get('final_structure_label') == 'relaxed_contact_minimum')
    opt.update(startAtoms=start['atoms'], optimized=good, normal=good,
               complete=good and roles[key]['complete'])
    roles[role] = opt
    if not good:
        warnings.append(_LABEL[role]+'未确认收敛。')


def _branches(roles, res, warnings):
    frames = res.get('irc_frames')
    f, r = res.get('irc_forward_frame_count'), res.get('irc_reverse_frame_count')
    if res.get('irc_performed') is not True or not frames:
        warnings.append('TSFlow 没有可用的双向 IRC 轨迹。')
        return
    # TSFlow stores reverse endpoint → TS → forward endpoint. Both counts
    # include the shared TS, which need not be the midpoint or highest energy.
    if (not isinstance(frames,list) or type(f) is not int or type(r) is not int
            or min(f,r)<2 or len(frames)!=f+r-1):
        warnings.append('TSFlow 的正反向帧数与合并路径不符，无法定位分界。')
        return
    ts = roles['ts']
    path = []
    for frame in frames:
        if not isinstance(frame,dict):
            raise ValueError()
        data = _structure(frame.get('structure'),'ts',ts)
        energy = frame.get('energy_ev')
        path.append(dict(atoms=data['atoms'], energy=energy/27.211386245988 if _number(energy) else None,
                         point=abs(len(path)-(r-1))))
    if not _same(path[r-1]['atoms'], ts['atoms']):
        warnings.append('TSFlow 的 IRC 起点与过渡态不一致，已跳过路径。')
        return
    for key,side,part in [('reverse','a',path[r-1::-1]),('forward','b',path[r-1:])]:
        complete = bool(res.get('irc_path_complete') is True and not res.get('irc_error')
                        and res.get('irc_'+key+'_inner_loop_failed') is False)
        branch = _structure(frames[0 if side=='a' else -1]['structure'],key,ts)
        if len(part)>50:
            part = [part[round(i*(len(part)-1)/49)] for i in range(50)]
        branch.update(startAtoms=part[0]['atoms'],frames=part,energyUnit='Eh',
                      normal=complete, complete=complete)
        roles[key] = branch
        if not complete:
            warnings.append(_LABEL[key]+'未确认路径完整性，请核对计算状态。')
        _relax(roles,key,side,res.get('irc_endpoint_'+side+'_relaxation'),warnings)
    if 'optReverse' in roles or 'optForward' in roles:
        warnings.append('TSFlow 未提供优化端点的独立频率，请补充频率计算核实极小值。')
    if res.get('irc_validation_passed') is not True:
        warnings.append('TSFlow 未确认 IRC 验证通过，请复核两端结构及原始任务诊断。')


def _pairs(req, n):
    """Only explicitly requested forming/breaking pairs, never topology guesses."""
    selected = req.get('reaction_coordinates')
    pairs = []
    if isinstance(selected,list):
        for pair in selected[:64]:
            if not isinstance(pair,dict) or pair.get('kind') not in ('forming','breaking'):
                continue
            i,j = pair.get('atom_i'),pair.get('atom_j')
            if type(i) is int and type(j) is int and 0<=i<n and 0<=j<n and i!=j:
                pairs.append(dict(a=i+1,b=j+1,kind='form' if pair['kind']=='forming' else 'break'))
    return pairs


def read(job_id, demo=False):
    if demo:
        raise ValueError('演示模式不读取本机 TSFlow 任务。')
    job_id = flow._id(job_id)
    warnings = []
    try:
        req,res = _load(job_id,warnings)
    except (sqlite3.Error, OSError, RuntimeError, json.JSONDecodeError, UnicodeError):
        raise ValueError('无法读取本机 TSFlow 任务库，请检查安装与数据格式。') from None
    standalone = req.get('calculation') == _FREQ
    if not standalone and req.get('calculation') != flow._TS:
        raise ValueError('请选用已完成的过渡态或频率任务。')
    ts = _structure(res.get('structure' if standalone else 'transition_state'),'ts')
    roles = dict(ts=ts)
    if standalone:
        ts['label'] = 'TSFlow · 独立频率'
        warnings.append('独立频率任务未提供过渡态优化及 IRC 记录，请分别核实。')
    else:
        # The generic converged flag is for the path optimizer, not the saddle.
        ts['optimized'] = all(res.get(k) is True for k in (
            'saddle_refinement_performed','saddle_refinement_converged','transition_state_stationary'))
        if not ts['optimized']:
            warnings.append('TSFlow 未确认过渡态精修收敛并达到驻点要求。')
        for key,field in [('reactant','structure'),('product','product_structure'),
                          ('guess','transition_state_guess')]:
            if req.get(field) is not None:
                roles[key] = _structure(req[field],key,ts)
            elif key != 'guess':
                warnings.append('TSFlow 未提供'+_LABEL[key]+'结构。')
        try:
            _branches(roles,res,warnings)
        except ValueError:
            warnings.append('TSFlow 的 IRC 轨迹含无效坐标或原子顺序不符，已跳过。')
    _frequency(ts,req,res,standalone,warnings)
    model = req.get('model_name')
    for data in roles.values():
        data.update(program='TSFlow',method='TSFlow / '+model[:120] if isinstance(model,str) else 'TSFlow',
                    levelKnown=isinstance(model,str) and 0<len(model.strip())<=120 and len(model)<=120,
                    label=data['label']+' · '+job_id[:8])
    return dict(roles=roles,warnings=warnings,bonds=_pairs(req,len(ts['atoms'])) if not standalone else [])

