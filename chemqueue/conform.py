"""Conformer decisions affect in-memory ensembles only. No remote writes."""
import copy
from functools import lru_cache
import hashlib
import math
import re
import threading

from chem import _ELEMENTS
import competition
import energy
import energy_math as em

_LIMIT=20
_SLOTS=('R','A','B','C','PA','PB','PC')
_SHA=re.compile('[a-f0-9]{64}')
_LOCK=threading.Lock()
_ACTIONS={'left':'保留左侧','right':'保留右侧','keep':'均为独立构象','later':'暂缓'}
_WHY={'repeat':'相同日志','geometry':'人工确认重复几何','retry':'同一结构重复计算',
      'independent':'独立构象','later':'待核对'}
_KCAL=em._UNITS['kcal/mol']


def _require(condition,message='构象记录不完整，请重新载入。'):
    if not condition:
        raise ValueError(message)


def _example():
    from sample_data import butane
    angles=(180,63,120,-110)
    result=[]
    for i,(slot,label,k,offset) in enumerate((
            ('R','R · anti',0,0),('R','R · anti 再优化',0,.01),('R','R · gauche',1,.68),
            ('A','TS A · 01',2,12),('A','TS A · 02',2,12.02),('B','TS B · 01',3,12.25))):
        atoms=butane(angles[k])
        if i in (1,4):
            # Rotate, translate, and permute equivalent labels in the input.
            atoms=[[s,2-y,x-1,z+.5] for s,x,y,z in atoms]
            atoms[4],atoms[6]=atoms[6],atoms[4]
        digest=hashlib.sha256(('CQ-idealized-butane-v1-%d'%i).encode()).hexdigest()
        saddle=slot!='R'
        src=dict(name=label,program='Gaussian',origin='教学示例',composition='C4H10',energyKind='SCF',
                 charge=0,multiplicity=1,method='B3LYP',basis='6-31G(d)',dispersion='无',solvent='气相',
                 temperature=298.15,pressure=1.,thermal='RRHO',standard='atm',fingerprint=digest,
                 energy=-158+offset/_KCAL,gibbs=-157.94+offset/_KCAL,enthalpy=-157.92+offset/_KCAL,
                 freqOK=True,imaginary=[-305.] if saddle else [],warnings=[],issue='')
        result.append(dict(name=label,atoms=atoms,sha256=digest,source=src,charge=0,multiplicity=1,
                           role='ts' if saddle else 'min',slot=slot,deg=1,
                           notes=['教学示例。结构、能量和虚频均为模拟值，驻点角色仅供练习。']))
    return result


def _coords(item):
    atoms=item.get('atoms')
    _require(isinstance(atoms,list) and 1<=len(atoms)<=512,'需要含 1 至 512 个原子的完整结构。')
    result=[]
    for row in atoms:
        _require(isinstance(row,list) and len(row)==4 and row[0] in _ELEMENTS[1:]
                 and all(em._number(x,-1e5,1e5) for x in row[1:]),'请核对元素及三维坐标。')
        result.append(tuple(row))
    return tuple(result)


