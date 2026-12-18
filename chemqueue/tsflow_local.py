"""ChemQueue bridge for the locally installed TSFlow JSON API."""
from datetime import datetime, timezone
import hashlib
import hmac
import http.client
import json
import math
import os
import re
import secrets
import threading
import time
import uuid
import webbrowser

from profiles import local_tool
_ROOT = local_tool('TSFLOW','TSFlow')
_HOST = '127.0.0.1'
_PORT = 8010
_PREFIX = '/api/v1'
_LOCK = threading.Lock()
_LAUNCHER = None
_LOCK = threading.RLock()
_SECRET = secrets.token_bytes(32)
_USED = {}
_EXPIRY = 1200
_TS = 'transition_state_search'
_TYPES = ('single_point', 'geometry_optimization', 'frequency_analysis', _TS)
_STATES = ('queued','running','succeeded','failed','cancelled')
_SYMBOLS = ('H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn '
            'Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce '
            'Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn '
            'Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl '
            'Mc Lv Ts Og').split()
_Z = {s:i for i,s in enumerate(_SYMBOLS,1)}


class _Offline(ValueError):
    pass


class _BeforeWrite(ValueError):
    """The local worker has not received a mutation for this request."""
    not_sent = True


def _configured():
    root = os.environ.get('CHEMQUEUE_OPEN_TSFLOW')
    return bool(root and os.path.isabs(root) and _ROOT.is_dir())


def _http(method, route, data=None, text=False):
    # All routes are hard-coded below, including the host and port. HTTPConnection
    # connects directly and never follows redirects, proxies or network settings.
    if not _configured():
        raise _Offline('请先设置 CHEMQUEUE_OPEN_TSFLOW 指向独立的 TSFlow 安装目录。')
    conn = http.client.HTTPConnection(_HOST,_PORT,timeout=3 if route=='/health' else 18)
    body = None if data is None else json.dumps(data,allow_nan=False).encode('utf-8')
    try:
        conn.request(method,_PREFIX+route,body=body,headers={'Content-Type':'application/json'})
        res=conn.getresponse()
        limit=(48 if route.startswith('/jobs/') else 2)*1024*1024
        raw=res.read(limit+1)
        if len(raw)>limit:
            raise ValueError('TSFlow 响应过大，请到原生页面查看。')
        if res.status >= 300 or res.status < 200:
            detail=''
            try:
                msg=json.loads(raw).get('detail')
                if isinstance(msg,str):
                    detail=msg[:260]
                elif isinstance(msg,list) and msg:
                    detail=str(msg[0].get('msg',''))[:260]
            except (AttributeError,ValueError,TypeError):
                pass
            raise ValueError('TSFlow HTTP %d %s' % (res.status,detail))
        if text:
            result=raw.decode('utf-8-sig')
            if not result.strip() or '\x00' in result or not re.search(r'(?m)^\s*#',result):
                raise ValueError('TSFlow 没有返回有效的 Gaussian 输入。')
            return result
        result=json.loads(raw)
        if not isinstance(result,dict):
            raise ValueError('TSFlow 返回格式异常。')
        return result
    except ConnectionRefusedError:
        raise _Offline('请按 TSFlow 原版安装说明启动本机后端（端口 8010），再点重新连接。') from None
    except (OSError,http.client.HTTPException) as exc:
        if method!='GET':
            raise ValueError('TSFlow 连接中断，操作是否成功尚不明确。请先刷新任务列表，避免重复操作。') from None
        raise ValueError('无法读取本机 TSFlow 服务，请检查服务状态。') from exc
    except (UnicodeError,json.JSONDecodeError):
        raise ValueError('本机 8010 端口没有返回预期的 TSFlow 数据。') from None
    finally:
        conn.close()


def _health():
    h=_http('GET','/health')
    if (h.get('status')!='ok' or type(h.get('worker_enabled')) is not bool or
            type(h.get('calculators_available')) is not int or 'checkpoints_available' not in h):
        raise ValueError('本机端口 8010 不是已识别的 TSFlow 服务。')
    return h


