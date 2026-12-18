"""Portable local records. The caller owns the ledger lock and transaction.

Only recognized fields cross the archive boundary. A journal entry contains no
input, approval or dispatcher state. A restored batch cannot submit anything.
"""
import json
import math
import posixpath
import re
from collections import defaultdict
from pathlib import PurePosixPath, PureWindowsPath

import batch
import dispatch
import lineage
import lineage_model as model
import matrix
import matrix_jobs
import presets
import profiles

_KINDS = ('batches', 'presets', 'lineage', 'matrix')
_FOLDER = matrix_jobs._FOLDER
_HEX = re.compile('[0-9a-f]{64}')
_LIMIT = 128 * 1024**2


def _check(value):
    if not value:
        raise ValueError('备份中的记录格式或关联无效。')


def _keys(data, required, optional=''):
    needed = set(required.split())
    _check(isinstance(data, dict) and needed <= data.keys() <= needed | set(optional.split()))


def _text(value, size=512):
    _check(model.energy._text(value, size))


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _timestamp(value):
    _check(_number(value) and 0 < value < 2**48)


def _unique(pairs):
    data = dict(pairs)
    _check(len(data) == len(pairs))
    return data


def _loads(raw):
    return json.loads(raw, object_pairs_hook=_unique)


def _tables(con):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def extract(con):
    """Read only durable, named application records, never arbitrary saves."""
    tables = _tables(con)
    out = {k: [] for k in _KINDS}
    by_id, by_folder = {}, {}
    if 'batches' in tables:
        for bid, ts, user, settings in con.execute('SELECT id,ts,u,settings FROM batches ORDER BY id'):
            row = dict(id=bid, ts=ts, u=user, settings=_loads(settings), items=[])
            by_id[bid] = row
            out['batches'].append(row)
    if 'batch_items' in tables:
        for r in con.execute('''SELECT batch,slot,folder,file,source,digest,state,job_id,run,moved
                                 FROM batch_items ORDER BY batch,slot'''):
            item = dict(r)
            bid = item.pop('batch')
            _check(bid in by_id)
            by_id[bid]['items'].append(item)
            by_folder[item['folder']] = item
    if 'flow_receipts' in tables:
        for folder, origin, pins in con.execute('SELECT folder,origin,pins FROM flow_receipts'):
            _check(folder in by_folder)
            by_folder[folder].update(origin=origin, pins=_loads(pins))
    if 'batch_presets' in tables:
        out['presets'] = [dict(name=n, version=v, ts=t, settings=_loads(raw)) for n,v,t,raw in
                          con.execute('SELECT name,version,ts,data FROM batch_presets ORDER BY name,version')]
    if 'lineage_snapshots' in tables:
        out['lineage'] = [dict(id=k, at=t, label=name, body=_loads(body)) for k,t,name,body in
                          con.execute('SELECT id,at,label,body FROM lineage_snapshots ORDER BY rowid')]
    if 'saves' in tables:
        for k, raw in con.execute('SELECT k,v FROM saves WHERE k GLOB ? ORDER BY k', (matrix._PREFIX+'*',)):
            plan = _loads(raw)
            _check(isinstance(plan, dict) and k == matrix._PREFIX + matrix._digest(plan.get('project')))
            out['matrix'].append(plan)
    validate(out)
    return out


def _settings(s, user):
    _keys(s, 'user parent project cores memory hours executable queue sync retryOf',
          'pipeline schedule continuation')
    _check(s['user'] == user and user in profiles.BACKUP_PROFILES and s['sync'] in ('0', '1', 'account'))
    _text(s['project'], 80)
    _text(s['parent'])
    _check(s['parent'] and not any(p.startswith('.') for p in s['parent'].split('/')))
    _check(not s['parent'].startswith('~') or s['parent'] == '~' or s['parent'].startswith('~/'))
    for field, limit, _ in batch._NUMBERS:
        _check(re.fullmatch('[1-9][0-9]{0,3}', s[field]) and int(s[field]) <= limit)
    _text(s['executable'], 250)
    _check(re.fullmatch(r'(?:/(?:[A-Za-z0-9_][A-Za-z0-9_.+-]*/)*)?g16', s['executable']))
    _check(re.fullmatch(r'(?:[A-Za-z0-9][a-zA-Z0-9_-]{0,30})?', s['queue']))
    if s['retryOf'] is not None:
        ref = s['retryOf']
        _keys(ref, 'user id runKey')
        _check(ref['user'] in profiles.BACKUP_PROFILES and re.fullmatch('[a-zA-Z0-9_-]{0,80}',ref['runKey']))
        profiles.job_key(ref['user'],ref['id'],backup=True)
    if 'schedule' in s:
        _check(isinstance(s['schedule'], str))
        _loads(s['schedule'])
        dispatch.config(s)
    if 'pipeline' in s:
        _check(isinstance(s['pipeline'], str) and len(s['pipeline']) <= 4096)
        spec = _loads(s['pipeline'])
        _keys(spec, 'target end freq', 'sp')
        _check(spec['target'] in ('min', 'ts') and spec['end'] in ('freq', 'sp'))
        presets.pipeline._route(spec['freq'])
        if spec['end'] == 'sp' or spec.get('sp', '') != '':
            presets.pipeline._route(spec['sp'])
        return spec


