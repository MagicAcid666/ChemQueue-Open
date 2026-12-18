"""PBS/Torque operations, sent to the login host with a run_cmd(argv, cwd) helper."""
import os
import posixpath
import re
import stat
import struct
import sys


_PBS_ID = re.compile(r'^(\d+(?:\[\d*\]|-\d+)?)(?:\.[A-Za-z0-9_][A-Za-z0-9_.-]*(?::\d+)?)?\Z')
_PBS_MISSING = re.compile(r'unknown job id|job (?:has )?(?:finished|expired)|job not found', re.I)
_PBS_STATES = {
    'R': 'running', 'B': 'running', 'Q': 'queued', 'W': 'queued',
    'H': 'held', 'E': 'exiting', 'C': 'completed', 'F': 'completed',
    'X': 'completed'
}


def _pbs_error(command, error):
    raise ValueError(command + ' failed: ' + (' '.join(error.split())[:300] or 'no diagnostic'))


def _pbs_key(job_id):
    if not isinstance(job_id, (str, type(u''))) or len(job_id) > 512:
        raise ValueError('Invalid PBS job ID')
    match = _PBS_ID.match(job_id)
    if not match:
        raise ValueError('Invalid PBS job ID')
    return match.group(1)


def _pbs_ids(user):
    code, output, error = run_cmd(['qstat', '-u', user])
    if code:
        if not output.strip() and re.search(r'\bno jobs\b', error, re.I):
            return []
        _pbs_error('qstat -u', error)
    result, seen = [], set()
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 2 or not parts[0][0].isdigit():
            continue
        # Torque may truncate the server domain with '*'. Only send the local
        # job number (including array index) back to the default PBS server.
        key = _pbs_key(parts[0].split('.', 1)[0])
        if key not in seen:
            result.append(key)
            seen.add(key)
    if (output.strip() and not result and
            not re.match(r'^[\w.-]+(?::\d+)?:$', output.strip()) and
            not re.search(r'\bjob\s*id\b|\bno jobs\b', output, re.I)):
        raise ValueError('Unrecognized qstat -u output')
    return result


def _pbs_records(output):
    record = None
    field = None
    for line in output.splitlines():
        header = re.match(r'^Job\s+Id:\s*(\S+)\s*$', line, re.I)
        if header:
            if record is not None:
                yield record
            record = {'_id': header.group(1)}
            field = None
            continue
        if record is None or not line.strip():
            continue
        # Attribute lines have a space before '='; folded environment entries
        # such as PBS_O_WORKDIR=... have none.
        attr = re.match(r'^\s+([A-Za-z][\w.\-]*)\s+=\s*(.*)$', line)
        if attr:
            field = attr.group(1)
            if field in ('Job_Owner', 'job_state', 'Hold_Types') and field in record:
                raise ValueError('Ambiguous PBS job attributes')
            if field in record and (field.startswith(('Resource_List.', 'resources_used.')) or
                                    field == 'exec_host'):
                record['_usageAmbiguous'] = True
            record[field] = attr.group(2)
        elif field and line[0].isspace():
            record[field] += line.lstrip()
    if record is not None:
        yield record


def _pbs_mb(value):
    """Convert a PBS size (bytes/words by default, 1024-based units) to MiB."""
    if len(value) > 64:
        return None
    match = re.match(r'^(\d+(?:\.\d+)?)\s*([kmgtp]?)i?([bw]?)$', value.strip().lower())
    if match:
        power = {'': -2, 'k': -1, 'm': 0, 'g': 1, 't': 2, 'p': 3}[match.group(2)]
        size = float(match.group(1)) * 1024 ** power
        if match.group(3) == 'w':
            size *= struct.calcsize('l')
        return round(size, 3)
    return None


def _pbs_count(value):
    if re.match(r'^[0-9]{1,8}\Z', value):
        return int(value) or None


