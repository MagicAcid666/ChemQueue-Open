"""Slurm adapter for the remote worker. No third-party modules."""
import os
import re
import time

# Explicit, unpadded fields avoid width truncation. Reject malformed replies
# wholesale: a partial queue must never be treated as evidence of departure.
_SLURM_SEP = '\x1f'
_SLURM_FIELDS = ('%i','%u','%T','%V','%S','%M','%C','%P','%N','%r','%j','%Z','%E')
_SLURM_NODES = ('%N','%T','%C','%c','%m','%e','%O','%a')
_SLURM_ID = re.compile(r'^[0-9]{1,20}(?:[_+][0-9]{1,20})?\Z')
_SLURM_DONE = ('COMPLETED','FAILED','CANCELLED','TIMEOUT','DEADLINE','NODE_FAIL',
               'OUT_OF_MEMORY','BOOT_FAIL','PREEMPTED','REVOKED','SPECIAL_EXIT')
_SLURM_STATES = dict((s,'completed') for s in _SLURM_DONE)
_SLURM_STATES.update(RUNNING='running',RESIZING='running',SIGNALING='running',
    COMPLETING='exiting',STAGE_OUT='exiting',PENDING='queued',CONFIGURING='queued',
    REQUEUED='queued',REQUEUE_FED='queued',REQUEUE_HOLD='held',SUSPENDED='held',
    STOPPED='held')


def _slurm_rows(text, count, separator=_SLURM_SEP):
    if len(text)>16*1024*1024:
        raise ValueError('Slurm response is too large')
    for line in text.split('\n'):
        if not line:
            continue
        parts = line.split(separator)
        if (len(parts)!=count or any(re.search(u'[\x00-\x1f\x7f\ufffd]', x) for x in parts)):
            raise ValueError('Invalid Slurm field layout')
        yield parts