def _batch(row):
    _keys(row, 'id ts u settings items')
    _check(presets._integer(row['id'], 10**18-1) and presets._integer(row['ts'], 2**48))
    s, items = row['settings'], row['items']
    spec = _settings(s, row['u'])
    _check(isinstance(items, list) and 1 <= len(items) <= 50)
    _check(not s['retryOf'] or len(items) == 1)
    if 'continuation' in s:
        _check(s['retryOf'] and spec and spec['end'] == 'sp')
        c = s['continuation']
        _keys(c, 'batch folder limit oldSp oldHours hashes')
        _check(type(c['limit']) is int and 0 <= c['limit'] <= 50 and isinstance(c['hashes'], dict))
        _check(isinstance(c['batch'], str) and re.fullmatch('[1-9][0-9]{0,17}', c['batch']))
    names = set()
    for slot, item in enumerate(items):
        _keys(item, 'slot folder file source digest state job_id run moved', 'pins origin')
        _check(type(item['slot']) is int and item['slot'] == slot)
        match = _FOLDER.fullmatch(item['folder'])
        _check(match and _HEX.fullmatch(item['source']) and _HEX.fullmatch(item['digest']))
        _text(item['file'], 224)
        _check(re.fullmatch(r'[^/\\]{1,220}\.(?:gjf|com)', item['file'], re.I))
        _check(item['file'].lower() not in names)
        names.add(item['file'].lower())
        _check(item['state'] in ('waiting', 'unsent', 'unknown', 'accepted'))
        if item['state'] == 'accepted':
            profiles.job_key(row['u'],item['job_id'],backup=True)
            _check(re.fullmatch('[a-zA-Z0-9_-]{0,80}', item['run']))
        else:
            _check(item['job_id'] == item['run'] == '')
        if item['moved'] is not None:
            _check(item['state'] in ('waiting', 'unsent') and type(item['moved']) is int
                   and row['id'] < item['moved'] and 'continuation' not in s)
        # Older multi-step receipts predate the workflow hash table.
        _check(('pins' in item) == ('origin' in item))
        if 'pins' in item:
            _check(spec and isinstance(item['pins'], dict))
            name = match[1]
            inputs = {name+'.'+item['file'].rsplit('.',1)[1].lower(), name+'.freq.gjf'}
            if spec['end'] == 'sp':
                inputs.add(name+'.sp.gjf')
            _check(item['pins'].keys() == inputs | {profiles.script_name(s['user'],backup=True), 'pipeline-run.sh'}
                   and all(_HEX.fullmatch(v) for v in item['pins'].values()))
        _check(item.get('origin') == s.get('continuation', {}).get('folder'))