def _pbs_resources(attrs):
    cores = None
    for field in ('Resource_List.ncpus', 'Resource_List.procs'):
        value = attrs.get(field, '')
        if _pbs_count(value):
            cores = int(value)
            break
    spec = (attrs.get('Resource_List.select') or attrs.get('Resource_List.nodes') or
            attrs.get('Resource_List.neednodes') or '')
    counts, sizes = [], []
    for chunk in spec.split('+') if spec else []:
        parts = chunk.split(':')
        number = (_pbs_count(parts[0]) or 0) if parts[0].isdigit() else 1
        args = dict(v.split('=', 1) for v in parts if '=' in v)
        cpus = args.get('ncpus', args.get('ppn', '1'))
        if _pbs_count(cpus):
            counts.append(number * int(cpus))
        amount = _pbs_mb(args.get('mem', ''))
        if amount is not None:
            sizes.append(number * amount)
    if cores is None:
        cores = sum(counts) or None
    requested = _pbs_mb(attrs.get('Resource_List.mem', ''))
    if requested is None and sizes and len(sizes) == len(spec.split('+')):
        requested = sum(sizes)
    if requested is None and cores:
        per_cpu = _pbs_mb(attrs.get('Resource_List.pmem', ''))
        if per_cpu is not None:
            requested = per_cpu * cores
    return cores, requested


def _pbs_exec_slots(text):
    """Count only unambiguous, disjoint Torque ranges or PBS chunk indices.

    Called for a single host. Do not expand a range supplied by the scheduler.
    """
    spans = []
    for part in text.split('+'):
        host, sep, slots = part.strip().partition('/')
        if not sep or not re.match(r'^[\w.-]+\Z', host):
            return None
        for slot in slots.split(','):
            m = re.match(r'^([0-9]{1,8})(?:-([0-9]{1,8})|\*([0-9]{1,8}))?\Z', slot.strip())
            if not m:
                return None
            left, right = int(m.group(1)), int(m.group(2) or m.group(1))
            amount = int(m.group(3)) if m.group(3) else right-left+1
            if amount <= 0:
                return None
            spans.append((left, right, amount))
    total, last = 0, -1
    for left, right, amount in sorted(spans):
        if left <= last:
            return None
        total, last = total+amount, right
    return total or None


def _pbs_usage_mb(value):
    # Queue display supports default units. Historical comparisons require
    # explicit units, including the b/w suffix for an unscaled size.
    if len(value) <= 64 and re.match(
            r'^[0-9]+(?:\.[0-9]+)?\s*(?:[kmgtp](?:i?[bw])?|[bw])\Z', value.strip(), re.I):
        return _pbs_mb(value)


def _pbs_usage(attrs, nodes, cores, requested):
    """Provenance for this qstat record only. Never promote ppn defaults."""
    meta = dict(v=1, single=None, cores=None, memory='unknown', used=False, reason='')
    if attrs.get('_usageAmbiguous'):
        meta['reason'] = u'PBS \u8d44\u6e90\u5b57\u6bb5\u91cd\u590d'
        return meta
    meta['used'] = _pbs_usage_mb(attrs.get('resources_used.mem', '')) is not None
    counts = [_pbs_count(attrs[k]) for k in ('Resource_List.ncpus', 'Resource_List.procs')
              if k in attrs]
    nodect = [_pbs_count(attrs['Resource_List.nodect'])] if 'Resource_List.nodect' in attrs else []
    sizes = [_pbs_usage_mb(attrs['Resource_List.mem'])] if 'Resource_List.mem' in attrs else []
    for key in ('Resource_List.select', 'Resource_List.nodes', 'Resource_List.neednodes'):
        spec = attrs.get(key)
        if not spec:
            continue
        if '+' in spec:
            nodect.append(2)  # exclude multiple chunks even if co-located
            continue
        parts = spec.split(':')
        if parts[0].isdigit():
            nodect.append(_pbs_count(parts[0]))
        for part in parts:
            field, sep, value = part.partition('=')
            if sep and field in ('ncpus', 'ppn'):
                counts.append(_pbs_count(value))
            if sep and field == 'mem':
                sizes.append(_pbs_usage_mb(value))
    if len(nodes) > 1 or any(n and n > 1 for n in nodect):
        meta.update(single=False, reason=u'\u591a\u8282\u70b9\u6216\u591a\u8d44\u6e90\u5757')
        return meta
    if sizes and requested and all(size == requested for size in sizes):
        meta['memory'] = 'total'
    elif not sizes and requested and cores:
        pmem = _pbs_usage_mb(attrs.get('Resource_List.pmem', ''))
        if pmem and pmem*cores == requested:
            meta['memory'] = 'perCore'
    slots = _pbs_exec_slots(attrs.get('exec_host', ''))
    if len(nodes) != 1 or not slots or None in nodect:
        meta['reason'] = u'\u6267\u884c\u8282\u70b9\u6216\u69fd\u4f4d\u4e0d\u660e'
        return meta
    meta['single'] = True
    if not counts or not cores or None in counts:
        meta['reason'] = u'\u7533\u8bf7\u6838\u6570\u4e0d\u660e'
    elif (slots != cores or any(n != cores for n in counts) or
          ('resources_used.ncpus' in attrs and _pbs_count(attrs['resources_used.ncpus']) != cores)):
        meta['reason'] = u'\u7533\u8bf7\u4e0e\u6267\u884c\u6838\u6570\u4e0d\u4e00\u81f4'
    else:
        meta['cores'] = cores
    return meta


