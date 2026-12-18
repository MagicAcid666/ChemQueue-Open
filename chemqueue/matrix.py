"""Project stage plans, separate from PBS job counts and remote dispatch."""
import hashlib
import json
import re
import secrets
import time
from collections import Counter, defaultdict

import matrix_evidence
import matrix_jobs
import folder_scope

STAGES=('opt','freq','sp','ircF','ircR')
_STATES=('off','missing','queued','done','failed','review')
_PREFIX='matrix/v1/'
_CHECK='matrix-status/v1/'
_KEY=re.compile('[0-9a-f]{32}')
_MAX_ROWS=500


def _digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=True,sort_keys=True,
                                     separators=(',',':')).encode()).hexdigest()[:32]


def _key(j):
    fields=['user','id','runKey']
    if not j.get('runKey'):
        fields+=['submitted','workdir','name','stdout']
    return _digest([j.get(k) for k in fields])


def _identity(j):
    return j['user'],j['id'],j.get('runKey','')


def _read(db,k):
    row=db.db.execute('SELECT v FROM saves WHERE k=?',(k,)).fetchone()
    return json.loads(row[0]) if row else {}


def _write(db,k,value):
    db.db.execute('INSERT OR REPLACE INTO saves(k,v) VALUES(?,?)',
                  (k,json.dumps(value,ensure_ascii=False,separators=(',',':'))))


def _projects(db):
    counts=Counter(dict(db.db.execute('SELECT project,count(*) FROM tasks GROUP BY project')))
    blocked=set()
    if folder_scope.filtered(db):
        current=db.archive()
        blocked=set(counts)-set(current['goals'])
        counts=Counter(j['project'] for j in current['rows'])
    for name, in db.db.execute('SELECT name FROM projects'):
        counts.setdefault(name,0)
    saved={}
    for v, in db.db.execute('SELECT v FROM saves WHERE k GLOB ?',(_PREFIX+'*',)):
        item=json.loads(v)
        name=item['project']
        saved[name]=item
        counts.setdefault(name,0)
    options=[dict(name=n,jobs=c,planned=sum(len(r['stages']) for r in saved.get(n,{}).get(
             'plan',{}).get('rows',[])),at=saved.get(n,{}).get('at',0)) for n,c in counts.items() if n and n not in blocked]
    options.sort(key=lambda r:(-r['at'],-r['jobs'],r['name'].casefold()))
    return options,saved


def _label(text):
    if (not isinstance(text,str) or not 1<=len(text.strip())<=80
            or re.search(r'[\x00-\x1f\x7f\ud800-\udfff]',text)):
        raise ValueError('物种和构象名称各需 1 至 80 个可见字符。')
    return text.strip()


def _validate(p):
    if (not isinstance(p,dict) or set(p)!= {'rows'} or not isinstance(p['rows'],list)
            or len(p['rows'])>_MAX_ROWS):
        raise ValueError('每个项目最多 500 个构象。')
    names=set()
    n=0
    for r in p['rows']:
        if (not isinstance(r,dict) or set(r)!={'species','conf','target','stages','links','picks'}
                or r['target'] not in ('any','ts','min')):
            raise ValueError('请核对构象与驻点类型。')
        r['species'],r['conf']=_label(r['species']),_label(r['conf'])
        name=(r['species'].casefold(),r['conf'].casefold())
        if name in names:
            raise ValueError('同一物种下的构象名不能重复。')
        names.add(name)
        stages,links,picks=r['stages'],r['links'],r['picks']
        if (not isinstance(stages,list) or not 1<=len(stages)<=len(STAGES)
                or not all(k in STAGES for k in stages) or len(set(stages))!=len(stages)
                or not isinstance(links,dict) or not isinstance(picks,dict)
                or set(links)-set(stages) or set(picks)-set(links)):
            raise ValueError('请至少安排一个步骤，取消计划时请同时移除该格的关联。')
        for k,keys in links.items():
            if (not isinstance(keys,list) or not 1<=len(keys)<=128
                    or not all(isinstance(x,str) and _KEY.fullmatch(x) for x in keys)
                    or len(keys)!=len(set(keys)) or k in picks and picks[k] not in keys):
                raise ValueError('请核对该格的候选作业和选用结果。')
            n+=len(keys)
    if n>8000:
        raise ValueError('当前计划关联作业过多，请拆分项目。')
    return p