@lru_cache(maxsize=192)
def _fit(a,b,threshold):
    from conform_fit import compare, _rotations
    fit=compare(list(map(list,a)),list(map(list,b)),threshold)
    if fit['status']!='review' or fit['order'] or [r[0] for r in a]!=[r[0] for r in b]:
        return fit
    # An index overlay is a visual aid only. It cannot establish correspondence
    # or qualify two different files as candidates when connectivity is unknown.
    core=[i for i,r in enumerate(a) if r[0]!='H']
    hs=[i for i,r in enumerate(a) if r[0]=='H']
    if not core:
        return fit
    if a==b:
        aligned=list(map(list,a))
        rmsd=maximum=0.
        hydrogen=0. if hs else None
    else:
        try:
            import numpy as np
        except ImportError:
            return fit
        left,right=[np.asarray([r[1:] for r in rows],dtype=float) for rows in (a,b)]
        origin=left[core].mean(axis=0)
        source=right-right[core].mean(axis=0)
        target=left-origin
        try:
            indices=core if np.linalg.matrix_rank(target[core])>=2 else list(range(len(a)))
            rotation=_rotations(source[None,indices,:],target[indices])[0][0]
        except np.linalg.LinAlgError:
            return fit
        moved=source@rotation+origin
        dist=np.linalg.norm(moved-left,axis=1)
        aligned=[[r[0],*row] for r,row in zip(a,moved.tolist())]
        rmsd=float(np.sqrt(np.mean(dist[core]**2)))
        maximum=float(dist[core].max())
        hydrogen=float(dist[hs].max()) if hs else None
    return dict(fit,reason=fit['reason']+' 仅按原编号预览，未验证原子对应。',provisional=True,
                order=list(range(1,len(a)+1)),aligned=aligned,rmsd=rmsd,max=maximum,hydrogen=hydrogen)


def _source_match(x,y):
    for field in ('charge','multiplicity'):
        a,b=x.get(field),y.get(field)
        if a is not None and b is not None and a!=b:
            return '电荷或多重度不同'
    if {x['role'],y['role']}=={'min','ts'}:
        return '驻点类型不同'
    a,b=x['src'],y['src']
    if bool(a)!=bool(b):
        return '只有一侧有计算来源'
    if not a:
        return ''
    if a.get('issue') or b.get('issue'):
        return '计算来源有未解决的异常'
    if (a.get('charge'),a.get('multiplicity'))!=(b.get('charge'),b.get('multiplicity')):
        return '电荷或多重度不一致'
    if em._level(a)!=em._level(b):
        return '电子结构计算条件不一致'
    for field in ('temperature','pressure','standard','thermal'):
        if a.get(field)!=b.get(field):
            return '热化学条件不一致'
    return ''


def _pair(items,i,j,threshold,detail=False):
    x,y=items[i],items[j]
    why='不同反应位置' if x['slot']!=y['slot'] else _source_match(x,y)
    result=dict(a=i,b=j,rmsd=None,max=None,hydrogen=None,mirror=None,de=None,dg=None,same=False)
    if why and not detail:
        return dict(result,status='incompatible',reason=why)
    fit=_fit(x['geometry'],y['geometry'],threshold)
    for k in ('status','reason','rmsd','max','hydrogen','mirror'):
        result[k]=fit.get(k)
    result['provisional']=bool(fit.get('provisional'))
    if detail:
        for k in ('order','aligned','dihedrals'):
            result[k]=fit.get(k) or []
    if why:
        return dict(result,status='incompatible',reason=why)
    if fit['status']=='incompatible':
        return result
    a,b=x['src'],y['src']
    if a and b and all(em._level(a)) and a.get('charge') is not None and a.get('multiplicity'):
        if all(em._number(s.get('energy')) for s in (a,b)):
            result['de']=(b['energy']-a['energy'])*_KCAL
        if all(s.get('freqOK') and em._number(s.get('gibbs')) and em._thermal_key(s,'native')[0] for s in (a,b)):
            result['dg']=(b['gibbs']-a['gibbs'])*_KCAL
    if x['sha256']==y['sha256'] and x['geometry']==y['geometry']:
        result['same']=True
        reason=('两组配对共用同一阶段原件，请核对单点能后选择代表，不能重复计权。'
                if a and a.get('pair') and a.get('fingerprint')!=b.get('fingerprint')
                else '原始文件 SHA-256 一致，不能重复计权。')
        result.update(status='candidate',provisional=False,reason=reason)
    return result


def _clusters(pairs):
    """Complete-link candidate clusters. No transitive deduplication."""
    edges={key:p for key,p in pairs.items() if p['status']=='candidate'}
    groups=[]
    for i,j in sorted(edges,key=lambda k:(edges[k]['rmsd'] or 0,k)):
        left=next((g for g in groups if i in g),{i})
        right=next((g for g in groups if j in g),{j})
        if left==right or not all(tuple(sorted((x,y))) in edges for x in left for y in right):
            continue
        groups=[g for g in groups if g!=left and g!=right]
        groups.append(left|right)
    return sorted(sorted(g) for g in groups)