def _pbs_path(value):
    return re.sub(r'^[^/:\s]+:(?=/)', '', value)


def _pbs_absolute(path):
    # PBS paths are POSIX paths even when the dashboard runs on Windows.
    if not isinstance(path, (str, type(u''))):
        return ''
    path = _pbs_path(path)
    if not path.startswith('/'):
        return ''
    return posixpath.normpath('/' + path.lstrip('/'))


def _pbs_folder(job):
    folder = _pbs_absolute(job.get('workdir'))
    if folder:
        return folder
    for raw in (job.get('stdout'), job.get('batchLog'), job.get('path'),
                (job.get('report') or {}).get('path')):
        path = _pbs_absolute(raw)
        if path:
            return posixpath.dirname(path)
    return ''


def _pbs_excluded(path, exclude):
    """Match a directory or its children against literal, absolute roots."""
    if not exclude:
        return False
    path = _pbs_absolute(path)
    if not path:
        return False
    for root in exclude:
        if not root or not root.startswith('/'):
            continue
        root = root.rstrip('/')
        if path == root or path.startswith(root + '/'):
            return True
    return False


def _pbs_hidden(path, exclude=(), include=()):
    """Unknown locations do not qualify for an explicit list of monitored roots."""
    return (_pbs_excluded(path, exclude) or
            (bool(include) and not _pbs_excluded(path, include)))


def _pbs_int(value):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _pbs_date(*fields):
    # Resolve a PBS wall clock on the server where qstat was run.
    import time
    for value in fields:
        if not value:
            continue
        if re.match(r'^[0-9]{9,10}$', str(value).strip()):
            return int(value)
        try:
            return int(time.mktime(time.strptime(value.strip(), '%a %b %d %H:%M:%S %Y')))
        except (AttributeError, TypeError, ValueError, OverflowError, OSError):
            pass
    return None


def _pbs_detail(attrs, user):
    job_id = attrs['_id']
    if '.' not in job_id and attrs.get('server'):
        job_id += '.' + attrs['server']
    _pbs_key(job_id)
    raw = attrs.get('job_state', '').strip().upper()
    if not raw:
        raise ValueError('PBS did not return a job state')
    nodes = []
    for token in attrs.get('exec_host', '').split('+'):
        host = token.split('/', 1)[0].strip()
        if host and host not in nodes:
            nodes.append(host)
    directory = attrs.get('init_work_dir', '')
    if not directory:
        match = re.search(r'(?:^|,)\s*PBS_O_WORKDIR=((?:\\.|[^,\\])*)',
                          attrs.get('Variable_List', ''))
        if match:
            directory = match.group(1).replace('\\,', ',')
    cores, requested = _pbs_resources(attrs)
    started = _pbs_date(attrs.get('start_time'), attrs.get('stime'))
    return {
        'group': '', 'started': started,
        'submittedAt': _pbs_date(attrs.get('ctime')),
        'queuedAt': _pbs_date(attrs.get('qtime')),
        'eligibleAt': _pbs_date(attrs.get('etime')),
        'finishedAt': _pbs_date(attrs.get('comp_time'), attrs.get('obittime')),
        'exitStatus': _pbs_int(attrs.get('exit_status', attrs.get('Exit_status'))),
        'runCount': _pbs_int(attrs.get('run_count')),
        'index': '',
        'dependencies': attrs.get('depend', ''),
        'id': job_id, 'name': attrs.get('Job_Name', ''), 'user': user,
        'queue': attrs.get('queue', ''), 'rawState': raw,
        'state': _PBS_STATES.get(raw, 'other'),
        'holdTypes': attrs.get('Hold_Types', '').strip().lower(),
        'elapsed': attrs.get('resources_used.walltime', ''),
        'cpuTime': attrs.get('resources_used.cput', ''),
        'cores': cores, 'memory': _pbs_mb(attrs.get('resources_used.mem', '')),
        'usageMeta': _pbs_usage(attrs, nodes, cores, requested),
        'requestedMemory': requested, 'node': ', '.join(nodes),
        'workdir': directory, 'stdout': _pbs_path(attrs.get('Output_Path', '')),
        'stderr': _pbs_path(attrs.get('Error_Path', '')),
        'submitted': attrs.get('ctime') or attrs.get('qtime', ''),
        'reason': attrs.get('comment', '')
    }


