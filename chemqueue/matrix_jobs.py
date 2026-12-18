"""Read-only project jobs, receipt-bound workflows and exact retry links."""

import json
import posixpath
import re

import dispatch
import folder_scope


_FOLDER = re.compile(r'LQ_[0-9a-f]{16}_([A-Za-z][A-Za-z0-9_]{0,14})')
_KEYS = ('user', 'id', 'runKey')
_CONFLICT = '多步批次的作业、目录或运行标识不一致，请核对原批次。'


def _ref(job):
    return {k: job[k] for k in _KEYS}


def _key(ref):
    if isinstance(ref, dict) and all(isinstance(ref.get(k), str) for k in _KEYS):
        return tuple(ref[k] for k in _KEYS)
    return None


def _object(raw):
    try:
        value = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _receipts(db, job=None):
    # The journal is lazy. Do not initialize it or reconcile uncertain
    # submissions simply because the user opened a matrix.
    if db.execute("""SELECT count(*) FROM sqlite_master WHERE type='table'
                    AND name IN ('batch_items','batches')""").fetchone()[0] != 2:
        return
    # The receipt table only exists after the first new-version batch.
    history = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='flow_receipts'").fetchone()
    proof = ('f.origin, f.pins, p.pins AS original_pins' if history else
             'NULL AS origin, NULL AS pins, NULL AS original_pins')
    joins = ("""LEFT JOIN flow_receipts f ON f.folder=i.folder
                LEFT JOIN flow_receipts p ON p.folder=f.origin""" if history else '')
    sql = """SELECT b.id,b.u,b.settings,i.job_id,i.folder,i.run,i.file,%s
             FROM batch_items i JOIN batches b ON b.id=i.batch %s
             WHERE i.state='accepted' AND i.moved IS NULL""" % (proof,joins)
    if job is None:
        yield from db.execute(sql)
    else:
        yield from db.execute(sql + ' AND b.u=? AND i.job_id=?', (job['user'], job['id']))


def _matches(job, row):
    path = (job.get('workdir') or '').rstrip('/')
    folder = _FOLDER.fullmatch(row['folder'] or '')
    if (not folder or not row['run'] or job['runKey'] != row['run']
            or not path.startswith('/') or posixpath.normpath(path) != path
            or posixpath.basename(path) != row['folder']):
        return False
    log = posixpath.join(path, folder[1] + '.log')
    return not job.get('batchLog') or job['batchLog'] == log


def _reuse(row, settings):
    """A retry alone is not proof of reuse. Bind both workflow receipts."""
    meta = settings.get('continuation')
    if not isinstance(meta, dict) or not row['origin'] or row['origin'] != meta.get('folder'):
        return None
    hashes = meta.get('hashes')
    batch = meta.get('batch')
    stem = _FOLDER.fullmatch(row['folder'])[1]
    if (not isinstance(batch, str) or not re.fullmatch('[1-9][0-9]{0,17}', batch)
            or int(batch) >= row['id'] or not isinstance(hashes, dict) or len(hashes) != 6
            or any(not isinstance(v, str) or not re.fullmatch('[0-9a-f]{64}', v)
                   for v in hashes.values())):
        return None
    inputs = [stem+'.'+row['file'].rsplit('.',1)[-1].lower(), stem+'.freq.gjf']
    files = set(inputs) | {stem+'.opt.log', stem+'.freq.log', stem+'.freq.chk'}
    other = set(hashes) - files
    if len(other) != 1 or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.+-]{0,119}\.chk', other.pop(), re.I):
        return None
    for raw in (row['pins'], row['original_pins']):
        pins = _object(raw)
        if not pins or any(pins.get(k) != hashes[k] for k in inputs):
            return None
    return dict(batch=batch, folder=row['origin'], hashes=hashes)