def _relations(rows):
    """Validate complete links before resolving any target against the local DB."""
    by_id, folders, edges = {}, {}, defaultdict(set)
    for row in rows:
        _batch(row)
        _check(row['id'] not in by_id)
        by_id[row['id']] = row
        for item in row['items']:
            _check(item['folder'] not in folders)
            folders[item['folder']] = row, item
    targets = set()
    for row, item in folders.values():
        bid, s = row['id'], row['settings']
        if item['moved'] is not None:
            target = by_id[item['moved']]
            _check(target['u'] == row['u'] and s['retryOf'] == target['settings']['retryOf'])
            key = (target['id'], item['file'])
            _check(key not in targets and any((j['source'], j['file']) == (item['source'], item['file'])
                                               for j in target['items']))
            targets.add(key)
            edges[bid].add(target['id'])
            edges[target['id']].add(bid)
        if 'continuation' in s:
            c = s['continuation']
            parent, original = folders[c['folder']]
            old = parent['settings']
            _check(c['batch'] == str(parent['id']) and row['u'] == parent['u'] and original['run']
                   and item['file'] == original['file'] and original['state'] == 'accepted'
                   and s['retryOf'] == dict(user=row['u'], id=original['job_id'], runKey=original['run'])
                   and c['oldHours'] == old['hours'] and c['oldSp'] == _loads(old['pipeline'])['sp']
                   and s.get('schedule') == old.get('schedule')
                   and c['limit'] == (dispatch.config(old)['limit'] if 'schedule' in old else 0))
            proof = dict(item, id=bid, pins=model.encode(item['pins']), original_pins=model.encode(original['pins']))
            _check(matrix_jobs._reuse(proof, s))
            edges[bid].add(parent['id'])
            edges[parent['id']].add(bid)
    return edges


def _scalars(values, allowed):
    _check(isinstance(values, dict) and values.keys() <= set(allowed))
    for value in values.values():
        if isinstance(value, str):
            _text(value, 2048)
        else:
            _check(value is None or type(value) is bool or _number(value))


def _source(src):
    _keys(src, 'label origin files job remote manual fields target correction evidence')
    _text(src['label'])
    _text(src['origin'])
    _text(src['evidence'])
    _check(src['target'] in (None, 'min', 'ts'))
    _keys(src['job'], '', 'user id runKey')
    for value in src['job'].values():
        _text(value)
    remote = src['remote']
    if remote != {}:
        _keys(remote, 'batch manifest workdir')
        _text(remote['workdir'], 1024)
        _check(re.fullmatch('[1-9][0-9]{0,18}', remote['batch']) and _HEX.fullmatch(remote['manifest']))
    _scalars(src['manual'], model.energy._MISSING)
    _scalars(src['fields'], model.FIELDS)
    _check(isinstance(src['files'], dict) and set(src['files']) in (set(), {'log'}, {'opt','freq','sp'}))
    for file in src['files'].values():
        _scalars(file, ('name','sha256','method','basis','energy','gibbs'))
        _text(file['name'])
        _check(_HEX.fullmatch(file['sha256']))
    qh = src['correction']
    if qh is not None:
        if 'issue' in qh:
            _keys(qh, 'issue')
            _text(qh['issue'])
        else:
            _keys(qh, 'low entropyDelta scaleDelta delta before after temperature standard concentration positive sha256')
            _check(isinstance(qh['low'], list) and all(_number(v) for v in qh['low']))
            _check(all(_number(v) for k,v in qh.items() if k not in ('low','sha256','standard')))
            _check(qh['standard'] in ('M','atm') and _HEX.fullmatch(qh['sha256']))


