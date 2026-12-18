"""Confirmed SP-only continuation of an identified, failed Gaussian pipeline.

No client-supplied paths, script text, checkpoint filenames, or SSH options.
One approval grants one attempt. The journal reserves it before the write.
"""
import json
import posixpath
import re
import secrets
import threading
import time

import batch
import batches
import dispatch
import pipeline
from connection import AccessError, RemoteError
import profiles
import folder_scope

_LOCK=threading.Lock()
_TTL=900


def _origin(s,ref):
    db=s.ledger
    row=db.db.execute("""SELECT i.*,b.u,b.settings,f.pins FROM batch_items i
           JOIN batches b ON b.id=i.batch LEFT JOIN flow_receipts f ON f.folder=i.folder
           WHERE i.batch=? AND i.folder=?""",(ref['batch'],ref['folder'])).fetchone()
    if not row or row['state']!='accepted' or row['moved'] or not row['run'] or not row['job_id']:
        raise ValueError('原作业未绑定明确的 调度器 回执，请先在批次记录中核对。')
    if not row['pins']:
        raise ValueError('原作业没有可核对的分步摘要，旧版任务请手工复核。')
    previous=db.db.execute("""SELECT i.batch,i.state FROM flow_receipts f JOIN batch_items i
            ON i.folder=f.folder WHERE f.origin=? AND i.state<>'unsent' LIMIT 1""",(row['folder'],)).fetchone()
    if previous:
        raise ValueError('此作业已发起续算，请查看批次 #'+str(previous['batch'])+' 并核对回执，不能重复提交。')
    user=row['u']
    settings=json.loads(row['settings'])
    spec=json.loads(settings.get('pipeline') or '{}')
    if (user not in s.app.accounts or settings.get('user')!=user or spec.get('end')!='sp'
            or spec.get('target') not in ('min','ts')):
        raise ValueError('仅支持同一账号中以单点为最后一步的 Gaussian 多步任务。')
    source=dict(user=user,id=row['job_id'],runKey=row['run'])
    profiles.job_key(user,source['id'])
    j=s.job_record(source)
    work=(j.get('workdir') or '').rstrip('/')
    name=row['folder'].split('_',2)[-1]
    main=posixpath.join(work,name+'.log')
    report=j.get('report') or {}
    if (not work.startswith('/') or posixpath.normpath(work)!=work or
            posixpath.basename(work)!=row['folder'] or report.get('sourceConflict')
            or (report.get('path') or main)!=main or (j.get('batchLog') or main)!=main):
        raise ValueError('原作业目录或日志归属发生变化，无法安全续算。')
    if j['active'] or j['flag']=='normal' or report.get('status')=='normal':
        raise ValueError('原任务仍在队或已经成功，请刷新控制台后核对。')
    if j.get('exitStatus')==0 and j['flag']!='error':
        raise ValueError('原作业退出状态未显示失败，不能自动续算。')
    schedule=settings.get('schedule')
    limit=dispatch.config(settings)['limit'] if schedule else 0
    ids=set()
    active=0
    if schedule:
        for member in dispatch._linked(db,row['batch']):
            if (str(member['batch']) not in getattr(db,'dispatch_owned',set())
                    and batches._guarded(db,'run:'+str(member['batch']))):
                raise ValueError('另一个实例正在管理关联批次，请在原实例中核对和续算。')
            if member['state']=='unknown':
                raise ValueError('关联批次仍有回执未知，请先核对。')
            if member['state']!='accepted' or member['folder']==row['folder']:
                continue
            if not member['run']:
                raise ValueError('同批作业的运行标识不完整，请先在批次记录核对。')
            other=s.job_record(dict(user=user,id=member['job_id'],runKey=member['run']))
            if not batches._matches(other,member['folder']):
                raise ValueError('同批作业的回执与工作目录不符，请核对。')
            profiles.job_key(user,other['id'])
            if other['id'] in ids or other['id']==source['id']:
                raise ValueError('存在重复的 调度器 编号，请核实原作业。')
            ids.add(other['id'])
            active+=int(other['active'])
            if (not other['active'] and other['flag'] not in ('normal','error')
                    and not (other.get('timing') or {}).get('at')
                    and dispatch._within_grace(db,other)):
                raise ValueError('同批作业尚未确认离队，请先刷新并核对。')
        if active>=limit:
            raise ValueError('已达原批次并发上限，请等待名额释放并刷新。')
    req=dict(workdir=work,folder=row['folder'],id=j['id'],target=spec['target'],
             input=name+'.'+row['file'].rsplit('.',1)[-1].lower(),limit=limit,ids=sorted(ids))
    return dict(request=req,source=source,settings=settings,spec=spec,pins=json.loads(row['pins']),
                digest=row['digest'],
                name=name,file=row['file'],batch=str(row['batch']),project=j.get('project') or settings['project'],
                error=bool(j['flag']=='error' or report.get('status')=='error' or j.get('exitStatus') not in (None,0)))