def _keys(p):
    return {k for r in p['rows'] for ids in r['links'].values() for k in ids}


def _families(jobs):
    """Only explicit run-bound retry edges connect jobs; never infer retries by name."""
    ids={_identity(j):k for k,j in jobs.items() if j.get('runKey')}
    graph=defaultdict(set)
    for key,j in jobs.items():
        ref=j.get('retryOf')
        if ref and j.get('runKey') and (other:=ids.get(_identity(ref))):
            graph[key].add(other)
            graph[other].add(key)
    families={}
    for key in jobs:
        if key in families:
            continue
        found=set()
        stack=[key]
        while stack:
            current=stack.pop()
            if current not in found:
                found.add(current)
                stack.extend(graph[current]-found)
        members=sorted(found,key=lambda x:(-jobs[x].get('seen',0),x))
        for x in members:
            families[x]=members
    return families


def _distinct_results(good,stage,jobs):
    """SP continuations copy two existing results; all attempts stay inspectable."""
    if stage not in ('opt','freq'):
        return good
    groups=defaultdict(list)
    for c in good:
        key=c['key']
        signature=None
        depth=0
        while True:
            j=jobs[key]
            ref=j.get('retryOf')
            p=j.get('pipeline') or {}
            reuse=p.get('reuse')
            if not reuse or not ref or not ref.get('runKey') or ref['user']!=j['user']:
                break
            # Receipt validation enforces decreasing batch IDs for each hop.
            parent=_key(ref)
            before=(jobs.get(parent) or {}).get('pipeline') or {}
            if (before.get('folder')!=reuse['folder'] or before.get('batch')!=reuse['batch']
                    or any(p['spec'].get(k)!=before['spec'].get(k) for k in ('target','end','freq'))):
                break
            status=p.get('status')
            if status or not depth:
                if not status or not any(s.get('key')==stage and s.get('reused') is True
                                         for s in status.get('steps',[])):
                    break
            proof=_digest(reuse['hashes'])
            if signature and signature!=proof:
                break
            if not depth:
                c['reason']+=' 续算复用原作业 '+ref['id']+' 的结果。'
            key,signature,depth=parent,proof,depth+1
        groups[key].append((depth,signature,c))
    results=[]
    for group in groups.values():
        if len({sig for _,sig,_ in group if sig})>1:
            results.extend(c for _,_,c in group)
        else:
            results.append(min(group,key=lambda item:item[0])[2])
    return results


def _cell(keys,pick,stage,target,jobs,families,labels,demo=False):
    candidates=[]
    for key in dict.fromkeys(x for k in keys for x in families.get(k,[k])):
        j=jobs.get(key)
        if j is None:
            c=dict(state='review',reason='作业已移出项目或运行标识已变化，请重新关联。')
        elif demo:
            c=j['_sample'][stage]
        elif j.get('_readFailed'):
            c=dict(state='review',reason='上次补读未通过，请重新核对。原始摘要已保留。')
        else:
            c=matrix_evidence.classify(j,stage,target,j.get('pipeline'))
        candidates.append(dict(c,key=key,label=labels.get(key,'原作业')))
    cell=dict(candidates=candidates,chosen='',state='missing',reason='已计划，尚未关联作业。')
    if not candidates:
        return cell
    good=_distinct_results([c for c in candidates if c['state']=='done'],stage,jobs)
    selected=next((c for c in candidates if c['key']==pick),None)
    if selected:
        if selected['state']!='done':
            cell.update(state='review',reason='已选结果需要重新核实。'+selected['reason'])
            return cell
    elif len(good)>1:
        cell.update(state='review',reason='有多个已完成的结果，请指定采用哪一份。')
        return cell
    elif good:
        selected=good[0]
    else:
        for state in ('queued','review','failed'):
            candidate=next((c for c in candidates if c['state']==state),None)
            if candidate:
                cell.update(state=state,reason=candidate['reason'])
                return cell
    if selected:
        cell.update(state='done',chosen=selected['key'],reason=selected['reason'])
    return cell