def _pbs_fetch(user, keys):
    if not keys:
        return []
    code, output, error = run_cmd(['qstat', '-f'] + keys)
    # A job may have left the queue between qstat -u and qstat -f.
    missing = [line for line in error.splitlines() if line.strip()]
    if code and (not missing or not all(_PBS_MISSING.search(line) for line in missing)):
        _pbs_error('qstat -f', error)
    result = []
    seen = set()
    for attrs in _pbs_records(output):
        key = _pbs_key(attrs['_id'])
        if key not in keys:
            continue
        if key in seen:
            raise ValueError('Ambiguous PBS job ID')
        seen.add(key)
        owner = attrs.get('Job_Owner', '').split('@', 1)[0]
        if not owner:
            raise ValueError('PBS did not return a job owner')
        if owner == user:
            result.append(_pbs_detail(attrs, user))
    # One expired job cannot explain other missing records in a truncated
    # response. Match whole job numbers, preserving indices for array jobs.
    for key in set(keys) - seen:
        ident = re.compile(r'(?<![\w.-])' + re.escape(key) + r'(?![\w\[\]-])')
        if not any(_PBS_MISSING.search(line) and
                   (ident.search(line) or (len(keys) == 1 and not re.search(r'\d', line)))
                   for line in missing):
            raise ValueError('Incomplete qstat -f output. Refresh the queue.')
    return result


def pbs_jobs(user):
    ids = _pbs_ids(user)
    jobs = []
    for start in range(0, len(ids), 40):
        jobs.extend(_pbs_fetch(user, ids[start:start + 40]))
    return jobs


def pbs_job(user, job_id):
    for job in _pbs_fetch(user, [_pbs_key(job_id)]):
        if job['id'] == job_id:
            return job
    raise ValueError('Job not found or not owned by this account')


def _pbs_checked_job(user, job_id, scope):
    # A PBS number can be recycled after the dashboard was refreshed. Check
    # the new qstat record, not a folder supplied by the browser or cache.
    job = pbs_job(user, job_id)
    if scope and not scope.accepts(job):
        raise ValueError('Job outside monitoring scope')
    return job


def pbs_action(user, job_id, action, scope=None):
    commands = {'hold': ('qhold', 'QW'), 'release': ('qrls', 'H'),
                'delete': ('qdel', 'RBQWHSU')}
    if action not in commands:
        raise ValueError('Invalid PBS action')
    command, states = commands[action]
    job = _pbs_checked_job(user, job_id, scope)
    if len(job['rawState']) != 1 or job['rawState'] not in states:
        raise ValueError('Job state changed or does not allow this action')
    if action == 'release' and job['holdTypes'] != 'u':
        raise ValueError('Only user holds can be released')
    code, output, error = run_cmd([command, job['id']])
    if code:
        _pbs_error(command, error)
    return command + ' accepted: ' + job_id


def pbs_submit(user, script_absolute_path):
    import pwd
    path = script_absolute_path
    if not os.path.isabs(path) or any(ord(c) < 32 for c in path):
        raise ValueError('Expected an absolute PBS script path')
    if os.name == 'posix' and not isinstance(path, bytes):
        path = path.encode('utf-8')
    try:
        info = os.lstat(path)
    except OSError:
        raise ValueError('PBS script not found or inaccessible')
    uid = os.getuid()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid or
            pwd.getpwuid(uid).pw_name != user):
        raise ValueError('Expected a regular script owned by this account')
    code, output, error = run_cmd(['qsub', path], cwd=os.path.dirname(path))
    if code:
        _pbs_error('qsub', error)
    ids = [line.strip() for line in output.splitlines() if _PBS_ID.match(line.strip())]
    if len(ids) != 1:
        raise ValueError('qsub returned no unique job ID. Check the queue before retrying.')
    return ids[0]