def _snapshot(row):
    _keys(row, 'id at label body')
    _check(matrix._KEY.fullmatch(row['id']))
    _timestamp(row['at'])
    _text(row['label'], 80)
    _check(row['label'].strip())
    d = row['body']
    _keys(d, 'version example imported title params levels sources branches', 'zip')
    _check(type(d['version']) is int and d['version'] == 1 and type(d['example']) is type(d['imported']) is bool)
    _text(d['title'], 120)
    size = len(model.encode(d).encode('utf-8'))
    _check(size <= lineage._LIMIT)
    if 'zip' in d:
        z = d['zip']
        _keys(z, 'path sha256 at')
        _timestamp(z['at'])
        _text(z['path'], 32767)
        path = PureWindowsPath(z['path'])
        _check(_HEX.fullmatch(z['sha256']) and path.suffix.lower() == '.zip'
               and (path.is_absolute() or PurePosixPath(z['path']).is_absolute())
               and not z['path'].replace('\\','/').startswith('//')
               and '..' not in path.parts and ':' not in str(path.relative_to(path.anchor)))
    _check(isinstance(d['sources'], dict) and len(d['sources']) <= 256)
    for sid, src in d['sources'].items():
        _check(model.energy._ID.fullmatch(sid))
        _source(src)
    _check(isinstance(d['levels'], list) and 1 <= len(d['levels']) <= 600)
    referenced, keys = set(), set()
    for step in d['levels']:
        _keys(step, 'key channel name kind pos parts values')
        _text(step['channel'], 120)
        _text(step['name'], 120)
        _check(_HEX.fullmatch(step['key']) and step['key'] not in keys and step['kind'] in ('min','ts'))
        keys.add(step['key'])
        _check(isinstance(step['pos'], list) and len(step['pos']) == 2
               and all(type(n) is int and 0 <= n < cap for n,cap in zip(step['pos'], (12,50))))
        _check(isinstance(step['values'], dict) and step['values'].keys() == model.VALUES.keys()
               and all(v is None or _number(v) for v in step['values'].values()))
        _check(isinstance(step['parts'], list) and len(step['parts']) <= 32)
        for part in step['parts']:
            _keys(part, 'count members')
            _check(presets._integer(part['count'], 999) and isinstance(part['members'], list)
                   and len(part['members']) <= 128)
            for m in part['members']:
                _keys(m, 'id deg weight')
                _check(presets._integer(m['deg'], 100000) and (m['weight'] is None or _number(m['weight'])))
                referenced.add(m['id'])
    _check(referenced == d['sources'].keys())
    p = d['params']
    _check(isinstance(p, dict) and p.keys() == model.PARAMS.keys() and p['metric'] in ('E', 'G'))
    _scalars({k:v for k,v in p.items() if k != 'degeneracies'}, model.PARAMS)
    deg = p['degeneracies']
    _check(deg is None or isinstance(deg, list) and len(deg) <= 12
           and all(v is None or _number(v) and 1 <= v <= 100000 for v in deg))
    _check(isinstance(d['branches'], list) and len(d['branches']) <= 12)
    for branch in d['branches']:
        _keys(branch, 'shareAfter shareBefore')
        _check(all(v is None or _number(v) for v in branch.values()))
    return size


def _validate(extra):
    _check(isinstance(extra, dict) and extra.keys() == set(_KINDS))
    _check(all(isinstance(rows, list) for rows in extra.values()))
    edges = _relations(extra['batches'])
    for row in extra['presets']:
        _keys(row, 'name version ts settings')
        _check(presets._name(row['name']) == row['name'] and presets._integer(row['version'], 2**31-1)
               and presets._integer(row['ts'], 2**48))
        presets._parse(model.encode(row['settings']))
    _check(sum(_snapshot(row) for row in extra['lineage']) <= _LIMIT)
    for row in extra['matrix']:
        _keys(row, 'project plan revision at labels')
        _text(row['project'], 80)
        _check(row['project'].strip() and re.fullmatch('[0-9a-f]{24}', row['revision'])
               and presets._integer(row['at'], 2**48))
        # _validate trims labels in place, so validate a separate copy.
        _check(matrix._validate(_loads(model.encode(row['plan']))) == row['plan'])
        _check(isinstance(row['labels'], dict) and row['labels'].keys() <= matrix._keys(row['plan']))
        for label in row['labels'].values():
            _text(label, 600)
    for kind, fields in [('presets', ('name','version')), ('lineage', ('id',)), ('matrix', ('project',))]:
        _check(len({tuple(row[f] for f in fields) for row in extra[kind]}) == len(extra[kind]))
    return edges


def _checked(extra):
    try:
        return _validate(extra)
    except (TypeError, KeyError, IndexError, ValueError, RecursionError, OverflowError, AttributeError):
        raise ValueError('批次、模板、追溯或项目矩阵的格式或关联无效，无法使用该备份。') from None


def validate(extra):
    _checked(extra)


def attachments(extra):
    """Paths for information only. Do not probe local or network files."""
    return list(dict.fromkeys(r['body']['zip']['path'] for r in extra['lineage'] if 'zip' in r['body']))