def _same(old,current):
    # Siblings can have been admitted meanwhile. Always use their current IDs.
    def stable(x):
        return dict(x,request=dict(x['request'],ids=[]))
    if stable(old)!=stable(current):
        raise ValueError('作业、项目或并发设置已变化，请重新预览。')


def _construct(origin,data,b):
    """Rebuild the original stages independently before applying the SP change."""
    req=origin['request']
    spec=origin['spec']
    settings=origin['settings']
    pins=origin['pins']
    contents=data['contents']
    proof=data['proof']
    status=data['status']
    from resume_remote import _resume_status
    _resume_status(status,req['target'])
    if (len(status.splitlines())==5 and not origin['error']):
        raise ValueError('单点记录停在执行中，仍缺少异常退出证据，请核对 调度器 及作业日志。')
    if b.get('statusSha256') and b['statusSha256']!=batches._sha(status):
        raise ValueError('阶段进度已变化，请刷新后重新预览。')
    d={k:settings[k] for k in batch._FIELDS if k not in ('file','content')}
    d.update(file=origin['file'],name=origin['name'],input=req['input'],content=contents['opt'],
             parent=posixpath.dirname(req['workdir']),project=origin['project'],
             folder='LQ_'+secrets.token_hex(8)+'_'+origin['name'],pipeline=settings['pipeline'])
    pipeline.prepare(d)
    d['scheduler']=profiles.queue_scheduler(d['user'])
    expected={'pipeline-run.sh',profiles.script_name(d['user'])}
    reused=set()
    for step in d['stages']:
        expected.add(step['input'])
        if (contents[step['key']]!=step['content']
                or batches._sha(step['content'])!=pins.get(step['input'])):
            raise ValueError('原始输入与当时的多步计划或本机摘要不一致。')
        if step['key']!='sp':
            reused.update(step[f] for f in ('input','log','chk'))
    if (set(pins)!=expected or any(proof.get(k)!=v for k,v in pins.items())
            or proof.get('pipeline-status.txt')!=batches._sha(status)
            or set(data['hashes'])!=reused or
            set(proof)!=expected|reused|{'pipeline-status.txt','pipeline-opt.sha256','pipeline-freq.sha256'}
            or any(not re.fullmatch('[0-9a-f]{64}',v) for v in proof.values())
            or any(proof[k]!=v for k,v in data['hashes'].items())):
        raise ValueError('脚本、日志、输入或检查点摘要不一致，禁止复用。')
    hours=b.get('hours',settings['hours'])
    if not re.fullmatch('[1-9][0-9]{0,2}',hours):
        raise ValueError('时限为 1 至 999 小时。')
    next_spec=dict(spec,sp=b.get('sp',spec['sp']).strip())
    d.update(hours=hours,pipeline=json.dumps(next_spec,ensure_ascii=False),
             continuation=dict(req,hashes=data['hashes'],proof=proof))
    pipeline.prepare(d)
    d['script']=batch._batch_script(d)
    return d


def _read(s,origin):
    account=s.app.accounts[origin['source']['user']]
    try:
        return account.call('resumeSource',origin['request'])
    except RemoteError as e:
        text=str(e)
        if 'still in ' in text:
            raise ValueError('原作业仍在 调度器 中，不能续算。') from None
        if 'concurrency limit' in text:
            raise ValueError('原批次并发名额不足，请刷新后再试。') from None
        raise ValueError('无法核实原作业、分步清单或文件，请保留原目录并检查。'+text[:180]) from None


def _preview(s,b):
    db=s.ledger
    if (not re.fullmatch('[1-9][0-9]{0,17}',b.get('batch','')) or
            not re.fullmatch('LQ_[0-9a-f]{16}_[A-Za-z][a-zA-Z0-9_]{0,14}',b.get('folder',''))):
        raise ValueError('请从具体批次选择多步作业。')
    ref=dict(batch=b['batch'],folder=b['folder'])
    with db.lock:
        origin=_origin(s,ref)
    if any(k in b and b[k]!=v for k,v in origin['source'].items()):
        raise ValueError('原作业身份与进度记录不符，请刷新。')
    raw=_read(s,origin)
    try:
        d=_construct(origin,raw,b)
    except (TypeError,KeyError,AttributeError,IndexError,UnicodeError):
        raise ValueError('原始输入或分步证据不完整，不能自动续算。') from None
    with db.lock:
        _same(origin,_origin(s,ref))
        if origin['settings'].get('schedule'):
            folder_scope.check_dispatch(s,d)
    token=secrets.token_hex(24)
    with _LOCK:
        pending=_prune(s)
        if len(pending)>=16:
            pending.pop(next(iter(pending)))
        pending[token]=(time.monotonic(),origin,d)
    # Do not share mutable references with in-process API consumers.
    import copy
    return dict(copy.deepcopy(d),confirm=token,bytes=raw['bytes'],oldSp=origin['spec']['sp'],
                oldHours=origin['settings']['hours'],before=raw['contents']['sp'],
                source=origin['source'].copy(),limit=origin['request']['limit'],
                reason=raw['status'].splitlines()[-1].split('\t')[-1])


