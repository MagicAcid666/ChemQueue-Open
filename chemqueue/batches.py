"""Local batch journal. Keep filenames and digests, never Gaussian input or approval tokens."""
import hashlib
import hmac
import json
import os
import posixpath
import re
import time

import batch
from connection import AccessError
import profiles


def _init(db):
    with db.lock, db.db:
        if getattr(db, '_batch_schema', False):
            return
        db.db.execute("""CREATE TABLE IF NOT EXISTS batches(
            id INTEGER PRIMARY KEY, ts INTEGER, u TEXT, settings TEXT)""")
        db.db.execute("""CREATE TABLE IF NOT EXISTS batch_items(
            batch INTEGER, slot INTEGER, folder TEXT PRIMARY KEY, file TEXT, source TEXT,
            digest TEXT, state TEXT DEFAULT 'waiting', job_id TEXT DEFAULT '',
            run TEXT DEFAULT '', moved INTEGER, UNIQUE(batch,slot))""")
        db.db.execute('CREATE INDEX IF NOT EXISTS batch_digest ON batch_items(digest,state)')
        db.db.execute('CREATE INDEX IF NOT EXISTS batch_moved ON batch_items(moved) WHERE moved IS NOT NULL')
        db.db.execute("""CREATE TABLE IF NOT EXISTS flow_receipts(
            folder TEXT PRIMARY KEY, origin TEXT, pins TEXT NOT NULL)""")
        db.db.execute('CREATE INDEX IF NOT EXISTS flow_origin ON flow_receipts(origin) WHERE origin IS NOT NULL')
        db._batch_schema = True


def _table(db,name):
    return db.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone()


def _guarded(db,key):
    # Legacy and restored journals have no transient guards. Reading a
    # history entry must not bootstrap new tables in either database.
    if not _table(db,'batch_guards'):
        return False
    import psutil
    owner=db.db.execute('SELECT pid,born FROM batch_guards WHERE key=?',(key,)).fetchone()
    if not owner:
        return False
    try:
        return psutil.Process(owner['pid']).create_time()==owner['born']
    except psutil.NoSuchProcess:
        return False
    except (psutil.Error,OSError):
        return True


def _reserve(db,key):
    # Called in the same SQLite writer transaction that reserves the input.
    # A suspended process may resume later. Never infer process death from a
    # missed heartbeat, and never restore a guard from backup.
    import psutil
    db.db.execute("""CREATE TABLE IF NOT EXISTS batch_guards(
        key TEXT PRIMARY KEY, pid INTEGER NOT NULL, born REAL NOT NULL)""")
    if _guarded(db,key):
        raise ValueError('有其他实例正在处理这项提交，请稍后重新核对。')
    db.db.execute('INSERT OR REPLACE INTO batch_guards VALUES(?,?,?)',
                  (key,os.getpid(),psutil.Process().create_time()))


def _release(db,key):
    with db.lock,db.db:
        db.db.execute('DELETE FROM batch_guards WHERE key=? AND pid=?',(key,os.getpid()))
        if key.startswith('send:') and _table(db,'batch_profiles'):
            db.db.execute("""DELETE FROM batch_profiles WHERE folder=? AND EXISTS (
                SELECT 1 FROM batch_items WHERE folder=? AND state='unsent')""",(key[5:],key[5:]))


def _sending(db,item,plan):
    import timing
    _reserve(db,'send:'+item['folder'])
    # A poll can beat the qsub reply, or the app can exit before _link.
    # Save only classification, not coordinates, title, or approval.
    profile=timing.input_profile(plan['content'],exact=True)
    if plan.get('pipeline'):
        profile=dict(profile or {},pipeline=True)
    if profile:
        db.db.execute("""CREATE TABLE IF NOT EXISTS batch_profiles(
            folder TEXT PRIMARY KEY, profile TEXT NOT NULL)""")
        db.db.execute('INSERT INTO batch_profiles VALUES(?,?)',(item['folder'],json.dumps(profile)))


def _sha(text):
    return hashlib.sha256(text.encode('utf8')).hexdigest()