def _catalog():
    items=_http('GET','/models').get('items')
    keys=('name','engine','method','version','available','archived','capabilities','supported_tasks',
          'note','availability_reason')
    if not isinstance(items,list):
        raise ValueError('TSFlow 模型目录不可用。')
    models=[]
    for model in items:
        if not isinstance(model,dict) or not model.get('name'):
            raise ValueError('TSFlow 模型目录格式异常。')
        if model.get('engine') not in ('uma', 'xtb', 'gaussian'):
            raise ValueError('请连接 TSFlow 原版服务。当前模型目录包含未支持的引擎。')
        entry={k:model.get(k) for k in keys}
        entry['available']=model.get('available') is True and not model.get('archived')
        if not isinstance(entry['capabilities'],list):
            entry['capabilities']=[]
        if entry['name']=='xtb-gfn2':
            entry['note']='ChemQueue 仅对中性单重态开放此 xTB 入口。'
        models.append(entry)
    return models


def _status():
    installed=_configured()
    try:
        h=_health()
        return dict(online=True,installed=installed,worker=h['worker_enabled'],models=_catalog(),
                    message='TSFlow 已连接。' if h['worker_enabled'] else '服务已连接，计算工作进程未启用。')
    except ValueError as e:
        return dict(online=False,installed=installed,worker=False,models=[],message=str(e))


def _integer(value,label):
    if not isinstance(value,str) or not re.fullmatch(r'[+-]?[0-9]{1,8}',value.strip()):
        raise ValueError(label+'必须为整数。')
    return int(value)


def _xyz(text,name,charge,spin):
    lines=text.lstrip('\ufeff').strip().splitlines()
    if not lines or len(text)>800000:
        raise ValueError('请提供完整的单帧 XYZ。')
    number=_integer(lines[0],'XYZ 首行原子数')
    if not 1<=number<=2000 or len(lines)!=number+2:
        raise ValueError('XYZ 必须为单帧，包括原子数、注释行和 1 至 2000 个原子。')
    atoms=[]
    electrons=-charge
    for i,line in enumerate(lines[2:],1):
        cols=line.split()
        if len(cols)!=4 or cols[0] not in _Z:
            raise ValueError('XYZ 第 %d 个原子需填写有效元素及三列坐标。'%i)
        try:
            xyz=[float(x) for x in cols[1:]]
        except ValueError:
            raise ValueError('XYZ 坐标格式错误。') from None
        if not all(math.isfinite(x) for x in xyz):
            raise ValueError('XYZ 坐标需要有限数值。')
        electrons+=_Z[cols[0]]
        atoms.append({'symbol':cols[0],'position':xyz})
    if electrons<1 or spin<1 or spin>electrons+1 or (electrons-spin+1)%2:
        raise ValueError('请核对元素、总电荷与自旋多重度，电子数不匹配。')
    return dict(name=name,atoms=atoms,charge=charge,spin=spin,source_format='xyz')