def _prune(s):
    drafts=getattr(s,'continuation_drafts',None)
    if drafts is None:
        drafts=s.continuation_drafts={}
    for token,(issued,_,_) in list(drafts.items()):
        if time.monotonic()-issued>_TTL:
            del drafts[token]
    return drafts


def _claim(s,origin,d):
    db=s.ledger
    with db.lock,db.db:
        # Serialize across desktop instances as well as double clicks. Unknown
        # remains reserved even on process exit or an ambiguous SSH failure.
        db.db.execute('BEGIN IMMEDIATE')
        now=_origin(s,dict(batch=origin['batch'],folder=origin['request']['folder']))
        _same(origin,now)
        if origin['settings'].get('schedule'):
            folder_scope.check_dispatch(s,d)
        d['continuation']['ids']=now['request']['ids']
        if batch._batch_script(d.copy())!=d['script']:
            raise ValueError('续算脚本已变化，请重新预览。')
        item=batches._metadata(s,dict(content=d['content'],retryOf=json.dumps(origin['source'])),d)
        # The staged optimization always has a %Chk, even when the user's
        # input omitted it. Preserve the original duplicate-check convention.
        old=origin['settings']['pipeline']
        if batches._digest(d['content'],old,False)!=origin['digest']:
            if batches._digest(d['content'],old,True)!=origin['digest']:
                raise ValueError('原批次输入摘要不一致，请核对后重新预览。')
            item['digest']=batches._digest(d['content'],d['pipeline'],True)
        item['origin']=origin['request']['folder']
        item['settings']['continuation']=dict(batch=origin['batch'],folder=item['origin'],
            limit=origin['request']['limit'],oldSp=origin['spec']['sp'],
            oldHours=origin['settings']['hours'],hashes=d['continuation']['hashes'])
        # Store the original policy to link any further failure in this chain.
        if origin['settings'].get('schedule'):
            item['settings']['schedule']=origin['settings']['schedule']
        bid=batches._insert(db,[item])
        db.db.execute("UPDATE batch_items SET state='unknown' WHERE batch=?",(bid,))
        batches._sending(db,item,d)
    return str(bid),item


def _submit(s,b):
    with _LOCK:
        preview=_prune(s).pop(b.get('confirm'),None)
    if not preview:
        raise ValueError('此续算预览已过期或已使用，请核对批次记录。')
    issued,origin,d=preview
    user=d['user']
    with s.dispatcher.admission[user]:
        if s.stopped.is_set() or time.monotonic()-issued>_TTL:
            raise ValueError('本次确认已失效，未提交续算。')
        bid,item=_claim(s,origin,d)
        try:
            remote={k:v for k,v in d.items() if k not in ('file','project','sync','user')}
            result=s.app.accounts[user].call('uploadSubmit',remote)
            if profiles.job_key(user,result.get('id')) in {profiles.job_key(user,x) for x in [origin['source']['id']]+d['continuation']['ids']}:
                raise ValueError('调度器 回执编号与原批次冲突，请核对。')
            if (result['user']!=user or result['workdir']!=posixpath.join(d['parent'],d['folder'])
                    or result['path']!=posixpath.join(result['workdir'],profiles.script_name(user))
                    or result['log']!=posixpath.join(result['workdir'],d['name']+'.log')):
                raise ValueError('续算回执与预览不匹配。')
        except Exception as exc:
            safe=type(exc) is AccessError or getattr(exc,'not_sent',False) is True
            if safe:
                with s.ledger.lock,s.ledger.db:
                    s.ledger.db.execute("""UPDATE batch_items SET state='unsent'
                                        WHERE folder=? AND state='unknown'""",(d['folder'],))
            s.app.entry(user,'continueSubmit',d['folder'],str(exc)[:240],False)
            if safe:
                raise ValueError('批次 #'+bid+' 未发出，请核对后从原作业重新预览。'+str(exc)[:180]) from None
            raise ValueError('续算回执未知，请核对批次 #'+bid+'，不能重复提交。'+str(exc)[:140]) from None
        else:
            batches._accepted(s,item,result)
            return dict(result,batch=bid,folder=d['folder'])
        finally:
            batches._release(s.ledger,'send:'+d['folder'])


def handle(s,op,b):
    if s.app.demo:
        raise ValueError('演示模式不读取真实检查点，也不投递续算。')
    batches._init(s.ledger)
    if op=='continuePreview':
        return _preview(s,b)
    if op=='continueSubmit' and set(b)<={'op','confirm'}:
        return _submit(s,b)
    raise ValueError('请从已核对的预览确认续算。')