def _pins(plan):
    pins={stage['input']:_sha(stage['content']) for stage in plan['stages']}
    pins.update({profiles.script_name(plan['user']):_sha(plan['script']),'pipeline-run.sh':_sha(plan['runner'])})
    return pins


def _source(services, raw):
    if not raw:
        return None
    origin = json.loads(raw)
    if not isinstance(origin, dict) or not all(isinstance(origin.get(k), str) for k in ('user','id','runKey')):
        raise ValueError('请重新核对原任务。')
    job = services.job_record(origin)
    if job['active'] or job['flag'] == 'normal':
        raise ValueError('原任务仍在队列中或已正常结束，请刷新后核对。')
    return {k: origin[k] for k in ('user','id','runKey')}


def _digest(content, pipeline, auto_chk):
    """Ignore resources and only those checkpoint names assigned by the template."""
    scientific = re.sub(r'(?im)^[ \t]*%(?:mem|nproc(?:shared)?)[ \t]*=.*\n', '', content)
    if pipeline:
        if auto_chk:
            scientific = re.sub(r'(?i)\A%chk=[^\n]+\n','',scientific,count=1)
        scientific += '\n'+json.dumps(json.loads(pipeline),sort_keys=True)
    return _sha(scientific)


def _metadata(services, data, plan):
    settings = {k: plan[k] for k in batch._FIELDS if k not in ('file','content')}
    for optional in ('pipeline','schedule'):
        if plan.get(optional):
            settings[optional]=plan[optional]
    settings['retryOf'] = _source(services, data.get('retryOf'))
    # Resume requires the original text. For duplicate warnings only, ignore
    # Link 0 CPU/memory directives that change when switching accounts.
    original = data['content'].lstrip('\ufeff').replace('\r\n','\n').replace('\r','\n')
    auto_chk = not re.search(r'(?im)^[ \t]*%chk[ \t]*=', original)
    digest = _digest(plan['content'], plan.get('pipeline'), auto_chk)
    item=dict(settings=settings, file=plan['file'], folder=plan['folder'], source=_sha(original),
              digest=digest, resume=plan.get('resume',''))
    if plan.get('pipeline'):
        item['pins']=_pins(plan)
    return item


def _previous(db, digest):
    # SQLite chooses the row with max(rowid) in each group. Include unknowns
    # even when a newer successful job exists on the same account.
    owned = tuple(getattr(db, 'dispatch_owned', ()))
    queued = (" OR (i.state='waiting' AND i.moved IS NULL AND i.batch IN (" +
              ','.join('?' for _ in owned) + "))") if owned else ''
    return [dict(r) for r in db.db.execute("""
        SELECT b.u AS user, i.state, i.job_id AS id, i.batch, i.file, b.ts, max(i.rowid) AS latest
        FROM batch_items AS i JOIN batches AS b ON b.id=i.batch
        WHERE i.digest=? AND (i.state IN ('accepted','unknown')"""+queued+""")
        GROUP BY b.u,i.state ORDER BY latest DESC""", (digest,*owned))]


def _version(db, digest):
    return db.db.execute('SELECT max(batch) FROM batch_items WHERE digest=?', (digest,)).fetchone()[0]


def _check_resume(db, item):
    if not item['resume']:
        return
    old = db.db.execute("""SELECT i.*, b.settings FROM batch_items i JOIN batches b ON i.batch=b.id
                           WHERE folder=?""", (item['resume'],)).fetchone()
    if not old or old['state'] not in ('waiting','unsent') or old['moved']:
        raise ValueError('此项已处理或结果待核对，无法恢复。请重新打开批次记录。')
    settings = json.loads(old['settings'])
    if settings.get('continuation'):
        raise ValueError('单点续算需从原作业的阶段进度重新核对，不可恢复为完整多步任务。')
    if settings.get('schedule'):
        import dispatch
        dispatch.check_recovery(db,old['batch'],settings,item['settings'])
    if settings.get('pipeline') and settings['pipeline']!=item['settings'].get('pipeline'):
        raise ValueError('恢复时须保留原多步计算路线。要改用其他方案，请重新选择输入。')
    if any(settings[k] != item['settings'][k] for k in ('user','retryOf')):
        raise ValueError('请使用原批次的账号和重算来源。')
    if old['file'] != item['file'] or old['source'] != item['source']:
        raise ValueError('与原批次的文件名或内容不符，请选择原输入。')