def _attach(job, row):
    """Exclude recycled IDs. A same-run contradiction needs explicit review."""
    path = (job.get('workdir') or '').rstrip('/')
    if row['run'] != job['runKey'] and posixpath.basename(path) != row['folder']:
        return
    settings = _object(row['settings'])
    if settings is None:
        job.update(retryOf=None, pipeline=None, pipelineIssue=_CONFLICT)
        return
    if not settings.get('pipeline') and not settings.get('retryOf') and not job.get('retryOf'):
        return
    if not _matches(job, row) or settings.get('user') != job['user']:
        job['retryOf'] = None
        if settings.get('pipeline'):
            job.update(pipeline=None, pipelineIssue=_CONFLICT)
        return
    if settings.get('pipeline'):
        spec = _object(settings['pipeline'])
        if (job.get('pipeline') or job.get('pipelineIssue') or not isinstance(spec, dict)
                or spec.get('end') not in ('freq', 'sp') or spec.get('target') not in ('min', 'ts')
                or not re.fullmatch(r'[^/\\]+\.(?:gjf|com)', row['file'] or '', re.I)):
            job.update(pipeline=None, pipelineIssue=_CONFLICT)
            return
        job['pipeline'] = dict(spec=spec, status=None, batch=str(row['id']), folder=row['folder'])
        reuse = _reuse(row, settings)
        if reuse:
            job['pipeline']['reuse'] = reuse
    # A recovered submission may only have its original retry reference in
    # the batch settings. Do not infer links by similar job or file names.
    origin = settings.get('retryOf')
    if job.get('retryOf') and job['retryOf'] != origin:
        job['retryOf'] = None
    else:
        job['retryOf'] = origin


def collect(services, project):
    """Project membership uses the current ledger, including automatic projects.

    None selects all projects. An empty string matches only an empty project.
    Links may cross projects or accounts, but do not add unrelated jobs to rows.
    """
    db = services.ledger
    jobs = {}
    rows = []
    with db.lock:
        for row in db.db.execute('SELECT * FROM tasks ORDER BY seen DESC, u, id DESC'):
            if folder_scope.hidden_row(db,row):
                continue
            j = json.loads(row['job'])
            j.setdefault('runKey', '')  # Legacy records, including the offline examples.
            if not _key(j) or (j['user'], j['id']) != (row['u'], row['id']):
                continue
            j.update(pipeline=None, retryOf=j.get('retryOf'), retriedBy=[])
            jobs[j['user'], j['id']] = j
            if project is None or project == row['project']:
                j.update(active=bool(row['active']), project=row['project'], seen=row['seen'],
                         flag=row['flag'], report=json.loads(row['report']))
                rows.append(j)
        for row in _receipts(db.db):
            j = jobs.get((row['u'], row['job_id']))
            if j:
                _attach(j, row)
    for j in jobs.values():
        key = _key(j['retryOf'])
        origin = jobs.get(key[:2]) if key else None
        if origin is None or origin is j or _key(origin) != key:
            j['retryOf'] = None
        else:
            j['retryOf'] = _ref(origin)
            origin['retriedBy'].append(_ref(j))
    return rows


def _bound(services, job):
    """Re-resolve identity and the journal independently of supplied fields."""
    if not _key(job) or not job['runKey'] or not isinstance(job.get('pipeline'), dict):
        raise ValueError(_CONFLICT)
    with services.ledger.lock:
        current = services.job_record(_ref(job))
        current.update(pipeline=None)
        for row in _receipts(services.ledger.db, current):
            _attach(current, row)
    plan = current['pipeline']
    report = current['report']
    if (not plan or any(plan[k] != job['pipeline'].get(k) for k in ('spec', 'folder', 'batch'))
            or plan.get('reuse') != job['pipeline'].get('reuse')
            or any(current.get(k) != job.get(k) for k in ('workdir', 'project', 'active', 'flag'))
            or report.get('sourceConflict') or (current.get('batchLog') and report.get('path')
                                                 and current['batchLog'] != report['path'])):
        raise ValueError(_CONFLICT)
    return dict(batch=plan['batch'], folder=plan['folder'])


def stage_status(services, job):
    """On explicit request, read the actual stage record for a collected job.

    Keep network I/O outside the ledger lock. Missing run keys are rejected
    before dispatch has a chance to reconcile a journal receipt.
    """
    ref = _bound(services, job)
    result = dispatch._status(services, ref)
    if (_bound(services, job) != ref or result.get('workdir') != job['workdir']
            or not result.get('demo') and result.get('job') != _ref(job)):
        raise ValueError(_CONFLICT)
    times = [s['time'] for s in result['steps'] if s['state'] != 'WAIT']
    if any(a > b for a, b in zip(times, times[1:])):
        raise ValueError('阶段记录时间顺序异常，请核实原作业。')
    reuse = job['pipeline'].get('reuse')
    if reuse and not result.get('demo') and result['steps'][-1]['state']=='OK':
        files = {f['name']:f['sha256'] for f in result['files']}
        if any(files.get(k)!=v for k,v in reuse['hashes'].items()):
            raise ValueError('续算归档与原步骤摘要不符，请核实优化和频率文件。')
    return result
