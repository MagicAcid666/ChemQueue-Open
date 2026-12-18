"""Local monitoring scope. Each account keeps independent include and exclude lists."""
import json
import posixpath
import re
import secrets
import time

from connection import HOSTS
from pbs import _pbs_absolute, _pbs_folder, _pbs_hidden


def task_name(job):
    # Display only. Never use a folder label to identify a run or its log.
    return posixpath.basename(_pbs_folder(job)) or job.get('name') or job.get('id') or '未命名'


def mode(db,u):
    return db.prefs.get('monitorModes',{}).get(u,'exclude')


def roots(db,u):
    key='monitorIncludes' if mode(db,u)=='include' else 'monitorFolders'
    return db.prefs.get(key,{}).get(u,[])


def policy(db,u):
    # Use the same single active list locally and in the read-only worker.
    paths=roots(db,u)
    return {mode(db,u):paths} if paths else {}


def filtered(db):
    return any(roots(db,u) for u in set(db.prefs.get('monitorFolders',{})) | set(db.prefs.get('monitorIncludes',{})))


def _current_path(db,job,stored):
    # Never replace a confirmed directory with missing PBS metadata on disk.
    # This one-poll overlay only concerns previously known runs, not new jobs.
    key=(job.get('id'),job.get('runKey',''))
    return db.scope_updates.get(job.get('user'),{}).get(key,stored)


def _outside(db,job,scope):
    stored=_pbs_folder(job)
    current=_current_path(db,job,stored)
    return _pbs_hidden(stored,**scope) or (current!=stored and _pbs_hidden(current,**scope))


def hidden(db,job):
    scope=policy(db,job.get('user'))
    return bool(scope and _outside(db,job,scope))


def hidden_row(db,row,*,stored_only=False):
    scope=policy(db,row['u'])
    if not scope:
        return False
    j=json.loads(row['job'])
    if not _pbs_folder(j):
        j['report']=json.loads(row['report'])
    return _pbs_hidden(_pbs_folder(j),**scope) if stored_only else _outside(db,j,scope)


def report_path(report,scope,*,recheck=False):
    """Only a new server-side metadata check may rebind a saved alias."""
    real=report.get('path')
    path=report.get('scopePath')
    root=report.get('scopeRoot')
    included=scope.get('include',())
    if (root and included and real and path and
            _pbs_absolute(real)==real and _pbs_absolute(path)==path and
            path.startswith(root+'/') and posixpath.basename(real)==posixpath.basename(path) and
            (root in included or (recheck and _pbs_hidden(real,**scope) and not _pbs_hidden(path,**scope)))):
        return path
    return real


def log_hidden(db,job):
    scope=policy(db,job.get('user'))
    return bool(scope and (_outside(db,job,scope)
                           or _pbs_hidden(report_path(job.get('report') or {},scope,recheck=True),**scope)))


def blocked_id(db,u,i):
    if not roots(db,u):
        return False
    row=db.db.execute('SELECT u,job,report FROM tasks WHERE u=? AND id=?',(u,i)).fetchone()
    return bool(row and hidden_row(db,row))


def _parent(s,u,name):
    if name.startswith('/'):
        return _pbs_absolute(name)
    home=next((r.get('path') for r in s.cache.get(u,{}).get('disks',[]) if r['name']=='home'),None)
    if not home and s.app.demo:
        home='/demo/'+u
    return posixpath.join(home,name.removeprefix('~').lstrip('/')) if home else ''


def check_dispatch(s,item):
    u=item['user']
    scope=policy(s.ledger,u)
    if not scope:
        return
    parent=_parent(s,u,item['parent'])
    if not parent:
        raise ValueError('请先刷新队列或使用绝对目录，以核对自动投递范围。')
    if _pbs_hidden(posixpath.join(parent,item['folder']),**scope):
        if 'include' in scope:
            raise ValueError('自动投递需要跟踪并发名额。请将目标目录加入「只监控指定文件夹」，或选择监控范围内的目录。')
        raise ValueError('目标目录已屏蔽，自动投递无法跟踪并发名额。请选择其他目录或取消屏蔽。')