def _new_batches(con, rows, tables, edges):
    if not rows:
        return []
    # Restoring a partial chain would break both the recovery guard and
    # the shared concurrency limit. Never renumber a batch to force it in.
    blocked, folders, receipts = set(), set(), set()
    if 'batches' in tables:
        blocked.update(r[0] for r in con.execute('SELECT id FROM batches'))
    if 'batch_items' in tables:
        for bid, folder, moved in con.execute('SELECT batch,folder,moved FROM batch_items'):
            blocked.update((bid, moved))
            folders.add(folder)
        if 'batches' in tables:
            for user, job in con.execute('''SELECT b.u,i.job_id FROM batches b JOIN batch_items i
                                           ON b.id=i.batch WHERE i.state='accepted' '''):
                receipts.add((user, profiles.job_key(user,job,backup=True)))
    if 'flow_receipts' in tables:
        for folder, origin in con.execute('SELECT folder,origin FROM flow_receipts'):
            folders.update((folder, origin))
    known, locations = defaultdict(list), set()
    if 'tasks' in tables:
        for user, job, raw in con.execute('SELECT u,id,job FROM tasks'):
            current = _loads(raw)
            path = posixpath.basename((current.get('workdir') or '').rstrip('/'))
            locations.add((user, path))
            known[user, profiles.job_key(user,job,backup=True)].append((job, current.get('runKey'), path))
    for row in rows:
        user, bid, s = row['u'], row['id'], row['settings']
        refs = [s['retryOf']] if s['retryOf'] else []
        if s.get('schedule'):
            refs.extend(dispatch.config(s)['predecessors'])
        for ref in refs:
            for job, run, _ in known[ref['user'], profiles.job_key(ref['user'],ref['id'],backup=True)]:
                if not run or job != ref['id'] or run != ref['runKey']:
                    blocked.add(bid)
        for item in row['items']:
            folder = item['folder']
            if folder in folders:
                blocked.add(bid)
            if item['state'] == 'accepted':
                key = user, profiles.job_key(user,item['job_id'],backup=True)
                match = (item['job_id'], item['run'], folder)
                if (key in receipts or known[key] and (not item['run'] or known[key] != [match])
                        or not known[key] and (user,folder) in locations):
                    blocked.add(bid)
            elif (user,folder) in locations:
                blocked.add(bid)
    pending = list(blocked.intersection(edges))
    while pending:
        linked = edges[pending.pop()] - blocked
        blocked.update(linked)
        pending.extend(linked)
    return [r for r in rows if r['id'] not in blocked]


def _new_presets(con, rows, tables):
    if not rows or 'batch_presets' not in tables:
        return rows
    # A common version number with different content identifies divergent
    # histories. Do not append a newer version onto a different template.
    offered = {(r['name'], r['version']):r for r in rows}
    conflicts, existing = set(), set()
    for name, version, ts, data in con.execute('SELECT name,version,ts,data FROM batch_presets'):
        key = name, version
        existing.add(key)
        if key in offered and (offered[key]['ts'] != ts or
                               model.encode(offered[key]['settings']) != model.encode(_loads(data))):
            conflicts.add(name)
    return [r for key,r in offered.items() if key not in existing and r['name'] not in conflicts]


def _new_snapshots(con, rows, tables):
    if not rows:
        return []
    blocked, used = set(), 0
    if 'lineage_snapshots' in tables:
        for key, size in con.execute('SELECT id,length(body) FROM lineage_snapshots'):
            blocked.add(key)
            used += size
    if 'lineage_runs' in tables:
        blocked.update(r[0] for r in con.execute('SELECT DISTINCT snapshot FROM lineage_runs'))
    new = [r for r in rows if r['id'] not in blocked]
    if new and used + sum(len(model.encode(r['body']).encode('utf-8')) for r in new) > _LIMIT:
        raise ValueError('合并后追溯库会超过 128 MiB，已停止恢复。')
    return new


def _new_matrix(con, rows, tables):
    if not rows or 'saves' not in tables:
        return rows
    keys, projects = set(), set()
    for key, raw in con.execute('SELECT k,v FROM saves WHERE k GLOB ?', (matrix._PREFIX+'*',)):
        keys.add(key)
        projects.add(_loads(raw)['project'])
    return [r for r in rows if r['project'] not in projects and matrix._PREFIX+matrix._digest(r['project']) not in keys]