def _decide(items,pairs,actions):
    _require(isinstance(actions,list) and len(actions)<=190)
    seen=set()
    keep=set()
    out={}
    for d in actions:
        i,j,act=d['a'],d['b'],d['action']
        _require(type(i) is int and type(j) is int and (i,j) in pairs and
                 (i,j) not in seen and act in _ACTIONS,'选择已失效，请重新核对。')
        seen.add((i,j))
        if act not in ('left','right'):
            continue
        p=pairs[i,j]
        _require(p['status']=='candidate','只有同组内已通过结构检查的候选对可排除。')
        _require(d.get('why') in (('repeat',) if p['same'] else ('geometry','retry')),'请核对排除依据。')
        chosen,skip=(i,j) if act=='left' else (j,i)
        _require(skip not in out and skip not in keep and chosen not in out,'代表构象不能同时被排除，请先撤销冲突选择。')
        keep.add(chosen)
        out[skip]=chosen
    for d in actions:
        if d['action'] in ('keep','later'):
            _require(d['a'] not in out and d['b'] not in out,'该结构已有保留或暂缓选择，请先撤销。')
    return out


def _new_plan(items,exclude):
    def state(slot):
        members=[dict(id=x['id'],deg=x['deg']) for i,x in enumerate(items) if x['slot']==slot and i not in exclude]
        return dict(name='TS '+slot if len(slot)==1 and slot!='R' else slot,kind='ts' if slot in ('A','B','C') else 'min',
                    parts=[dict(count=1,members=members)] if members else [])
    slots={x['slot'] for x in items}
    channels=[]
    for k in 'ABC':
        if k in slots or 'P'+k in slots or (slots=={'R'} and k=='A'):
            channels.append(dict(name='通道 '+k,steps=[state('R'),state(k),state('P'+k)]))
    ref=next(([ci,si] for ci,c in enumerate(channels) for si,s in enumerate(c['steps']) if s['parts']),[0,0])
    return dict(title='构象筛选后的反应路径',unit='kcal/mol',standard='native',reference=ref,
                channels=channels,temperatures=[])


def _linked(plan,position,items,exclude):
    # Change only this ensemble and exact reuses of it across channels.
    result=copy.deepcopy(plan)
    ci,si,pi=position
    target=result['channels'][ci]['steps'][si]['parts'][pi]
    ids=[x['id'] for x in items]
    _require([m['id'] for m in target['members']]==ids,'原组分已经改变，请重新打开。')
    key={m['id']:m.get('deg',1) for m in target['members']}
    for path in result['channels']:
        for step in path['steps']:
            for part in step['parts']:
                if {m['id']:m.get('deg',1) for m in part['members']}==key:
                    part['members']=[dict(id=x['id'],deg=x['deg']) for i,x in enumerate(items) if i not in exclude]
    return result


def _stats(plan,checked,items,confirmed,ti,position=None):
    energy._workload(checked,plan)
    if 'qh' in plan:
        settings=plan['qh'].setdefault('competition',{})
        settings['confirmed']=confirmed
    calc=em.evaluate(checked,plan)
    if ti>=0:
        _require(ti<len(calc['scan']),'所选温度不可用。')
        result=calc['scan'][ti]
        branching=dict(rows=[],issue='扫描温度点仅比较构象权重。')
    else:
        result=calc
        if 'qh' in calc:
            branching=calc['qh']['competition']
        else:
            cfg=dict(confirmed=confirmed,degeneracies=[1]*len(plan['channels']))
            branching=competition.analyze(checked,dict(plan,qh=dict(competition=cfg)),calc,calc)
    ids={x['id'] for x in items}
    weights={}
    levels=[]
    for ci,channel in enumerate(result['channels']):
        for si,step in enumerate(channel['steps']):
            for pi,part in enumerate(step['parts']):
                if position is not None and position!=[ci,si,pi]:
                    continue
                for m in part['members']:
                    if m['id'] in ids:
                        weights.setdefault(m['id'],m['weight'])
            if step['parts']:
                levels.append(dict(ci=ci,si=si,name=step['name'],g=step['gibbs'],delta=step['deltaG'],
                                   e=step['deltaE'],barrier=step['forwardG'],issues=step['issues'][:3]))
    return dict(levels=levels,weights=[weights.get(x['id']) for x in items],
                shares=[r['shareAfter'] for r in branching['rows']],block=branching['issue'],
                temperature=result.get('temperature'))