def _prepare(services, data):
    db = services.ledger
    plan = batch.prepare(data)
    item = _metadata(services, data, plan)
    with db.lock:
        _check_resume(db, item)
        item['matches'] = _previous(db, item['digest'])
        item['version'] = _version(db, item['digest'])
    # A 50-file batch may be much larger than a single local API request.
    # Sign only a small manifest, and verify each full plan again before SSH.
    issued = plan['confirm'].split('.')[0]
    plan['receipt'] = dict(item=item, issued=issued, signature=batch._tag(['manifest',item], issued))
    return plan


def _insert(db, items):
    settings = items[0]['settings']
    if len(items) > 1 and settings['retryOf']:
        raise ValueError('重算只能关联一份输入。')
    if len({i['file'].lower() for i in items}) != len(items):
        raise ValueError('同一批次不能有重名文件。')
    bid = db.db.execute('INSERT INTO batches(ts,u,settings) VALUES(?,?,?)',
                        (int(time.time()), settings['user'], json.dumps(settings))).lastrowid
    # Recheck while holding the SQLite write transaction, before inserting any
    # of this batch's own files. A second tab may have just confirmed a batch.
    for item in items:
        if 'matches' in item and (item['version'] != _version(db, item['digest'])
                                  or item['matches'] != _previous(db, item['digest'])):
            raise ValueError('预览后有相同输入的提交记录发生变化，请重新预览。')
    for slot, item in enumerate(items):
        if item['settings'] != settings or bool(item['resume']) != bool(items[0]['resume']):
            raise ValueError('请使用相同的批次设置。')
        if db.db.execute('SELECT 1 FROM batch_items WHERE folder=?', (item['folder'],)).fetchone():
            raise ValueError('此预览已建立批次，请查看批次记录。')
        _check_resume(db, item)
        if item['resume']:
            db.db.execute('UPDATE batch_items SET moved=? WHERE folder=?', (bid, item['resume']))
        db.db.execute("""INSERT INTO batch_items(batch,slot,folder,file,source,digest) VALUES(?,?,?,?,?,?)""",
                      (bid, slot, item['folder'], item['file'], item['source'], item['digest']))
        if 'pins' in item:
            db.db.execute('INSERT INTO flow_receipts(folder,origin,pins) VALUES(?,?,?)',
                          (item['folder'],item.get('origin'),json.dumps(item['pins'],sort_keys=True)))
    return bid


def _begin(db, data, staged=None):
    receipts = json.loads(data.get('receipts','[]'))
    if not isinstance(receipts, list) or not 1 <= len(receipts) <= 50:
        raise ValueError('请重新选择 1–50 份文件。')
    items = []
    for r in receipts:
        if (not isinstance(r, dict) or not isinstance(r.get('issued'), str)
                or not re.fullmatch('[0-9]{10}', r['issued'])
                or not 0 <= time.time() - int(r['issued']) <= batch._EXPIRES
                or not isinstance(r.get('signature'), str)
                or not hmac.compare_digest(batch._tag(['manifest',r.get('item')], r['issued']).encode(),
                                           r['signature'].encode())):
            raise ValueError('批次预览无效或已过期，请重新预览。')
        items.append(r['item'])
    if staged is not None:
        if [i['folder'] for i in items]!=staged or not all(i['settings'].get('schedule') for i in items):
            raise ValueError('确认清单与待调度输入不符。')
    elif any(i['settings'].get('schedule') for i in items):
        raise ValueError('请选择并发调度提交。')
    with db.lock, db.db:
        bid=str(_insert(db, items))
        if staged is not None:
            _reserve(db,'run:'+bid)
        return dict(batch=bid)