def _insert(con, new):
    # Keep DDL transactional, including on an empty ledger. The regular app
    # schema helpers enter their own connection context and would commit here.
    if new['batches']:
        con.execute('''CREATE TABLE IF NOT EXISTS batches(
            id INTEGER PRIMARY KEY, ts INTEGER, u TEXT, settings TEXT)''')
        con.execute("""CREATE TABLE IF NOT EXISTS batch_items(
            batch INTEGER, slot INTEGER, folder TEXT PRIMARY KEY, file TEXT, source TEXT,
            digest TEXT, state TEXT DEFAULT 'waiting', job_id TEXT DEFAULT '',
            run TEXT DEFAULT '', moved INTEGER, UNIQUE(batch,slot))""")
        con.execute('CREATE INDEX IF NOT EXISTS batch_digest ON batch_items(digest,state)')
        con.execute('CREATE INDEX IF NOT EXISTS batch_moved ON batch_items(moved) WHERE moved IS NOT NULL')
        con.execute('''CREATE TABLE IF NOT EXISTS flow_receipts(
            folder TEXT PRIMARY KEY, origin TEXT, pins TEXT NOT NULL)''')
        con.execute('CREATE INDEX IF NOT EXISTS flow_origin ON flow_receipts(origin) WHERE origin IS NOT NULL')
        for r in sorted(new['batches'], key=lambda r:r['id']):
            con.execute('INSERT INTO batches(id,ts,u,settings) VALUES(?,?,?,?)',
                        (r['id'], r['ts'], r['u'], model.encode(r['settings'])))
            for i in r['items']:
                con.execute('''INSERT INTO batch_items(batch,slot,folder,file,source,digest,state,job_id,run,moved)
                               VALUES(?,?,?,?,?,?,?,?,?,?)''',
                            (r['id'],i['slot'],i['folder'],i['file'],i['source'],i['digest'],
                             i['state'],i['job_id'],i['run'],i['moved']))
                if 'pins' in i:
                    con.execute('INSERT INTO flow_receipts(folder,origin,pins) VALUES(?,?,?)',
                                (i['folder'], i['origin'], model.encode(i['pins'])))
    if new['presets']:
        con.execute('''CREATE TABLE IF NOT EXISTS batch_presets(
            name TEXT NOT NULL, version INTEGER NOT NULL, ts INTEGER NOT NULL,
            data TEXT NOT NULL, PRIMARY KEY(name,version))''')
        con.executemany('INSERT INTO batch_presets(name,version,ts,data) VALUES(?,?,?,?)',
                        [(r['name'],r['version'],r['ts'],model.encode(r['settings'])) for r in new['presets']])
    if new['lineage']:
        con.execute('''CREATE TABLE IF NOT EXISTS lineage_snapshots (
            id TEXT PRIMARY KEY, at REAL NOT NULL, label TEXT NOT NULL, title TEXT NOT NULL,
            has_zip INTEGER NOT NULL, demo INTEGER NOT NULL, body BLOB NOT NULL)''')
        con.execute('''CREATE TABLE IF NOT EXISTS lineage_runs (
            user TEXT, pbs TEXT, run TEXT, stage TEXT, snapshot TEXT,
            PRIMARY KEY(user, pbs, run, stage, snapshot))''')
        for r in new['lineage']:
            doc, key = r['body'], r['id']
            con.execute('INSERT INTO lineage_snapshots(id,at,label,title,has_zip,demo,body) VALUES(?,?,?,?,?,?,?)',
                        (key,r['at'],r['label'],doc['title'],bool(doc.get('zip')),doc['example'],
                         model.encode(doc).encode('utf-8')))
            if not doc['example']:
                links = {(*link,key) for src in doc['sources'].values() for link in lineage._linked(src)}
                con.executemany('INSERT INTO lineage_runs(user,pbs,run,stage,snapshot) VALUES(?,?,?,?,?)', links)
    if new['matrix']:
        con.execute('CREATE TABLE IF NOT EXISTS saves(k TEXT PRIMARY KEY,v TEXT)')
        con.executemany('INSERT INTO saves(k,v) VALUES(?,?)',
                        [(matrix._PREFIX+matrix._digest(r['project']), model.encode(r)) for r in new['matrix']])


def merge(con, extra, apply=False):
    edges = _checked(extra)
    tables = _tables(con)
    new = dict(batches=_new_batches(con, extra['batches'], tables, edges),
               presets=_new_presets(con, extra['presets'], tables),
               lineage=_new_snapshots(con, extra['lineage'], tables),
               matrix=_new_matrix(con, extra['matrix'], tables))
    if apply is True:
        _insert(con, new)
    return {k: dict(total=len(extra[k]), add=len(new[k]), skip=len(extra[k])-len(new[k])) for k in _KINDS}
