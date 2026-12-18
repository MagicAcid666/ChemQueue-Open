"""Rebind a departed job's diagnostic output to a verified calculation log."""
import json
import posixpath
import re

import folder_scope
from state import analyze, brief

_PBS = re.compile(r'\.[oe](\d+)(?:\[\d*\])?(?:[-._][\w.-]+)?$', re.I)
_STALE = '作业、监控范围或日志已变化，请刷新后重试。'
_UNCERTAIN = '未能唯一核实这份计算日志。已保留原记录，请在工作目录中核对文件。'


def eligible(j):
    r = j.get('report') or {}
    if (j.get('active') or j.get('batchLog') or j.get('restoredHistory') or
            j.get('restoredStar') or (j.get('autoLog') or {}).get('saved')
            or r.get('sourceConflict') or not j.get('workdir') or not j.get('id')
            or not (j.get('started') or j.get('submittedAt'))):
        return False
    path = r.get('path') or ''
    if not path:
        return j.get('flag') == 'unknown'
    m = _PBS.search(posixpath.basename(path))
    return bool(m and m.group(1)==j['id'].partition('.')[0] and
                not path.lower().endswith(('.log','.out','.gout','.orcaout')) and
                path in (j.get('stdout'), j.get('stderr')) and r.get('mtime') and r.get('size') is not None)


def evidence(j):
    out = {k:j.get(k) for k in ('id','name','started','submittedAt','finishedAt','seen','workdir',
                                 'stdout','stderr','group','index')}
    r = j.get('report') or {}
    out.update({k:r.get(k) for k in ('stamp','size','mtime','scopeRoot','scopePath') if r.get(k) is not None})
    out.update(batch=False, path=r.get('path') or '')
    return out


def prepare(db, user, jobs):
    if not 1 <= len(jobs) <= 32 or len(set(j['id'] for j in jobs))!=len(jobs):
        raise ValueError('请分组重新识别日志。')
    with db.lock:
        for j in jobs:
            if (j['user']!=user or not eligible(j) or folder_scope.hidden(db,j) or
                    (j['report'].get('path') and folder_scope.log_hidden(db,j))):
                raise ValueError('仅支持监控范围内已离队且缺少计算日志的原始作业。')
        return dict(old=[evidence(j) for j in jobs], **folder_scope.policy(db,user))


def summarize(j, record):
    if not record:
        raise ValueError(_UNCERTAIN)
    path=record.get('path') or ''
    folder=j['workdir'].rstrip('/')
    if (not path.lower().endswith(('.log','.out','.gout','.orcaout')) or not path.startswith('/')
            or path!=posixpath.normpath(path) or posixpath.dirname(path)!=folder or not folder
            or path in (j.get('stdout'), j.get('stderr')) and path==j['report'].get('path')
            or not record.get('stamp') or not record.get('size') or not record.get('mtime')):
        raise ValueError(_UNCERTAIN)
    # Remote checks handle clock skew. This bound uses only remote timestamps.
    start=j.get('started') or j.get('submittedAt')
    end=j.get('finishedAt') or j['report'].get('mtime')
    if record['mtime']+180 < start or (end and record['mtime']>end+180):
        raise ValueError(_UNCERTAIN)
    report=brief(analyze(record))
    if report.get('status') not in ('normal','error'):
        raise ValueError(_UNCERTAIN)
    return report


def _distinct(db,j,path):
    for row in db.db.execute('SELECT job,report,active FROM tasks WHERE u=? AND id<>?', (j['user'],j['id'])):
        other=json.loads(row['job'])
        if path in (other.get('batchLog'),other.get('stdout'),json.loads(row['report']).get('path')):
            return False
        if (other.get('workdir') or '').rstrip('/')==j['workdir'].rstrip('/'):
            return False
    return True


def update_locked(db, original, report):
    """Caller holds the ledger lock and an IMMEDIATE transaction. Never merge by name."""
    u,job_id=original['user'],original['id']
    row=db.db.execute('SELECT * FROM tasks WHERE u=? AND id=?',(u,job_id)).fetchone()
    if not row:
        raise ValueError(_STALE)
    current=json.loads(row['job'])
    current.update(active=bool(row['active']),seen=row['seen'],report=json.loads(row['report']),flag=row['flag'])
    if (current.get('id')!=job_id or current.get('user')!=u
            or current.get('runKey','')!=original.get('runKey','') or not eligible(current)
            or evidence(current)!=evidence(original) or current['report']!=original['report']
            or current['flag']!=original['flag'] or folder_scope.hidden(db,current)
            or folder_scope.log_hidden(db,dict(current,report=report))):
        raise ValueError(_STALE)
    if not _distinct(db,current,report['path']):
        raise ValueError('有其他作业使用同一工作目录或结果路径。为避免串用日志，请到工作目录手动核对。')
    count=db.db.execute('UPDATE tasks SET report=?,flag=? WHERE u=? AND id=? AND active=0',
                        (json.dumps(report),report['status'],u,job_id)).rowcount
    if count!=1:
        raise ValueError(_STALE)


def rediscover(service,b):
    if service.app.demo:
        raise ValueError('演示模式无法重新识别远端日志。')
    db=service.ledger
    user=b['user']
    with service.fetch[user]:
        with db.lock:
            j=service.job_record(b)
            if not j.get('runKey'):
                raise ValueError(_STALE)
            req=prepare(db,user,[j])
            rev=db.prefs.get('monitorRevision')
        found=service.app.accounts[user].call('resolveLogs',req)
        report=summarize(j,found.get(j['id']))
        with db.lock,db.db:
            db.db.execute('BEGIN IMMEDIATE')
            if db.prefs.get('monitorRevision')!=rev or req!=prepare(db,user,[j]):
                raise ValueError(_STALE)
            update_locked(db,j,report)
        if service.starlogs:
            service.starlogs.wake(user)
        return service.job_record(b)