def _claim(services, data, plan):
    db = services.ledger
    item = _metadata(services, data, plan)
    with db.lock, db.db:
        # Allow older single-request clients, still journaled and single-use.
        bid = data.get('batch') or _insert(db, [item])
        row = db.db.execute("""SELECT i.*,b.settings FROM batch_items i JOIN batches b ON i.batch=b.id
                               WHERE batch=? AND folder=?""", (bid, item['folder'])).fetchone()
        if (not row or row['state'] != 'waiting' or row['moved']
                or any(row[k] != item[k] for k in ('file','source','digest'))
                or json.loads(row['settings']) != item['settings']):
            raise ValueError('本项与批次不符或已处理，请核对批次记录。')
        if db.db.execute("""SELECT 1 FROM batch_items WHERE batch=? AND slot<? AND state<>'accepted'""",
                         (bid, row['slot'])).fetchone():
            raise ValueError('前序任务尚未确认，已停止此批次。')
        # Commit before any network I/O. An unknown is never retried automatically.
        updated = db.db.execute("""UPDATE batch_items SET state='unknown'
                                   WHERE folder=? AND state='waiting' AND moved IS NULL""", (item['folder'],))
        if not updated.rowcount:
            raise ValueError('本项已处理，请核对批次记录。')
        _sending(db,item,plan)
    return item


def _matches(job, folder):
    path = job.get('workdir') or posixpath.dirname(job.get('stdout') or '')
    return posixpath.basename(path.rstrip('/')) == folder


def _link(db, item, job):
    folder = item['folder']
    user = item['settings']['user']
    if job['user'] != user or not _matches(job, folder):
        return
    db.db.execute("UPDATE batch_items SET state='accepted',job_id=?,run=? WHERE folder=?",
                  (job['id'], job.get('runKey',''), folder))
    if item['settings']['retryOf']:
        job['retryOf'] = item['settings']['retryOf']
    saved=_table(db,'batch_profiles') and db.db.execute(
        'SELECT profile FROM batch_profiles WHERE folder=?',(folder,)).fetchone()
    if saved:
        job['timingProfile']=json.loads(saved[0])
        db.db.execute('DELETE FROM batch_profiles WHERE folder=?',(folder,))
    elif item['settings'].get('pipeline'):
        job['timingProfile']=dict(job.get('timingProfile') or {},pipeline=True)
    if item['settings']['retryOf'] or job.get('timingProfile'):
        db.db.execute('UPDATE tasks SET job=? WHERE u=? AND id=?', (json.dumps(job), user, job['id']))


def _submit(services, data, *, managed=False):
    app, db = services.app, services.ledger
    user = data['user']
    claimed = None
    def before_send(plan):
        nonlocal claimed
        claimed = _claim(services, data, plan)
    try:
        options = {'managed':True} if managed else {}
        result = batch.submit(app.accounts[user], data, app.demo, before_send, **options)
        profiles.job_key(user,result.get('id'))
        if result['user'] != user or not _matches(result, claimed['folder']):
            raise ValueError('服务器返回的账号或目录不匹配，请核对队列。')
    except Exception as exc:
        # Unreachable is a subclass of AccessError, and may mean that the
        # connection was lost *after* qsub. Only explicit pre-send failures
        # from the worker and definite authentication failures are retryable.
        if claimed and (type(exc) is AccessError or getattr(exc,'not_sent',False) is True):
            with db.lock, db.db:
                db.db.execute("UPDATE batch_items SET state='unsent' WHERE folder=? AND state='unknown'",
                              (claimed['folder'],))
        app.entry(user, 'submitBatch', data.get('file','')[:224], str(exc)[:280], False)
        raise
    else:
        return _accepted(services,claimed,result)
    finally:
        if claimed:
            _release(db,'send:'+claimed['folder'])


def _accepted(services,claimed,result):
    app,db,user=services.app,services.ledger,result['user']
    # Preserve the PBS receipt independently of subsequent task/audit writes.
    with db.lock, db.db:
        db.db.execute("UPDATE batch_items SET state='accepted',job_id=? WHERE folder=?",
                      (result['id'], claimed['folder']))
    with db.lock:
        db.register(result, claimed['settings']['project'].strip())
        row = db.db.execute('SELECT job FROM tasks WHERE u=? AND id=?',(user, result['id'])).fetchone()
        with db.db:
            _link(db, claimed, json.loads(row['job']))
    op='continueSubmit' if claimed['settings'].get('continuation') else 'submitBatch'
    app.entry(user,op,result['path'],result['id'],True)
    return result