def _collisions(plan,families):
    counts=Counter()
    for r in plan['rows']:
        for k,keys in r['links'].items():
            counts.update({(k,families[x][0] if x in families else x) for x in keys})
    return Counter({key:n for key,n in counts.items() if n>1})


def _evaluate(plan,jobs,families,labels,demo=False):
    counts=dict.fromkeys(_STATES,0)
    rows=[]
    duplicates=_collisions(plan,families)
    for r in plan['rows']:
        cells={}
        for k in STAGES:
            if k not in r['stages']:
                cell=dict(state='off',chosen='',candidates=[],reason='此构象未安排该步骤。')
            else:
                cell=_cell(r['links'].get(k,[]),r['picks'].get(k),k,r['target'],jobs,families,labels,demo)
                if any((k,families[x][0] if x in families else x) in duplicates for x in r['links'].get(k,[])):
                    cell.update(state='review',chosen='',reason='同一作业或重算已关联多个构象，请移除重复关联。')
            counts[cell['state']]+=1
            cells[k]=cell
        rows.append(dict(cells=cells))
    counts['total']=sum(counts.values())-counts['off']
    return dict(rows=rows,counts=counts)


def _binding(j):
    p=j['pipeline']
    data=[_key(j),j.get('workdir'),p['folder'],p['batch'],p['spec']]
    if p.get('reuse'):
        data.extend([p['reuse'],j.get('retryOf')])
    return _digest(data)


def _jobs(services,project):
    jobs={}
    # A result path shared by historical jobs cannot establish which run
    # produced it. Include aliases outside the open project, just like qualityRead.
    all_jobs=matrix_jobs.collect(services,None)
    paths=Counter((j['user'],path) for j in all_jobs
                  for path in {j.get('batchLog'),j['report'].get('path')} if path)
    for j in all_jobs:
        if j['project']!=project:
            continue
        if not j['active'] and any(paths[j['user'],path]>1
                for path in (j.get('batchLog'),j['report'].get('path')) if path):
            j['report']['sourceConflict']=True
        key=_key(j)
        p=j['pipeline']
        record=_read(services.ledger,_CHECK+key)
        if p:
            if record and record['binding']==_binding(j):
                p['status']=record['status']
                j['checked']=record['at']
        elif record.get('failed') and record.get('binding')==_digest(j['report']):
            j['_readFailed']=True
        j['suggested']=matrix_evidence.suggest(j,p)
        jobs[key]=j
    return jobs


def _summary(key,j,root):
    keep=('user','id','runKey','seen','name','active','flag','retryOf','retriedBy','checked','suggested')
    report=j.get('report',{})
    p=j.get('pipeline')
    return dict({x:j.get(x) for x in keep},key=key,family=root,route=report.get('route') or '',
                pipeline=bool(p),canCheck=bool(matrix_evidence.has_identity(j) and not report.get('sourceConflict')
                and (p or not j['active'] and report.get('path') and not j.get('pipelineIssue'))))


def _check(services,project,key):
    db=services.ledger
    with db.lock:
        job=_jobs(services,project).get(key)
    if not job or not matrix_evidence.has_identity(job) or job['report'].get('sourceConflict') or job.get('pipelineIssue'):
        raise ValueError('没有可核对的原作业，请刷新项目。')
    if not job['pipeline']:
        import quality
        if job['active'] or not job['report'].get('path'):
            raise ValueError('当前记录没有可补读的已结束日志。')
        try:
            quality.handle(services,dict(user=job['user'],id=job['id'],runKey=job['runKey'],
                                         path=job['report'].get('path')))
        except Exception:
            with db.lock,db.db:
                _write(db,_CHECK+key,dict(binding=_digest(job['report']),failed=True))
            raise
        else:
            with db.lock,db.db:
                db.db.execute('DELETE FROM saves WHERE k=?',(_CHECK+key,))
    else:
        # Store only the stage evidence. Failed refreshes must not leave
        # earlier positive evidence in use after an explicit recheck.
        binding=_binding(job)
        checked=None
        try:
            result=matrix_jobs.stage_status(services,job)
            checked={k:result.get(k) for k in ('steps','job','workdir','demo','manifestSha256')}
        finally:
            with db.lock,db.db:
                current=_jobs(services,project).get(key)
                if current and current.get('pipeline') and _binding(current)==binding:
                    _write(db,_CHECK+key,dict(binding=binding,status=checked,at=int(time.time()) if checked else 0))
    return {}