def _plan(body,models):
    calculation=body.get('calculation','')
    if calculation not in _TYPES:
        raise ValueError('请选择支持的 TSFlow 计算类型。')
    model=next((m for m in models if m['name']==body.get('model')),None)
    if not model or not model['available'] or model.get('archived'):
        raise ValueError('所选 TSFlow 模型无法在本机使用。')
    if (calculation not in model['capabilities'] or
            'omol' not in (model.get('supported_tasks') or [])):
        raise ValueError('所选模型不支持此类分子计算。')
    name=body.get('name','').strip() or 'ChemQueue'
    if len(name)>255 or re.search(r'[\x00-\x1f\x7f]',name):
        raise ValueError('请输入不超过 255 个字符的任务名称。')
    charge=_integer(body.get('charge'),'电荷')
    spin=_integer(body.get('spin'),'自旋多重度')
    structure=_xyz(body.get('xyz',''),name,charge,spin)
    symbols=[a['symbol'] for a in structure['atoms']]
    if model['name']=='xtb-gfn2' and (charge!=0 or spin!=1):
        raise ValueError('本机 xTB 仅开放中性单重态。')
    irc_value=body.get('irc','').lower()
    if irc_value not in ('','false','0','1','true'):
        raise ValueError('IRC 选项无效。')
    irc=irc_value in ('true','1')
    if irc and (calculation!=_TS or 'irc' not in model['capabilities']):
        raise ValueError('仅支持 IRC 的过渡态计算可开启 IRC。')
    steps=_integer(body.get('steps') or '100','优化步数')
    try:
        fmax=float(body.get('fmax') or '0.05')
    except ValueError:
        raise ValueError('请输入有效的最大力阈值。') from None
    if not 0<fmax<=(2 if calculation==_TS else 10) or not 1<=steps<=10000:
        raise ValueError('请检查力阈值及最大步数，过渡态阈值上限为 2 eV/Å，最多 10000 步。')
    params=dict(optimization_device='cpu',fmax=fmax,max_steps=steps,hessian_method='finite_difference')
    if calculation in ('frequency_analysis',_TS):
        # The native default is 30. Limit this request to the submitted structure.
        params['frequency_max_atoms']=max(30,len(symbols))
    plan=dict(model_name=model['name'],task_name='omol',calculation=calculation,
              structure=structure,parameters=params)
    if calculation==_TS:
        for key,field,label in [('product','product_structure','产物'),('guess','transition_state_guess','TS 初猜')]:
            try:
                other=_xyz(body.get(key,''),name,charge,spin)
            except ValueError as e:
                raise ValueError(label+' · '+str(e)) from None
            if symbols!=[a['symbol'] for a in other['atoms']]:
                raise ValueError(label+'的元素和原子顺序必须与反应物一致。')
            plan[field]=other
        params.update(irc_follow=irc,sella_refine=True,compute_frequencies=True,
                      saddle_final_refinement_engine='geometric',irc_engine='geometric',
                      sella_cpu_fmax=fmax,sella_max_steps=steps)
    return plan


def _sign(plan,demo,nonce):
    encoded=json.dumps([plan,bool(demo),nonce],sort_keys=True,allow_nan=False).encode()
    return hmac.new(_SECRET,encoded,hashlib.sha256).hexdigest()


def _preview(plan,demo):
    nonce='%s-%s'%(int(time.time()),secrets.token_hex(16))
    source=plan['structure']
    p=plan['parameters']
    warning=''
    if p.get('frequency_max_atoms',0)>30:
        warning='超过 30 个原子，每次全分子数值频率分析约需 %d 次力计算，可能较慢。'%(6*len(source['atoms']))
    return dict(confirm=nonce+'.'+_sign(plan,demo,nonce),atoms=len(source['atoms']),
                model=plan['model_name'],calculation=plan['calculation'],name=source['name'],
                charge=source['charge'],spin=source['spin'],fmax=p['fmax'],steps=p['max_steps'],
                irc=p.get('irc_follow',False),warning=warning)


def _consume(plan,demo,token):
    m=re.fullmatch(r'(\d{1,12}-[0-9a-f]{32})\.([0-9a-f]{64})',token)
    if not m or not hmac.compare_digest(m[2],_sign(plan,demo,m[1])):
        raise _BeforeWrite('任务参数发生变化，请重新预览。')
    issued=int(m[1].split('-')[0])
    now=time.time()
    if not 0<=now-issued<=_EXPIRY:
        raise _BeforeWrite('确认已过期，请重新预览。')
    with _LOCK:
        for old in [key for key,expiry in _USED.items() if expiry<now]:
            del _USED[old]
        if token in _USED:
            raise ValueError('该确认已使用，请查看任务状态。')
        _USED[token]=issued+_EXPIRY