def _slurm_date(value):
    # Slurm times are in the timezone of the login host. The worker pins
    # SLURM_TIME_FORMAT in run_cmd. An unknown time is not a zero timestamp.
    if re.match(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\Z', value):
        try:
            return int(time.mktime(time.strptime(value,'%Y-%m-%dT%H:%M:%S')))
        except (ValueError, OverflowError, OSError):
            pass
    return None


def _slurm_elapsed(value):
    match = re.match(r'^(?:([0-9]{1,5})-)?(?:([0-9]{1,6}):)?([0-5]?[0-9]):([0-5][0-9])\Z', value)
    if not match:
        return ''
    d,h,m,s = [int(x or 0) for x in match.groups()]
    return '%02d:%02d:%02d' % (d*24+h, m, s)


def _slurm_user(user):
    if not user or user.startswith('-') or re.search(r'[\s,\x00-\x1f\x7f]',user):
        raise ValueError('Invalid Slurm username')
    return user


def _slurm_run(argv):
    code, out, err = run_cmd(argv)
    if code and '--local' in argv and '--local' in err and re.search(
            r'unknown option|unrecognized option|invalid option', err, re.I):
        # Older releases predating federations do not implement --local.
        code, out, err = run_cmd([a for a in argv if a!='--local'])
    if code or re.search(r'(?im)^\s*(?:squeue|sinfo|sacct|slurm)\s*:\s*(?:error|fatal):',err):
        raise ValueError(argv[0]+' failed. Check permissions and the Slurm login environment.')
    return out


def slurm_jobs(user):
    output = _slurm_run(['squeue','--local','--all','--noheader','--array','--states=all',
                        '--user='+_slurm_user(user),'--format='+_SLURM_SEP.join(_SLURM_FIELDS)])
    result, seen = [], set()
    for row in _slurm_rows(output,len(_SLURM_FIELDS)):
        key,owner,raw,submit,start,elapsed,cpus,queue,nodes,reason,name,folder,deps = row
        if (owner!=user or not _SLURM_ID.match(key) or key in seen or
                not re.match(r'^[A-Z][A-Z_0-9]*\Z',raw)):
            raise ValueError('Unexpected Slurm owner, identifier or state')
        seen.add(key)
        state = _SLURM_STATES.get(raw,'other')
        hold = ''
        if raw=='PENDING' and reason in ('JobHeldUser','JobHeldAdmin'):
            state = 'held'
            hold = 'u' if reason=='JobHeldUser' else 's'
        # %S and %e for pending jobs are predictions, not observed times.
        started = _slurm_date(start) if (state in ('running','exiting','completed')
                                           or raw in ('SUSPENDED','STOPPED')) else None
        queued = _slurm_date(submit)
        if (not folder.startswith('/') or folder!=folder.strip() or
                _pbs_absolute(folder)!=folder.rstrip('/')):
            folder = ''
        if deps.lower() in ('(null)','null','n/a','none'):
            deps = ''
        if nodes.lower() in ('(null)','n/a','none'):
            nodes = ''
        # %m can be a per-node, per-core or per-GPU minimum. Do not present it
        # as the entire job's actual usage or requested total.
        result.append(dict(id=key,user=user,name=name,queue=queue,rawState=raw,state=state,
            scheduler='slurm',submitted=submit if queued else '',submittedAt=queued,
            queuedAt=queued,eligibleAt=None,started=started,finishedAt=None,
            exitStatus=None,runCount=None,elapsed=_slurm_elapsed(elapsed),cpuTime='',
            cores=_pbs_count(cpus),memory=None,requestedMemory=None,node=nodes,
            holdTypes=hold,reason=reason,dependencies=deps,group='',index='',
            workdir=folder,stdout='',stderr=''))
    return result


def _slurm_count(value):
    return int(value) if re.match(r'^[0-9]{1,10}\Z',value) and int(value)<4294967294 else None


def _slurm_node(row):
    name,raw,cpus,total,ram,free_ram,load,availability = row
    if not re.match(r'^[A-Za-z0-9_.-]+\Z',name):
        raise ValueError('Invalid Slurm node name')
    state = raw.lower()
    total = _slurm_count(total)
    counts = [_slurm_count(c) for c in cpus.split('/')]
    known = (total and len(counts)==4 and None not in counts and counts[3]==total
             and sum(counts[:3])==total)
    status,used,free = 'unknown',None,None
    if state in ('down','drained','draining','fail','failing','maint','maintenance','drain',
                 'power_down','powered_down','invalid','inval') or state.endswith('*'):
        status,free = 'down',0
    elif state in ('reserved','resv','allocated','alloc','completing','planned'):
        status,free = 'busy',0
        if known:
            used = counts[0]
    elif known and state in ('idle','mixed','mix'):
        used,free = counts[:2]
        status = 'idle' if free==total else ('partial' if free else 'busy')
    # %e is an OS reading, not Slurm's allocatable memory. Leave physical
    # unknown so that the PBS capacity estimator never promises an allocation.
    memory, available = _slurm_count(ram), _slurm_count(free_ram)
    return dict(name=name,state=state,status=status,total=total or None,used=used,free=free,
                load=float(load) if re.match(r'^[0-9]{1,8}(?:\.[0-9]{1,8})?\Z',load) else None,
                memFree=available,memTotal=memory or None,physical=None)


def slurm_nodes():
    output = _slurm_run(['sinfo','--local','--noheader','--Node','--exact',
                         '--format='+_SLURM_SEP.join(_SLURM_NODES)])
    nodes,available = {},set()
    for row in _slurm_rows(output,len(_SLURM_NODES)):
        current = _slurm_node(row)
        key = current['name']
        if row[-1].lower()=='up':
            available.add(key)
        # A node can be listed once per partition. Never add the CPU counts.
        if key in nodes and nodes[key]!=current:
            current.update(state='inconsistent',status='unknown',free=None,used=None,
                           memFree=None,memTotal=None,load=None)
        nodes[key] = current
    for key in set(nodes)-available:
        nodes[key].update(status='down',state='partition unavailable',free=0,used=None)
    return [nodes[k] for k in sorted(nodes)]


def _slurm_accounting(user, previous):
    # Optional, one batched lookup for newly departed jobs. Step records and
    # recycled job IDs must not supply the final time of another calculation.
    requested = dict((j['id'],j) for j in previous if j.get('active',True) and
        _SLURM_ID.match(j.get('id','')) and j.get('submittedAt') and not j.get('finishedAt'))
    if not requested:
        return {}
    output = _slurm_run(['sacct','--local','-n','-P','--user='+_slurm_user(user),
                         '--jobs='+','.join(sorted(requested)),
                         '--format=JobID,User,State,ExitCode,Submit,Start,End,ElapsedRaw,TotalCPU,AllocCPUS,NNodes,ReqMem'])
    found = {}
    for row in _slurm_rows(output,12,'|'):
        key,owner,state,code,submit,start,end,wall,cpu,cpus,nnodes,mem=row
        if owner!=user or key not in requested:
            continue
        job = requested[key]
        if _slurm_date(submit)!=job['submittedAt']:
            continue
        started,finished = _slurm_date(start),_slurm_date(end)
        state = state.split(' ',1)[0]
        if (state not in _SLURM_DONE or not finished or finished<job['submittedAt']
                or (started and not job['submittedAt']<=started<=finished)
                or (job.get('started') and started!=job['started'])):
            continue
        rc = None
        if re.match(r'^[0-9]{1,5}:[0-9]{1,3}\Z',code):
            status,signal = [int(x) for x in code.split(':')]
            rc = status or (128+signal if signal else 0)
        if key in found:
            found[key] = None
        else:
            item = dict(state=state,exitStatus=rc,finishedAt=finished,started=started)
            found[key]=item
            count=_slurm_count(cpus)
            seconds=_slurm_count(wall)
            if seconds:
                item['elapsed']='%02d:%02d:%02d' % (seconds//3600,(seconds//60)%60,seconds%60)
            if count and nnodes=='1':
                item.update(cores=count,cpuTime=_slurm_elapsed(cpu.split('.')[0]))
                match=re.match(r'^([0-9]+(?:\.[0-9]+)?)([KMGT])([cn]?)\Z',mem)
                if match:
                    amount=float(match.group(1))*1024**('KMGT'.index(match.group(2))-1)
                    if 0<amount<1e10:
                        item['requestedMemory']=amount*(count if match.group(3)=='c' else 1)
                item['usageMeta']=dict(v=1,single=True,cores=count,used=False,
                    memory='total' if item.get('requestedMemory') else 'unknown')
    return dict((k,v) for k,v in found.items() if v)


def _slurm_log(job, scope):
    # Never interpret submit.pbs, PBS stdout or another array element's files.
    # A Slurm job's name need not be its input. Accept one unambiguous same-stem
    # chemistry log, with owned path, timestamp, content and identity checks.
    folder,name = job.get('workdir'),job.get('name')
    started = job.get('started')
    if (not started or not folder or not name or '/' in name or job.get('noDiscovery')
            or job.get('sourceConflict') or not _SLURM_ID.match(job['id'])):
        raise ValueError('No unambiguous Slurm calculation')
    root = scope.resolve(folder) if scope else _rf_path(folder)
    if not _rf_owned_dir(root):
        raise ValueError('Untrusted Slurm directory')
    candidates = []
    end = job.get('finishedAt') or time.time()
    for suffix in ('.com.log','.gjf.log','.log','.gout','.orcaout','.out'):
        try:
            path,info = _log_sibling(folder,root,name+suffix,scope)
        except OSError as exc:
            if exc.errno==2:
                continue
            raise
        if info.st_size and started-1<=info.st_mtime<=end+3:
            candidates.append((path,info))
    if len(candidates)!=1:
        raise ValueError('No unique matching Slurm log. Check the working directory.')
    path,info = candidates[0]
    if job.get('previousLog') and job['previousLog']!=path:
        raise ValueError('Slurm log changed')
    result = remote_tail(path)
    if result.get('stamp')!=_log_identity(info) or result.get('size')!=info.st_size:
        raise ValueError('Slurm log changed')
    if not _CALC_HEADER.search(result['text']):
        head, opened, _ = _rf_read(path,8192,True)
        if (_log_identity(info)!=_log_identity(opened) or
                not _CALC_HEADER.search(head.decode('utf-8','replace'))):
            raise ValueError('Unrecognized calculation')
    if scope:
        scope.bind(result,os.path.join(folder,os.path.basename(path)),path)
    result['discovered'] = True
    return result


def slurm_job_log(user,request):
    matches = slurm_jobs(user)
    scope = _MonitorScope(request.get('exclude',[]),request.get('include',[]))
    for job in matches:
        if job['id']==request['id'] and scope.accepts(job):
            if sum(1 for j in matches if j['workdir']==job['workdir'])!=1:
                raise ValueError('Ambiguous Slurm log directory')
            return _slurm_log(job,scope)
    raise ValueError('Slurm job not found or outside monitoring scope')


def slurm_resolve_logs(user,request):
    old=request.get('old')
    if (not isinstance(old,list) or not 1<=len(old)<=32 or
            any(not _SLURM_ID.match(j['id']) for j in old) or
            len(set(j['id'] for j in old))!=len(old)):
        raise ValueError('Invalid Slurm log check')
    live=slurm_jobs(user)
    ids=set(j['id'] for j in live)
    busy=set((j.get('workdir') or '').rstrip('/') for j in live)
    past=[dict(j,scheduler='slurm',batch=False,path='',previousLog=j.get('path')) for j in old
          if j['id'] not in ids and j.get('started') and (j.get('workdir') or '').rstrip('/') not in busy]
    reports=collect_reports([],past,request.get('exclude',[]),request.get('include',[]))
    paths=[r['path'] for r in reports.values()]
    return dict((key,r) for key,r in reports.items() if paths.count(r['path'])==1)


def slurm_snapshot(user,request):
    jobs = slurm_jobs(user)
    try:
        nodes = slurm_nodes()
    except (ValueError, IOError, OSError):
        nodes = []
    current = set(j['id'] for j in jobs)
    exclude,include = request.get('exclude',[]),request.get('include',[])
    scope = _MonitorScope(exclude,include)
    previous = [j for j in request.get('old',[]) if scope.accepts(j)]
    old = [j for j in previous if j['id'] not in current][:32]
    try:
        final = _slurm_accounting(user,old)
    except (ValueError, IOError, OSError):
        final = {}
    past = [j for j in previous if j['id'] in current and j.get('batch')]
    for j in old:
        copied = dict(j,scheduler='slurm')
        if not j.get('batch'):
            copied.update(previousLog=j.get('path'),path='')
        checked = final.get(j['id'])
        if checked:
            copied.update(started=checked['started'],finishedAt=checked['finishedAt'])
        past.append(copied)
    return dict(jobs=jobs,nodes=nodes,accounting=final,disks=disk_report(),serverTime=time.time(),
                reports=collect_reports(jobs,past,exclude,include))



def slurm_action(user, request):
    key = request.get('id','')
    if not _SLURM_ID.match(key) or '+' in key or not int(key.split('_')[0]):
        raise ValueError('Select one ordinary Slurm job or one array task')
    op = request['op']
    scope = _MonitorScope(request.get('exclude',[]), request.get('include',[]))
    job = next((j for j in slurm_jobs(user) if j['id']==key), None)
    if (not job or not job['submittedAt'] or not job['workdir'] or not scope.accepts(job)
            or any(job[k]!=request.get(k) for k in ('submitted','name','workdir','rawState','holdTypes'))):
        raise ValueError('Slurm job changed or outside monitoring scope')
    state = job['rawState']
    if op=='hold' and state=='PENDING' and not job['holdTypes']:
        argv=['scontrol','hold',key]
    elif op=='release' and state=='PENDING' and job['holdTypes']=='u':
        argv=['scontrol','release',key]
    elif op=='delete' and state in ('PENDING','CONFIGURING','RUNNING','SUSPENDED','STOPPED','RESIZING','REQUEUED'):
        argv=['scancel','--user='+_slurm_user(user),key]
    else:
        raise ValueError('Slurm state does not allow this action')
    code,out,err=run_cmd(argv)
    if code or re.search(r'(?i)error:|fatal:|invalid job|permission denied',err):
        raise ValueError(argv[0]+' failed. Check Slurm permissions and refresh the queue.')
    return argv[0]+' accepted: '+key


def slurm_submit(user,path):
    import stat
    if (not os.path.isabs(path) or any(ord(c)<32 for c in path) or
            path.lower().endswith(('.pbs','.qsub'))):
        raise ValueError('Select a Slurm script')
    native=_rf_os(path)
    info=os.lstat(native)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or
            pwd.getpwuid(os.getuid()).pw_name!=user):
        raise ValueError('Expected an owned regular Slurm script')
    with open(native,'rb') as source:
        head=source.read(1024*1024+1)
    if (not head.startswith(b'#!') or len(head)>1024*1024 or
            re.search(br'(?m)^[ \t]*#PBS\b',head) or b'\x00' in head):
        raise ValueError('Invalid Slurm script or PBS directives')
    code,out,err=run_cmd(['sbatch','--parsable',native],cwd=os.path.dirname(native))
    if code:
        raise ValueError('sbatch failed. Check partition, account, time and resource limits.')
    match=re.match(r'^([1-9][0-9]{0,19})(?:;[A-Za-z0-9_.-]+)?\Z',out.strip())
    if not match:
        raise ValueError('Missing unique sbatch receipt. Check queue before retrying.')
    return match.group(1)


def slurm_present(user,keys):
    if not keys or not all(_SLURM_ID.match(k) for k in keys):
        raise ValueError('Invalid Slurm job ID')
    active=set(j['id'] for j in slurm_jobs(user))
    return set(k for k in keys if k in active or
               any(i.startswith(k+'_') or i.startswith(k+'+') for i in active))


def slurm_policy():
    text=_slurm_run(['sinfo','--local','--noheader','--format='+_SLURM_SEP.join(('%P','%a','%l'))])
    queues={}
    default=''
    for partition,state,limit in _slurm_rows(text,3):
        name=partition.rstrip('*')
        if not re.match(r'^[A-Za-z0-9_][a-zA-Z0-9_.-]{0,127}\Z',name):
            raise ValueError('Invalid Slurm partition')
        if partition.endswith('*'):
            default=name
        queues[name]=dict(name=name,enabled=state in ('up','down'),started=state in ('up','drain'),
                          walltime=limit,type='Partition')
    return dict(flavor='Slurm',version='',defaultQueue=default,serverRead=False,queuesRead=True,
                queues=[queues[k] for k in sorted(queues)[:100]],truncated=len(queues)>100)