_SUFFIX=re.compile(r'^(.+?)[._ -]+(optfreq|opt|freq|sp|irc[._ -]?(?:f(?:orward|wd)?|r(?:everse|ev)?))$',re.I)


def _seed(plan,jobs,families,keys,fallback='',both=False):
    """Propose new rows only. Suffixes are hints; they never establish success."""
    if (fallback and fallback not in STAGES or not isinstance(keys,list)
            or not all(isinstance(k,str) and k in jobs for k in keys)):
        raise ValueError('所选作业已发生变化，请刷新。')
    seen={x for k in _keys(plan) for x in families.get(k,[k])}
    names={(r['species'].casefold(),r['conf'].casefold()) for r in plan['rows']}
    proposed={}
    first=len(plan['rows'])
    limit=0
    for k in keys or jobs:
        if k in seen:
            continue
        group=families[k]
        seen.update(group)
        root=next((x for x in group if not jobs[x].get('retryOf')),k)
        j=jobs[root]
        stem=re.sub(r'\.(?:gjf|com|log|out)$','',j.get('name') or j['id'],flags=re.I)
        suffix=_SUFFIX.fullmatch(stem)
        stages=[s for s in STAGES if any(s in jobs[x]['suggested'] for x in group)]
        guess=[]
        if suffix:
            tag=re.sub('[._ -]','',suffix[2].casefold())
            guess=(['opt','freq'] if tag=='optfreq' else ['ircF' if tag[3]=='f' else 'ircR']
                   if tag.startswith('irc') else [tag])
        if not stages:
            stages=guess or ([fallback] if fallback else [])
        if not stages:
            limit+=1
            continue
        short=(suffix[1] if suffix and set(guess)<=set(stages) else stem).strip()[:80] or j['id']
        # With a matching explicit suffix, group proposed jobs by exact common stem.
        # Bare same-name jobs remain distinct unless they share a retry reference.
        merge=short.casefold() if suffix and set(guess)<=set(stages) else None
        r=proposed.get(merge)
        if not r:
            if len(plan['rows'])>=_MAX_ROWS:
                raise ValueError('构象超过 500 个，请分项目或勾选部分作业。')
            n=1
            while (short.casefold(),str(n)) in names:
                n+=1
            names.add((short.casefold(),str(n)))
            r=dict(species=short,conf=str(n),target='any',stages=list(STAGES[:3]),links={},picks={})
            plan['rows'].append(r)
            if merge:
                proposed[merge]=r
        for s in stages:
            if s not in r['stages']:
                r['stages'].append(s)
            r['links'].setdefault(s,[]).append(root)
    for r in plan['rows'][first:]:
        kinds=set()
        for key in r['links'].get('opt',[]):
            for ref in families[key]:
                j=jobs[ref]
                p=j.get('pipeline')
                kind=p['spec']['target'] if p else (j['report'].get('quality') or {}).get('target')
                if kind in ('min','ts'):
                    kinds.add(kind)
        if len(kinds)==1:
            r['target']=kinds.pop()
        if both and (r['target']=='ts' or 'ircF' in r['stages'] or 'ircR' in r['stages']):
            r['stages']=list(STAGES)
    return limit