def _rules(db):
    def lists(key):
        return {u:list(db.prefs.get(key,{}).get(u,[])) for u in HOSTS}
    return dict(rules=lists('monitorFolders'),includes=lists('monitorIncludes'),
                modes={u:mode(db,u) for u in HOSTS},revision=db.prefs.get('monitorRevision',0))


def _normalize(raw):
    if not isinstance(raw,list) or len(raw)>128:
        raise ValueError('每个账号的每种模式最多可设置 128 个目录。')
    result=[]
    for p in raw:
        if (not isinstance(p,str) or not p.startswith('/') or '..' in p.split('/') or
                len(p)>4096 or re.search(r'[\x00-\x1f\x7f\ud800-\udfff]',p)):
            raise ValueError('请填写以 / 开头的服务器绝对目录，不使用 .. 或换行符。')
        path=_pbs_absolute(p)
        if not path or path=='/':
            raise ValueError('请选择具体文件夹，不能选择根目录。')
        if path not in result:
            result.append(path)
    if len(json.dumps(result,ensure_ascii=False).encode())>24576:
        raise ValueError('目录列表过长，建议改用共同的上级目录。')
    return result


def _items(db,u=None):
    sql='SELECT u,id,job,report,active FROM tasks'
    for row in db.db.execute(sql if not u else sql+' WHERE u=?',() if not u else (u,)):
        j=json.loads(row['job'])
        if not _pbs_folder(j):
            j['report']=json.loads(row['report'])
        yield row['u'],row['id'],j,_pbs_folder(j),row['active']


def _choices(db):
    result={}
    for u,i,j,path,a in _items(db):
        if path and path!='/':
            item=result.setdefault((u,path),dict(user=u,path=path,total=0,active=0))
            item['total']+=1
            item['active']+=a
    return sorted(result.values(),key=lambda x:(x['user'],_pbs_hidden(x['path'],**policy(db,x['user'])),
                                                 -x['active'],-x['total'],x['path']))


def _in_use(s,u,scope,affected):
    # Never change the meaning of an active dispatcher's slot counts or
    # predecessor checks. Use the same lock order as Dispatcher.start.
    if not scope:
        return
    for run in s.dispatcher.runs.values():
        if run['state'] not in ('active','paused','handoff') and not (run.get('inflight') or run.get('busy')):
            continue
        blocked=any(r['user']==u and r['id'] in affected for refs in
                    (run['submitted'],run['inherited'],run['policy']['predecessors']) for r in refs)
        if run['user']==u:
            parent=_parent(s,u,run['settings']['parent'])
            # The active journal contains the exact directory names even
            # when a queued input only carries its confirmation token.
            import dispatch
            linked=dispatch._linked(s.ledger,run['id'])
            # Check accepted jobs at their recorded locations. Recovered batches
            # can use a different parent from their predecessors. Only the
            # current run's unsent folders can still be dispatched at this parent.
            for item in linked:
                if item['state']=='accepted':
                    blocked=blocked or item['job_id'] in affected
                elif str(item['batch'])==str(run['id']) and not item['moved']:
                    blocked=blocked or _pbs_hidden(posixpath.join(parent,item['folder']),**scope)
            blocked=blocked or (not linked and _pbs_hidden(parent,**scope))
        if blocked:
            raise ValueError('新范围会隐藏并发调度或前序作业。请保留相关目录，或等投递完成后再调整。')


