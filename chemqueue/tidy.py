"""Preview-bound removal of local history. Never call PBS or operate on files."""
import hashlib
import json
import secrets
import sqlite3
import time

import batch
import dispatch
import matrix


_CHANGED='记录或筛选范围已变化，请刷新后重新选择。'
_IN_QUEUE='仍有在队作业，请只勾选已离队的记录。'
_MANAGED='并发调度仍在使用这个项目或作业，待投递结束后再试。'
_PENDING='有关联批次正在投递或回执待核对，请先检查批次记录。'
_HIDDEN='项目中还有未显示的作业。请只删除勾选项，或先核对文件夹监控设置。'
_KEY='notice/highwater/v1'
_LOW='notice/lowwater/v1'


def _require(ok,msg=_CHANGED):
    if not ok:
        raise ValueError(msg)


def _sig(values):
    return hashlib.sha256(json.dumps(values,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def _notice(row):
    return [row[k] for k in ('id','ts','title','detail')]


def _identity(j):
    legacy=[] if j.get('runKey') else [j.get(k) or '' for k in ('name','submitted','workdir','stdout')]
    return [j['user'],j['id'],j.get('runKey') or '',j['project'],j['seen'],legacy]


def _request(b):
    mode=b.get('mode')
    if mode=='notices':
        _require(set(b)=={'op','mode','rows'})
        rows=json.loads(b['rows'])
        _require(isinstance(rows,list) and 1<=len(rows)<=300)
        _require(all(isinstance(r,list) and len(r)==4 and type(r[0]) is int and type(r[1]) is int
                     and isinstance(r[2],str) and isinstance(r[3],str) for r in rows))
        _require(len({row[0] for row in rows})==len(rows))
        return mode,'',rows
    _require(mode in ('selected','project') and set(b)=={'op','mode','project','jobs'})
    project=b['project']
    _require(bool(project.strip()) if mode=='project' else project=='')
    jobs=json.loads(b['jobs'])
    _require(isinstance(jobs,list) and (jobs or project))
    _require(all(isinstance(j,list) and len(j)==6 and all(isinstance(v,str) for v in j[:4])
                 and type(j[4]) is int and isinstance(j[5],list) for j in jobs))
    _require(len({(j[0],j[1]) for j in jobs})==len(jobs))
    return mode,project,jobs


def _protect(s,ids,project):
    """Follow Dispatcher.start's lock order, including cross-account dependencies."""
    for u,snapshot in s.cache.items():
        _require(not any((u,j['id']) in ids for j in snapshot.get('jobs',[])),_IN_QUEUE)
    for r in s.dispatcher.runs.values():
        if r['state'] not in ('active','paused','handoff') and not (r.get('busy') or r.get('inflight')):
            continue
        _require(not project or r['project']!=project,_MANAGED)
        for refs in (r['policy']['predecessors'],r['submitted'],r['inherited']):
            _require(not any((j['user'],j['id']) in ids for j in refs),_MANAGED)
        # Recovered batches and SP continuations share slots with earlier receipts.
        if any(u==r['user'] for u,i in ids):
            for item in dispatch._linked(s.ledger,r['id']):
                _require((r['user'],item['job_id']) not in ids,_MANAGED)
    # Direct submission and SP continuation reserve a receipt before contacting
    # PBS. A short interval between acceptance and job registration counts too.
    con=s.ledger.db
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='batch_items'").fetchone():
        return
    for settings,u,job_id in con.execute("""
        SELECT b.settings,b.u,i.job_id FROM batch_items i JOIN batches b ON b.id=i.batch
        WHERE i.state='unknown' OR (i.state='accepted' AND coalesce(i.run,'')='')
           OR (i.state='waiting' AND i.moved IS NULL AND b.ts>=?)
        """,(int(time.time())-batch._EXPIRES,)):
        details=json.loads(settings)
        _require(not project or details['project'].strip()!=project,_PENDING)
        source=details.get('retryOf') or {}
        _require((source.get('user'),source.get('id')) not in ids and (u,job_id) not in ids,_PENDING)


def _matrices(db,project,keys):
    """Drop only the deleted project's plan. Keep other stages, unlink removed jobs."""
    changed=[]
    for k,v in db.db.execute('SELECT k,v FROM saves WHERE k GLOB ? ORDER BY k',(matrix._PREFIX+'*',)):
        plan=json.loads(v)
        if project and plan['project']==project:
            changed.append((k,v,None))
            continue
        if not matrix._keys(plan['plan']).intersection(keys):
            continue
        for r in plan['plan']['rows']:
            for step,links in list(r['links'].items()):
                remaining=[link for link in links if link not in keys]
                if remaining:
                    r['links'][step]=remaining
                else:
                    del r['links'][step]
                if r['picks'].get(step) in keys:
                    del r['picks'][step]
        plan['labels']={k:v for k,v in plan['labels'].items() if k not in keys}
        matrix._validate(plan['plan'])
        changed.append((k,v,plan))
    return changed


def _plan(s,req,visible):
    db=s.ledger
    mode,project,wanted=req
    if mode=='notices':
        # Also verify inside the transaction, in case a second instance wrote
        # between the visible-list read and our write lock.
        current={msg['id']:_notice(msg) for msg in db.db.execute('SELECT * FROM messages')}
        _require(all(visible.get(row[0])==row==current.get(row[0]) for row in wanted))
        ids=[row[0] for row in wanted]
        summary=dict(mode=mode,notices=len(ids))
        return summary,_sig(wanted),([],ids,[],set())
    jobs={(j['user'],j['id']):j for j in visible}
    ids={(row[0],row[1]) for row in wanted}
    goal=None
    if project:
        members={tuple(r) for r in db.db.execute('SELECT u,id FROM tasks WHERE project=?',(project,))}
        _require(members<=jobs.keys(),_HIDDEN)
        _require(members==ids)
        goal=db.db.execute('SELECT goal FROM projects WHERE name=?',(project,)).fetchone()
        _require(goal or members)
    selected=[]
    for row in wanted:
        j=jobs.get((row[0],row[1]))
        _require(j and row==_identity(j) and (not project or project==j['project']))
        _require(not j['active'],_IN_QUEUE)
        selected.append(j)
    _protect(s,ids,project)
    keys={matrix._key(j) for j in selected}
    changes=_matrices(db,project,keys)
    messages=[]
    if ids:
        for msg in db.db.execute('SELECT * FROM messages ORDER BY id'):
            related=db._notice_record(msg)
            if related and (related['user'],related['id']) in ids:
                messages.append(_notice(msg))
    summary=dict(mode=mode,project=project,jobs=len(ids),notices=len(messages),
                 stars=sum(bool(j.get('starred')) for j in selected),
                 unknown=sum(j.get('flag')=='unknown' for j in selected),
                 plan=any(not p for k,v,p in changes),unlinked=sum(p is not None for k,v,p in changes))
    stamp=_sig([summary,selected,goal[0] if goal else None,messages,[(k,v) for k,v,p in changes]])
    return summary,stamp,(ids,[m[0] for m in messages],changes,keys)


def _apply(db,project,action):
    con=db.db
    ids,messages,changes,keys=action
    if messages:
        # Notice windows can remain open across a delete. Never recycle their IDs.
        first,last=con.execute('SELECT min(id),max(id) FROM messages').fetchone()
        low=con.execute('SELECT v FROM saves WHERE k=?',(_LOW,)).fetchone()
        if first<min(1,int(low[0]) if low else 1):
            con.execute('INSERT OR REPLACE INTO saves(k,v) VALUES(?,?)',(_LOW,str(first)))
        high=con.execute('SELECT v FROM saves WHERE k=?',(_KEY,)).fetchone()
        if last>max(0,int(high[0]) if high else 0):
            con.execute('INSERT OR REPLACE INTO saves(k,v) VALUES(?,?)',(_KEY,str(last)))
        con.executemany('DELETE FROM notice_jobs WHERE message=?',[(i,) for i in messages])
        deleted=con.executemany('DELETE FROM messages WHERE id=?',[(i,) for i in messages])
        _require(deleted.rowcount==len(messages))
    for k,_,plan in changes:
        if plan is None:
            con.execute('DELETE FROM saves WHERE k=?',(k,))
        else:
            plan.update(at=int(time.time()),revision=secrets.token_hex(12))
            matrix._write(db,k,plan)
    if ids:
        con.executemany('DELETE FROM saves WHERE k=?',[(matrix._CHECK+key,) for key in keys])
        deleted=con.executemany('DELETE FROM tasks WHERE u=? AND id=? AND active=0',sorted(ids))
        _require(deleted.rowcount==len(ids))
    if project:
        con.execute('DELETE FROM projects WHERE name=?',(project,))


def handle(s,op,b):
    db=s.ledger
    with s.dispatcher.lock,db.lock:
        con=db.db
        _require(not con.in_transaction,'正在保存本机记录，请稍后重试。')
        try:
            draft=getattr(s,'_tidy_draft',None)
            s._tidy_draft=None
            apply=op=='tidyConfirm'
            if apply:
                _require(set(b)=={'op','token','confirm'} and b['confirm']=='local' and draft
                         and b['token']==draft[0] and time.monotonic()<draft[1],
                         '预览已失效，请重新选择要删除的记录。')
                req=draft[2]
            else:
                _require(op=='tidyPreview')
                req=_request(b)
            # Ledger.messages uses its own connection context. Call it before
            # BEGIN. The archive reader makes no writes or commits.
            if req[0]=='notices':
                visible={row['id']:_notice(row) for row in db.messages(False)['rows']}
            con.execute('BEGIN IMMEDIATE' if apply else 'BEGIN')
            if req[0]!='notices':
                visible=db.archive()['rows']
            summary,stamp,action=_plan(s,req,visible)
            if apply:
                _require(stamp==draft[3])
                _apply(db,req[1],action)
                con.commit()
                return summary
            token=secrets.token_hex(24)
            s._tidy_draft=(token,time.monotonic()+300,req,stamp)
            return dict(summary,token=token)
        except sqlite3.Error:
            raise ValueError('本机数据库操作失败，本次删除未完成。请刷新后重试。') from None
        except (KeyError,IndexError,TypeError,RecursionError,json.JSONDecodeError):
            raise ValueError(_CHANGED) from None
        finally:
            if con.in_transaction:
                con.rollback()

