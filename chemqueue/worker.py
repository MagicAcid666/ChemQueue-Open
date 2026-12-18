"""Entry point for a single SSH request. Keep compatible with Python 2.6."""
import json
import os
import pwd
import subprocess
import sys

_write_started = False


def job_log(job, scope=None):
    if job.get('scheduler')=='slurm':
        return _slurm_log(job,scope)
    folder = job['workdir'] or os.path.dirname(job['stdout'])
    paths = []
    if job.get('started') or job.get('submittedAt'):
        try:
            return _infer_calculation(job,scope)
        except (IOError,OSError,ValueError):
            pass
    if folder and job['name'] and '/' not in job['name']:
        for suffix in ('.com.log', '.gjf.log', '.log', '.out', '.gout'):
            paths.append(os.path.join(folder, job['name'] + suffix))
    if job['stdout']:
        paths.append(job['stdout'])
    for path in paths:
        try:
            target = scope.resolve(path) if scope else _rf_path(path)
            if os.path.basename(target) != os.path.basename(path):
                continue
            tail = remote_tail(target)
            if (job.get('started') and path != job.get('stdout')
                    and tail.get('mtime',0)<job['started']-1):
                continue
            return scope.bind(tail, path, target) if scope else tail
        except ValueError:
            pass
    raise ValueError('No matching log yet')


def run_cmd(argv, cwd=None):
    global _write_started
    env = os.environ.copy()
    if argv[0] in ('squeue','sinfo','sacct','sbatch','scontrol','scancel'):
        # Shell defaults must not silently filter the queue or change the
        # timestamps used to associate a departed job with its accounting row.
        for key in list(env):
            if key.startswith(('SQUEUE_', 'SINFO_', 'SACCT_', 'SBATCH_', 'SCANCEL_', 'SCONTROL_')) or key=='SLURM_CLUSTERS':
                del env[key]
        env['SLURM_TIME_FORMAT'] = 'standard'
    env['LC_ALL'] = 'C'
    if cwd:
        env['PWD'] = cwd
    try:
        p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError:
        raise ValueError('Cannot start %s in the login environment' % argv[0])
    # Only a failure before the scheduler command starts is safe to retry.
    if os.path.basename(argv[0]) in ('qsub','qhold','qrls','qdel','scancel','sbatch','scontrol'):
        _write_started = True
    out, err = p.communicate()
    return p.returncode, out.decode('utf-8', 'replace'), err.decode('utf-8', 'replace')


def scheduler_probe(user,scheduler):
    """Inspect PATH without submitting jobs, printing paths or running binaries."""
    commands = {}
    roots = [p for p in os.environ.get('PATH','').split(os.pathsep) if os.path.isabs(p)]
    for name in ('qstat','pbsnodes','qsub','qdel','qhold','qrls','squeue','sinfo','sacct','sbatch','scontrol','scancel'):
        commands[name] = any(os.path.isfile(os.path.join(root,name)) and
                             os.access(os.path.join(root,name),os.X_OK) for root in roots)
    available = {'pbs':commands['qstat'],'slurm':commands['squeue'],'files':True}
    return dict(user=user,scheduler=scheduler,commands=commands,
                available=available[scheduler],readOnly=(scheduler=='files' or (scheduler=='slurm' and not any(commands[k] for k in ('sbatch','scancel','scontrol')))))


_FILE_OPS = ('analysis','resultPart','downloadInfo','downloadBlock','downloadHash',
             'jobFiles','browse','tail','uploadBegin','uploadChunk','uploadFinish',
             'uploadAbort','uploadCheck')