def _history(db, data):
    offset = max(0, min(int(data.get('offset','0')), 2**31))
    rows = db.db.execute("""
        SELECT b.*, count(*) AS total, sum(i.state='accepted') AS accepted,
               sum(i.state='unknown') AS uncertain, sum(i.moved IS NOT NULL) AS moved,
               min(CASE WHEN slot=0 THEN file END) AS file
        FROM batches b JOIN batch_items i ON b.id=i.batch GROUP BY b.id
        ORDER BY b.id DESC LIMIT 21 OFFSET ?""", (offset,)).fetchall()
    return dict(more=len(rows)>20, rows=[dict(id=str(r['id']), ts=r['ts'], user=r['u'], file=r['file'],
        project=json.loads(r['settings'])['project'], total=r['total'], accepted=r['accepted'],
        scheduled=bool(json.loads(r['settings']).get('schedule')), pipeline=bool(json.loads(r['settings']).get('pipeline')),
        continuation=bool(json.loads(r['settings']).get('continuation')),
        unknown=r['uncertain'], available=r['total']-r['accepted']-r['uncertain']-r['moved']) for r in rows[:20]])


def _candidates(db,user,folder):
    rows=db.db.execute('SELECT job FROM tasks WHERE u=? AND instr(job,?)>0',(user,folder))
    return [j for j in (json.loads(r['job']) for r in rows) if j['user']==user and _matches(j,folder)]


def _resolve(s,data):
    """Only deliberate local attestation can release an unmatched unknown."""
    db=s.ledger
    folder=data.get('folder','')
    bid=data.get('batch','')
    user=data.get('user','')
    def eligible():
        row=db.db.execute("""SELECT i.state,i.moved,i.job_id,i.run FROM batch_items i
            JOIN batches b ON b.id=i.batch WHERE i.batch=? AND b.u=? AND i.folder=?""",
                          (bid,user,folder)).fetchone()
        if (not row or tuple(row)!=('unknown',None,'','') or _guarded(db,'send:'+folder)
                or _guarded(db,'run:'+bid) or _candidates(db,user,folder)):
            raise ValueError('已发现本机作业、提交尚未结束或回执状态已变，请重新核对。')
    issued,_,proof=data.get('proof','').partition('.')
    if (user not in s.app.accounts or not re.fullmatch('[1-9][0-9]{0,17}',bid)
            or not re.fullmatch('LQ_[0-9a-f]{16}_[A-Za-z][A-Za-z_0-9]{0,14}',folder)
            or data.get('confirm')!=folder or data.get('reviewed')!='unsent'
            or not re.fullmatch('[0-9]{10}',issued) or not 0<=time.time()-int(issued)<=300
            or not hmac.compare_digest(proof.encode(),batch._tag(['unsent',user,bid,folder],issued).encode())):
        raise ValueError('请先核对未知项，在五分钟内确认远程目录和未发出状态。')
    with db.lock:
        eligible()
    # An empty queue alone is not enough. This read vetoes a user's
    # confirmation when the matching job is still visible, even if filtered.
    jobs=s.app.demo.call(user,'jobs',{}) if s.app.demo else s.app.accounts[user].call('jobs',{})
    if not isinstance(jobs,list) or any(j.get('user')!=user or _matches(j,folder) for j in jobs):
        raise ValueError('队列中发现匹配作业或返回结果异常，不能标记为未发出。请刷新并核对回执。')
    with db.lock,db.db:
        db.db.execute('BEGIN IMMEDIATE')
        eligible()
        db.db.execute("UPDATE batch_items SET state='unsent' WHERE folder=? AND state='unknown'",(folder,))
        if _table(db,'batch_profiles'):
            db.db.execute('DELETE FROM batch_profiles WHERE folder=?',(folder,))
        if _table(db,'batch_guards'):
            db.db.execute('DELETE FROM batch_guards WHERE key=?',('send:'+folder,))
        # Ledger.record commits the journal change and its audit together.
        db.record(dict(user=user,op='batchResolve',target=folder,
                       result='批次 #'+bid+' · 人工确认未发出，未重新提交',time=time.time(),ok=True))
    return True