def _example():
    """Separate in-memory evidence for the 11-cell acceptance example."""
    jobs={}
    plan={'rows':[]}
    def add(r,stage,user,state,reason,retry=None):
        n=str(10001+len(jobs))
        job=dict(user=user,id=n+'.demo',runKey='demo'+n,name=r['species']+'_'+stage,
                 active=state=='queued',flag={'done':'normal','failed':'error'}.get(state,state),
                 seen=0,retryOf=retry,retriedBy=[],suggested=[stage],
                 _sample={stage:dict(state=state,reason=reason)})
        key=_key(job)
        jobs[key]=job
        if not retry:
            r['links'].setdefault(stage,[]).append(key)
        return {k:job[k] for k in ('user','id','runKey')}
    for i,(name,target) in enumerate((('R','min'),('TS','ts'),('P','min'))):
        row=dict(species=name,conf='01',target=target,stages=list(STAGES if i==1 else STAGES[:3]),
                 links={},picks={})
        plan['rows'].append(row)
        add(row,'opt','Alpha','done','优化已收敛。')
        add(row,'freq','Beta','done','频率表完整，符合计划虚频数。')
        if i==0:
            old=add(row,'sp','Alpha','failed','首次计算异常终止。')
            add(row,'sp','Beta','done','重算正常结束。',old)
        elif i==1:
            add(row,'sp','Beta','done','单点计算正常结束。')
            add(row,'ircF','Alpha','done','已核实正向 IRC 到达端点。')
        else:
            add(row,'sp','Alpha','queued','作业正在排队。')
    families=_families(jobs)
    return dict(project='教学示例',projects=[],plan=plan,revision='',example=True,
                jobs=[_summary(k,j,k) for k,j in jobs.items()],
                **_evaluate(plan,jobs,families,{},True))


def handle(services,op,b):
    if op=='matrixExample':
        return _example()
    db=services.ledger
    project=b.get('project','')
    if op=='matrixCheck':
        return _check(services,project,b.get('key'))
    with db.lock,db.db:
        projects,stored=_projects(db)
        if not project and op=='matrixView' and projects:
            project=projects[0]['name']
        if not any(x['name']==project for x in projects):
            if projects or op!='matrixView':
                raise ValueError('找不到项目，请刷新项目与结果。')
            return dict(project='',projects=[],jobs=[],revision='',plan={'rows':[]},
                        **_evaluate({'rows':[]},{},{},{}))
        jobs=_jobs(services,project)
        if op=='matrixJob':
            if b.get('key') not in jobs:
                raise ValueError('作业已变化，请刷新后再打开。')
            return jobs[b['key']]
        families=_families(jobs)
        saved=stored.get(project,{})
        old=saved.get('plan',{'rows':[]})
        revision=saved.get('revision','')
        skipped=0
        plan=old
        if op in ('matrixSave','matrixPreview','matrixSeed'):
            if op!='matrixPreview' and b.get('revision','')!=revision:
                raise ValueError('计划已在其他窗口更新，请先刷新矩阵。')
            try:
                plan=json.loads(b.get('plan',''))
                _validate(plan)
                if op=='matrixSeed':
                    skipped=_seed(plan,jobs,families,json.loads(b.get('keys','[]')),
                                  b.get('fallback',''),b.get('both')=='1')
                    _validate(plan)
            except (RecursionError,json.JSONDecodeError):
                raise ValueError('请核对矩阵计划格式。') from None
        elif op!='matrixView':
            raise ValueError('未识别的矩阵操作。')
        labels=dict(saved.get('labels',{}))
        keys=_keys(plan)
        if keys-set(jobs)-_keys(old):
            raise ValueError('关联的作业已变化或不属于本项目，请刷新后重试。')
        for k in keys & jobs.keys():
            j=jobs[k]
            labels[k]=j['user']+' · '+j['id']
        shown=labels
        if folder_scope.filtered(db):
            shown={k:v for k,v in labels.items() if k in jobs}
        result=_evaluate(plan,jobs,families,shown)
        if op=='matrixSave':
            if _collisions(plan,families)-_collisions(old,families):
                raise ValueError('同一作业及其重算不能用于多个构象的同一步，请检查已有的关联。')
            for i,r in enumerate(plan['rows']):
                for s,k in r['picks'].items():
                    if result['rows'][i]['cells'][s]['chosen']!=k and not any(
                            (p['picks'].get(s)==k) for p in old['rows']):
                        raise ValueError('只能采用已经核实完成的候选，作业状态可能已变化。')
            revision=secrets.token_hex(12)
            _write(db,_PREFIX+_digest(project),dict(project=project,plan=plan,revision=revision,
                   at=int(time.time()),labels={k:v for k,v in labels.items() if k in keys}))
            for item in projects:
                if item['name']==project:
                    item.update(planned=result['counts']['total'])
        return dict(project=project,projects=projects,revision=revision,plan=plan,skipped=skipped,
                    jobs=[_summary(k,j,families[k][0]) for k,j in jobs.items()],**result)