def _id(value):
    try:
        if str(uuid.UUID(value))==value:
            return value
    except (TypeError,AttributeError,ValueError):
        pass
    raise ValueError('TSFlow 任务编号无效。')


def _summary(job):
    request=job.get('request') or {}
    result=job.get('result') or job.get('result_summary') or {}
    progress=job.get('progress') or {}
    job_id=_id(job.get('id'))
    if job.get('status') not in _STATES:
        raise ValueError('TSFlow 任务状态无法识别。')
    return dict(id=job_id,name=(request.get('structure') or {}).get('name') or job_id[:8],
                model=request.get('model_name'),calculation=request.get('calculation'),
                status=job['status'],energy=result.get('energy_ev',result.get('transition_state_energy_ev',
                                                                          progress.get('energy_ev'))),
                converged=result.get('converged'),created=job.get('created_at'),error=job.get('error') or '')


def _detail(job):
    row=_summary(job)
    req=job.get('request') or {}
    res=job.get('result') or {}
    progress=job.get('progress') or {}
    structure=res.get('final_structure') or res.get('transition_state') or res.get('structure')
    source='result'
    if not structure:
        structure=progress.get('current_structure')
        source='progress'
    if not structure:
        structure=req.get('structure') or {}
        source='input'
    atoms=structure.get('atoms') or []
    charge,spin=structure.get('charge'),structure.get('spin')
    lines=[str(len(atoms)), 'TSFlow %s charge=%s spin=%s'%(row['id'],charge,spin)]
    for atom in atoms:
        lines.append(atom['symbol']+' '+' '.join(str(x) for x in atom['position']))
    row.update(xyz='\n'.join(lines)+'\n' if atoms else '',xyzSource=source,
               charge=charge,spin=spin,frequencies=res.get('frequencies_cm1') or [],
               steps=res.get('optimization_steps',res.get('sella_cpu_steps',progress.get('step'))),
               imaginary=res.get('imaginary_frequencies_cm1') or [],irc=res.get('irc_validation_passed'),
               ircPerformed=bool(res.get('irc_performed')),ircError=res.get('irc_error') or '',
               barrier=res.get('forward_barrier_ev'),validated=res.get('barrier_is_validated'),
               outcome=res.get('scientific_outcome') or '',maxForce=res.get('max_force_ev_per_a',
                      res.get('transition_state_max_force_ev_per_a',progress.get('max_force_ev_per_a'))),
               warnings=res.get('warnings') or [],stage=progress.get('stage') or '')
    return row


_DEMO_MODELS=[
    dict(name=name, method=method, engine=engine, available=True, archived=False,
         capabilities=list(_TYPES)+['irc'], supported_tasks=['omol'], availability_reason=None,
         note='离线演示，不含模型权重。')
    for name,method,engine in (('uma-s-1p2p1','UMA-S-1.2.1','uma'),
                               ('xtb-gfn2','GFN2-xTB','xtb'))]
_WATER='3\nwater\nO 0 0 0\nH 0.9572 0 0\nH -0.239 0.927 0\n'
_EXAMPLE_ID='9f201dea-001b-49b2-9b40-ddef21ae2023'
_SAMPLE=_xyz(_WATER,'water',0,1)
_DEMO={_EXAMPLE_ID:dict(id=_EXAMPLE_ID,status='succeeded',created_at=datetime.now(timezone.utc).isoformat(),
                     request=dict(model_name=_DEMO_MODELS[0]['name'],calculation='single_point',structure=_SAMPLE),
                     result=dict(energy_ev=-2079.123,final_structure=_SAMPLE,optimization_steps=0))}