def _impact(s,u,kind,paths):
    db=s.ledger
    scope={kind:paths} if paths else {}
    affected={}
    active=stars=notices=unknown=kept_active=kept_history=0
    for _,i,j,path,a in _items(db,u):
        current=_current_path(db,j,path)
        if not current:
            unknown+=1
        if _outside(db,j,scope):
            affected[i]=(j.get('runKey',''),a,bool(j.get('starred')),path,current)
            active+=a
            stars+=int(bool(j.get('starred')))
        elif a:
            kept_active+=1
        else:
            kept_history+=1
    _in_use(s,u,scope,affected)
    for m in db.db.execute('SELECT * FROM messages ORDER BY id DESC LIMIT 300'):
        job=db._notice_record(m)
        if job and job['user']==u and _outside(db,job,scope):
            notices+=1
        elif not job and paths and db._notice_account(m)==u:
            notices+=1
    result=dict(mode=kind,paths=paths,active=active,history=len(affected)-active,stars=stars,notices=notices,
                keptActive=kept_active,keptHistory=kept_history,unknown=unknown,
                changed=kind!=mode(db,u) or paths!=roots(db,u))
    return result,(affected,kept_active,kept_history,unknown,notices)


def _request(ok):
    if not ok:
        raise ValueError('目录规则或作业已变化，或确认超时。请重新打开文件夹监控并预览。')


def handle(s,op,b):
    db=s.ledger
    if op=='folderRules':
        _request(set(b)=={'op'})
        with db.lock:
            return dict(_rules(db),choices=_choices(db))
    if op=='folderPreview':
        u=b.get('user')
        _request(u in HOSTS and set(b)-{'mode'}=={'op','user','paths','revision'})
        paths=_normalize(json.loads(b['paths']))
        with s.dispatcher.lock,db.lock:
            rev=db.prefs.get('monitorRevision',0)
            _request(str(rev)==b['revision'])
            # Legacy callers may edit an exclusion list only while it is active.
            _request('mode' in b or mode(db,u)=='exclude')
            kind=b.get('mode','exclude')
            _request(kind in ('include','exclude'))
            if kind=='include' and not paths:
                raise ValueError('只监控指定文件夹时请至少添加一个目录。需要监控全部时，请切换到屏蔽模式并清空屏蔽列表。')
            result,affected=_impact(s,u,kind,paths)
            token=secrets.token_hex(24)
            s._folder_draft=(token,u,rev,time.monotonic()+600,kind,paths,affected)
            return dict(result,token=token)
    _request(op=='folderApply' and set(b)=={'op','token','confirm'} and b.get('confirm')=='monitor')
    draft=getattr(s,'_folder_draft',None)
    _request(draft and draft[0]==b['token'])
    token,u,rev,expires,kind,paths,affected=draft
    # Wait out an existing poll before changing settings. A poll with the
    # previous scope must not write observations after this request returns.
    with s.fetch[u],s.dispatcher.lock,db.lock:
        _request(s._folder_draft is draft and expires>=time.monotonic() and rev==db.prefs.get('monitorRevision',0))
        s._folder_draft=None
        result,now=_impact(s,u,kind,paths)
        _request(affected==now)
        if result['changed']:
            new=_rules(db)
            new['modes'][u]=kind
            new['includes' if kind=='include' else 'rules'][u]=paths
            # Editing active aliases must preserve the rules of hidden ones.
            db.save(monitorFolders={**db.prefs.get('monitorFolders',{}),**new['rules']},
                    monitorIncludes={**db.prefs.get('monitorIncludes',{}),**new['includes']},
                    monitorModes={**db.prefs.get('monitorModes',{}),**new['modes']},monitorRevision=rev+1)
            if not paths:
                db.scope_updates.pop(u,None)
            # Keep capacity and timestamps unchanged. A fresh snapshot will
            # repopulate jobs revealed by removing a rule.
            for key,cached in list(s.cache.items()):
                if key!=u:
                    # A revision on another account is not a fresh PBS poll.
                    cached['monitorRevision']=rev+1
                    continue
                jobs=[j for j in cached.get('jobs',[]) if not hidden(db,j)]
                s.cache[key]=dict(cached,jobs=jobs,monitorRevision=rev+1,scopePending=True)
            s.last[u]=0
        return _rules(db)