def _evidence(items,actions,pairs,excluded,threshold,stats,unit,confirmed,linked=None):
    # This record can travel with a plan. Include no filenames or coordinates.
    rows=[]
    for i,x in enumerate(items):
        rows.append(dict(sha=x['sha256'],slot=x['slot'],deg=x['deg'],rep=excluded.get(i,i),
                         originalDeg=linked[i].get('deg',1) if linked else x['deg'],
                         before=stats[0]['weights'][i] if stats else None,after=stats[1]['weights'][i] if stats else None))
    selected=[]
    for event in actions:
        i,j,act=event['a'],event['b'],event['action']
        pair=pairs[i,j]
        selected.append(dict(a=i,b=j,action=act,why=act if act=='later' else 'independent' if act=='keep' else event['why'],
                             rmsd=pair.get('rmsd'),maximum=pair.get('max')))
    return dict(format='ChemQueue.conform.1',threshold=threshold,items=rows,choices=selected,
                simulated=any(x['src'] and x['src'].get('origin')=='教学示例' for x in items),
                branchConfirmed=confirmed,unit=unit,
                comparison=[dict(shares=x['shares'],temperature=x['temperature'],
                     levels=[{k:v[k] for k in ('ci','si','delta','g','barrier')} for v in x['levels']]) for x in stats])