def _simulated(op,job_id):
    with _LOCK:
        job=_DEMO.get(job_id)
        if not job:
            raise ValueError('模拟任务不存在。')
        if op=='tsDetail':
            return _detail(job)
        if op=='tsCancel':
            if job['status'] not in ('queued','running'):
                raise _BeforeWrite('只能取消排队中或运行中的任务。')
            job['status']='cancelled'
            return dict(id=job_id,status='cancelled')
        if job['status']!='succeeded':
            raise ValueError('尚无可导出的 Gaussian 输入。')
        return dict(name='water.gjf',content='%chk=water.chk\n%nprocshared=8\n%mem=8GB\n'
                    '#p B3LYP/6-31G(d) Opt Freq\n\nSimulated water\n\n0 1\n'+
                    '\n'.join(_WATER.splitlines()[2:])+'\n\n')


def handle(op,body,demo=False):
    if not isinstance(body,dict) or not all(isinstance(x,str) for x in body.values()):
        raise ValueError('TSFlow 参数格式错误。')
    if op in ('tsStatus','tsOpen'):
        if demo:
            return dict(installed=True,online=True,models=_DEMO_MODELS,worker=True,
                        message='离线演示，不会启动真实程序。')
        state=_status()
        if op=='tsOpen':
            if not state['online']:
                raise ValueError(state['message'])
            if not webbrowser.open('http://127.0.0.1:8010/docs'):
                raise ValueError('无法打开 TSFlow 原版接口文档。')
        return state
    if op in ('tsPrepare','tsSubmit'):
        try:
            if not demo and not _health()['worker_enabled']:
                raise ValueError('TSFlow 工作进程未启用，未提交任务。')
            plan=_plan(body,_DEMO_MODELS if demo else _catalog())
        except ValueError as exc:
            raise _BeforeWrite(str(exc)) from exc
        if op=='tsPrepare':
            return _preview(plan,demo)
        _consume(plan,demo,body.get('confirm',''))
        if demo:
            key=str(uuid.uuid4())
            with _LOCK:
                _DEMO[key]=dict(id=key,status='queued',request=plan,created_at=datetime.now(timezone.utc).isoformat())
            return dict(id=key,status='queued')
        result=_http('POST','/jobs',plan)
        return dict(id=_id(result.get('id')),status=result.get('status'))
    if op=='tsJobs':
        offset=_integer(body.get('offset','0'),'分页起点')
        if offset<0:
            raise ValueError('分页起点不应为负。')
        if demo:
            with _LOCK:
                items=list(reversed(list(_DEMO.values())))
                return dict(items=[_summary(x) for x in items[offset:offset+20]],total=len(items))
        _health()
        _catalog()
        response=_http('GET','/jobs/summaries?limit=20&offset=%d'%offset)
        return dict(items=[_summary(x) for x in response['items']],total=response['total'])
    if op not in ('tsDetail','tsGaussian','tsCancel'):
        raise ValueError('不支持此 TSFlow 操作。')
    try:
        job_id=_id(body.get('id'))
        if op=='tsCancel' and body.get('confirm')!=job_id:
            raise ValueError('请确认要取消的 TSFlow 任务。')
        if demo:
            return _simulated(op,job_id)
        _health()
        _catalog()
        route='/jobs/'+job_id
        if op != 'tsGaussian':
            job = _http('GET',route)
            if job.get('id')!=job_id:
                raise ValueError('TSFlow 返回的任务编号与请求不符。')
    except ValueError as exc:
        if op=='tsCancel':
            raise _BeforeWrite(str(exc)) from exc
        raise
    if op=='tsGaussian':
        return dict(name='tsflow_'+job_id[:8]+'.gjf',content=_http('GET',route+'/gaussian',text=True))
    if op=='tsDetail':
        return _detail(job)
    if job.get('status') not in ('queued','running'):
        raise _BeforeWrite('只能取消排队中或运行中的任务。')
    response=_http('DELETE',route)
    if response.get('id')!=job_id or response.get('status')!='cancelled':
        raise ValueError('TSFlow 未确认取消，请刷新任务列表。')
    return dict(id=job_id,status='cancelled')