def dispatch(request):
    user = pwd.getpwuid(os.getuid()).pw_name
    if user != request['user']:
        raise ValueError('Login account mismatch')
    op = request['op']
    scheduler = request.get('scheduler','pbs')
    if scheduler not in ('pbs','slurm','files'):
        raise ValueError('Unknown scheduler')
    if op=='probe':
        return scheduler_probe(user,scheduler)
    if scheduler!='pbs' and op not in _FILE_OPS:
        # Deliberate allowlist. A new PBS action must never be reachable by a
        # Slurm or files-only connection, even on a host providing both.
        if scheduler=='slurm':
            if op in ('hold','release','delete'):
                return slurm_action(user,request)
            if op=='submit':
                p=_rf_path(request['path'])
                if (not _rf_owned_dir(os.path.dirname(p)) or _RF_PRIVATE.search(os.path.basename(p))
                        or any(_rf_kind(os.path.basename(v))!='script' for v in (p,request['path']))):
                    raise ValueError('Select a Slurm script')
                return slurm_submit(user,p)
            if op=='uploadSubmit':
                return upload_submit(user,request)
            if op=='queuePolicy':
                return slurm_policy()
            if op=='dispatchAbsent':
                if not 1<=len(request['ids'])<=60:
                    raise ValueError('Invalid check count')
                return not slurm_present(user,request['ids'])
            if op=='pipelineStatus':
                return pipeline_status(request)
            if op=='resumeSource':
                return resume_source(user,request)
            if op=='formchk':
                return convert_checkpoint(request)
            if op=='jobs':
                return slurm_jobs(user)
            if op=='nodes':
                return slurm_nodes()
            if op=='snapshot':
                return slurm_snapshot(user,request)
            if op=='resolveLogs':
                return slurm_resolve_logs(user,request)
            if op=='joblog':
                return slurm_job_log(user,request)
        elif op in ('jobs','nodes'):
            return []
        elif op=='snapshot':
            return dict(jobs=[],nodes=[],reports={},disks=disk_report(),serverTime=time.time())
        raise ValueError('Unsupported operation for this scheduler')
    if op == 'queuePolicy':
        return queue_policy()
    if op == 'dispatchAbsent':
        return dispatch_absent(user, request)
    if op == 'pipelineStatus':
        return pipeline_status(request)
    if op == 'resumeSource':
        return resume_source(user, request)
    if op == 'nodes':
        return pbs_nodes()
    if op == 'resolveLogs':
        return resolve_logs(request)
    if op == 'snapshot':
        jobs = pbs_jobs(user)
        try:
            nodes = pbs_nodes()
        except Exception:
            nodes = []
        return dict(jobs=jobs, nodes=nodes, disks=disk_report(), serverTime=time.time(),
                    reports=collect_reports(jobs, request.get('old', []),
                                            request.get('exclude', []), request.get('include', [])))
    if op == 'uploadSubmit':
        return upload_submit(user, request)
    if op in ('uploadBegin', 'uploadChunk', 'uploadFinish', 'uploadAbort', 'uploadCheck'):
        return transfer_upload(request)
    if op == 'formchk':
        return convert_checkpoint(request)
    if op == 'analysis':
        return report_text(request['path'])
    if op == 'resultPart':
        return result_part(request)
    if op in ('downloadInfo', 'downloadBlock', 'downloadHash'):
        return download_read(request)
    if op == 'jobFiles':
        return job_files(request)
    if op == 'jobs':
        return pbs_jobs(user)
    if op in ('joblog', 'delete', 'hold', 'release'):
        if request.get('exclude') or request.get('include'):
            scope = _MonitorScope(request.get('exclude', []), request.get('include', []))
            if op == 'joblog':
                return job_log(_pbs_checked_job(user, request['id'], scope), scope)
            return pbs_action(user, request['id'], op, scope)
        if op == 'joblog':
            return job_log(pbs_job(user, request['id']))
        return pbs_action(user, request['id'], op)
    path = request.get('path', '')
    if op == 'browse':
        return remote_browse(path, match_file=request.get('matchFile') is True)
    if op == 'tail':
        return remote_tail(path)
    if op == 'submit':
        p = _rf_path(path)
        name = os.path.basename(p)
        if (p.lower().endswith(('.slurm','.sbatch')) or not _rf_owned_dir(os.path.dirname(p)) or _RF_PRIVATE.search(name)
                or _rf_kind(name) != 'script' or _rf_kind(os.path.basename(path)) != 'script'):
            raise ValueError('Select a PBS or shell script owned by this account.')
        return pbs_submit(user, p)
    raise ValueError('Unknown operation')


try:
    response = {'data': dispatch(REQUEST)}
except Exception as exc:
    try:
        msg = type(u'')(exc)
    except Exception:
        msg = repr(exc)
    response = {'error': msg[:480], 'notSent': not _write_started}
sys.stdout.write('\n__LABQUEUE__' + json.dumps(response, ensure_ascii=True) + '\n')