def _check(data,detail):
    payload=data['items']
    _require(isinstance(payload,list) and 1<=len(payload)<=_LIMIT,'一次可核对 1 至 20 份结构。')
    threshold=data.get('threshold',.2)
    _require(em._number(threshold,.01,.5),'重原子 RMSD 阈值应为 0.01 至 0.50 Å。')
    base=data.get('base')
    manual=data.get('standard','')
    _require(manual in ('','atm','M'))
    sources=copy.deepcopy(base['sources']) if base else {}
    if base:
        pos=base['position']
        _require(len(pos)==3 and all(type(n) is int and n>=0 for n in pos))
        step=base['plan']['channels'][pos[0]]['steps'][pos[1]]
        linked=step['parts'][pos[2]]['members']
        _require(len(linked)==len(payload),'当前组分与所选构象数量不一致。')
    items=[]
    for i,entry in enumerate(payload):
        item=entry.copy()
        digest=item['sha256']
        _require(_SHA.fullmatch(digest) and item['role'] in ('min','ts','unknown'))
        _require(type(item['deg']) is int and 1<=item['deg']<=100000,'构象简并度应为 1 至 100000 的整数。')
        if base:
            key=linked[i]['id']
            src=sources[key]
            pair=src.get('pair')
            allowed=[pair[k]['sha256'] for k in ('freq','opt')] if pair else [src.get('fingerprint')]
            _require(digest in allowed,'所选日志与能垒方案的来源指纹不一致。')
            item['slot']='组分'
        else:
            key='cf'+str(i+1)
            src=copy.deepcopy(item.get('source'))
            _require(item['slot'] in _SLOTS)
            if src:
                _require(src.get('fingerprint')==digest,'计算来源与所选结构不符。')
                sources[key]=src
        if src and manual and not (src.get('standard') or src.get('manual',{}).get('standard')):
            src.setdefault('manual',{})['standard']=manual
        item.update(id=key,geometry=_coords(entry))
        items.append(item)
    checked=energy._checked(sources)
    for x in items:
        x['src']=checked.get(x['id'])
    if detail is not None:
        i,j=detail
        _require(type(i) is type(j) is int and 0<=i<j<len(items))
        return _pair(items,i,j,threshold,True)
    pairs={}
    for i,x in enumerate(items):
        for j in range(i+1,len(items)):
            if x['slot']==items[j]['slot']:
                pairs[i,j]=_pair(items,i,j,threshold)
    actions=data.get('actions',[])
    excluded=_decide(items,pairs,actions)
    confirmed=data.get('confirmed') is True
    stats=[]
    issue=''
    final=None
    unit='kcal/mol'
    independent={(a['a'],a['b']) for a in actions if a['action']=='keep'}
    pending=[p for ij,p in pairs.items() if excluded.keys().isdisjoint(ij)
             and (p['status']=='incompatible' or p['status']=='review' and ij not in independent)]
    if any(not x['src'] for x in items):
        issue='含仅有坐标的结构，仅做几何核对。计算权重前请移除这些结构或改用完整日志。'
    elif pending:
        p=pending[0]
        hint='请分开处理或核对来源条件。' if p['status']=='incompatible' else '确认可作为同一物种的独立构象统计后，点击「均独立」。'
        issue=f"有 {len(pending)} 对需核对，暂停统计。K{p['a']+1:02d} 与 K{p['b']+1:02d} · {p['reason']} {hint}"
    else:
        if base:
            plans=[copy.deepcopy(base['plan']),_linked(base['plan'],pos,items,excluded)]
        else:
            plans=[_new_plan(items,out) for out in ({},excluded)]
        unit=plans[0]['unit']
        ti=base.get('ti',-1) if base else -1
        _require(type(ti) is int and -1<=ti<=30)
        original=energy._checked(copy.deepcopy(base['sources'])) if base and manual else checked
        stats=[_stats(plan,table,items,confirmed,ti,pos if base else None)
               for plan,table in zip(plans,(original,checked))]
        live=[x for i,x in enumerate(items) if i not in excluded]
        # Even if one member used the opt geometry and another used the freq
        # geometry, a shared frequency or single point cannot add weight.
        originals=[]
        for x in live:
            hashes={x['sha256']}
            if x['src'].get('pair'):
                hashes.update(x['src']['pair'][k]['sha256'] for k in ('freq','sp'))
            originals.extend((x['slot'],sha) for sha in hashes)
        if len(set(originals))!=len(originals):
            issue='同一组分含重复原件，请先核实代表构象。重复文件不作为简并度。'
        elif any(x['role'] in ('min','ts') and x['role']!=('ts' if x['slot'] in ('A','B','C') else 'min')
                 for x in live if not base):
            issue='部分驻点类型与指定位置不同，请核对虚频和角色。'
        else:
            used={m['id'] for ch in plans[1]['channels'] for st in ch['steps'] for p in st['parts'] for m in p['members']}
            final=dict(plan=plans[1],sources={k:v for k,v in sources.items() if k in used})
    record=_evidence(items,actions,pairs,excluded,threshold,stats,unit,confirmed,linked if base else None)
    if final:
        previous=final['plan'].get('conformerReviews',[])
        _require(isinstance(previous,list) and len(previous)<32,'此前已记录 32 组筛选，请另存后新建方案。')
        final['plan']['conformerReviews']=previous+[record]
    return dict(pairs=list(pairs.values()),clusters=_clusters(pairs),excluded=excluded,record=record,stats=stats,unit=unit,
                issue=issue,final=final)


def handle(s,op,b):
    if op in ('cfUpload','cfArchive'):
        import conform_input
        return conform_input.handle(s,op,b)
    if op=='cfExample':
        return _example()
    data=energy._object(b,'data')
    if not _LOCK.acquire(False):
        raise ValueError('另一项构象核对正在进行，请稍候重试。')
    try:
        return _check(data,data['detail'] if op=='cfPair' else None)
    except (KeyError,TypeError,AttributeError,IndexError,RecursionError,OverflowError):
        raise ValueError('构象或计算来源无效，请重新载入。') from None
    finally:
        _LOCK.release()