def _detail(db, data):
    row = db.db.execute('SELECT * FROM batches WHERE id=?', (data.get('batch',''),)).fetchone()
    if not row:
        raise ValueError('未找到批次。')
    settings = json.loads(row['settings'])
    items = [dict(r) for r in db.db.execute("""SELECT folder,file,state,job_id AS id,moved,run
        FROM batch_items WHERE batch=? ORDER BY slot""", (row['id'],))]
    if data.get('check') == '1':
        for item in items:
            if item['state']=='accepted' and not item['run']:
                # A crash after saving the PBS receipt may leave it without
                # a local run key. Reconcile the exact ID and directory only.
                task=db.db.execute('SELECT job FROM tasks WHERE u=? AND id=?',(row['u'],item['id'])).fetchone()
                job=json.loads(task['job']) if task else {}
                if (job.get('runKey') and job.get('id')==item['id'] and job.get('user')==row['u']
                        and _matches(job,item['folder'])):
                    _link(db,dict(item,settings=settings),job)
                    item['run']=job['runKey']
                continue
            if item['state'] != 'unknown':
                continue
            # Neither a similar name nor an empty queue proves the outcome.
            jobs = _candidates(db,row['u'],item['folder'])
            if len(jobs) == 1:
                _link(db, dict(item,settings=settings), jobs[0])
                item.update(state='accepted', id=jobs[0]['id'],run=jobs[0].get('runKey',''))
            elif (not jobs and not _guarded(db,'send:'+item['folder'])
                    and not _guarded(db,'run:'+str(row['id']))):
                issued=str(int(time.time()))
                item['proof']=issued+'.'+batch._tag(['unsent',row['u'],str(row['id']),item['folder']],issued)
    for item in items:
        if not item.pop('run') and item['state']=='accepted':
            item['unlinked']=True
    return dict(id=str(row['id']), ts=row['ts'], settings=settings, items=items,
                managed=_guarded(db,'run:'+str(row['id'])))


def _job(services, data):
    db = services.ledger
    row = db.db.execute("""SELECT i.*, b.u, b.settings FROM batch_items i JOIN batches b ON b.id=i.batch
        WHERE i.batch=? AND i.folder=? AND i.state='accepted'""",
        (data.get('batch',''),data.get('folder',''))).fetchone()
    if row:
        run = row['run']
        if not run:
            # The process may have stopped between saving the PBS receipt and
            # registering the job. A later snapshot can supply the missing key.
            task = db.db.execute('SELECT job FROM tasks WHERE u=? AND id=?',(row['u'],row['job_id'])).fetchone()
            if task:
                found = json.loads(task['job'])
                if _matches(found, row['folder']):
                    _link(db, dict(folder=row['folder'],settings=json.loads(row['settings'])), found)
                    run = found.get('runKey','')
        job = services.job_record(dict(user=row['u'],id=row['job_id'],runKey=run))
        if _matches(job, row['folder']):
            return job
    raise ValueError('暂未找到匹配原目录的作业记录，请刷新后核对。')


def handle(services, op, data):
    db = services.ledger
    if op in ('batchHistory','batchDetail','batchJob'):
        with db.lock,db.db:
            if not _table(db,'batches') or not _table(db,'batch_items'):
                if op=='batchHistory':
                    return dict(more=False,rows=[])
                raise ValueError('未找到批次。')
            if op=='batchHistory':
                return _history(db,data)
            if op=='batchJob':
                return _job(services,data)
            if data.get('check')=='1' and not db.db.in_transaction:
                db.db.execute('BEGIN IMMEDIATE')
            return _detail(db,data)
    _init(db)
    if op in ('prepareBatch','submitBatch') and data.get('user') not in services.app.accounts:
        raise ValueError('请选择服务器。')
    if op == 'prepareBatch':
        return _prepare(services, data)
    if op == 'beginBatch':
        return _begin(db, data)
    if op == 'submitBatch':
        return _submit(services, data)
    if op == 'batchResolve':
        return _resolve(services,data)
    raise ValueError('请选择批次操作。')