def evidence_tables(plan,selected,names):
    """Validate historical, user-supplied decisions before writing a shareable report."""
    groups=plan.get('conformerReviews',[])
    _require(isinstance(groups,list) and len(groups)<=32,'构象记录格式无效。')
    if not groups:
        return []
    by_hash={}
    for key,src in selected.items():
        for digest in [src.get('fingerprint')]+[src.get('pair',{}).get(k,{}).get('sha256') for k in ('freq','opt')]:
            if digest:
                by_hash.setdefault(digest,[]).append(names[key])
    tables=[]
    def num(n):
        _require(n is None or em._number(n))
        return n
    def table(title,cols,values):
        if values:
            tables.append(dict(title=title,columns=cols,rows=values))
    for index,g in enumerate(groups,1):
        _require(g['format']=='ChemQueue.conform.1' and em._number(g['threshold'],.01,.5))
        items=g['items']
        _require(isinstance(items,list) and 1<=len(items)<=_LIMIT and len(g['choices'])<=190)
        def code(i):
            _require(type(i) is int and 0<=i<len(items))
            return f'K{index:02d}.{i+1:02d}'
        ensemble=[]
        link=False
        for i,it in enumerate(items):
            digest=it['sha']
            _require(isinstance(digest,str) and _SHA.fullmatch(digest) and em._integer(it['deg'],1,100000))
            _require(it['slot'] in (*_SLOTS,'组分'))
            ref='、'.join(by_hash.get(digest,[]))
            link=link or bool(ref)
            old_deg=it.get('originalDeg',it['deg'])
            _require(old_deg is None or em._integer(old_deg,1,100000))
            ensemble.append([code(i),it['slot'],ref or '未引用',old_deg,int(it['deg']),code(it['rep']),
                             num(it['before']),num(it['after']),digest])
        if not link:
            continue
        choices=[]
        for d in g['choices']:
            choices.append([code(d['a']),code(d['b']),_ACTIONS[d['action']],_WHY[d['why']],
                            num(d['rmsd']),num(d['maximum']),g['threshold']])
        table('构象筛选记录 '+str(index)+' · 选择时的权重（0–1）',
              ['构象','位置','现图来源','原简并度','现简并度','保留代表','筛选前','筛选后','输入 SHA-256'],ensemble)
        table('构象叠合与人工选择 '+str(index)+'（Å）',
              ['左侧','右侧','选择','依据','重原子 RMSD','最大位移','阈值'],choices)
        stats=g.get('comparison',[])
        _require(isinstance(stats,list) and len(stats)==2 and g['unit'] in em._UNITS)
        old,new=stats
        _require(len(old['levels'])==len(new['levels'])<=1024)
        changes=[]
        for pre,post in zip(old['levels'],new['levels']):
            ci,si=pre['ci'],pre['si']
            _require(type(ci) is type(si) is int and 0<=ci<=99 and 0<=si<=999 and (ci,si)==(post['ci'],post['si']))
            changes.append([f'C{ci+1:02d}.{si+1:02d}',num(pre['g']),num(post['g']),num(pre['delta']),
                            num(post['delta']),num(pre['barrier']),num(post['barrier'])])
        table(f"构象选择时的能级 {index}（相对值用 {g['unit']}）",
              ['通道.步骤','原 G / Eh','现 G / Eh','原 ΔG','现 ΔG','原 ΔG‡','现 ΔG‡'],changes)
        n=len(old['shares'])
        if g.get('branchConfirmed') is True and n and n==len(new['shares']):
            _require(n<=12)
            table(f'构象选择时的首步分支 {index}（0–1）',['通道','筛选前','筛选后'],
                  [[f'C{i+1:02d}',num(old['shares'][i]),num(new['shares'][i])] for i in range(n)])
    return tables


