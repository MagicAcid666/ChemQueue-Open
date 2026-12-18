"""A small allowlisted projection of PBS queue policies. Remote Python 2.6+."""
import re


_QP_ATTRS = set((
    'pbs_version', 'torque_version', 'default_queue', 'enabled', 'started',
    'queue_type', 'max_user_queuable', 'max_user_run', 'max_queued', 'max_run',
    'max_job_array_size', 'max_array_size', 'max_slot_limit',
    'resources_max.walltime', 'resources_max.ncpus', 'resources_max.procs',
    'resources_max.mem', 'resources_max.nodect', 'resources_max.nodes',
    'moab_array_compatible', 'clone_batch_size', 'idle_slot_limit',
    'legacy_vmem', 'mom_job_sync', 'node_check_rate', 'node_ping_rate',
    'job_history_enable'
))


def _qp_records(output, kind):
    """Never copy raw qstat attributes (e.g., ACLs or administrative users)."""
    header = re.compile(r'^' + kind + r':\s*(\S+)\s*$', re.I)
    attr = re.compile(r'^\s+([A-Za-z][A-Za-z0-9_.-]*)\s*=\s*(.*)$')
    attrs = None
    for line in output.splitlines():
        if not line.strip():
            continue
        if not line[0].isspace():
            if attrs is not None:
                yield name, attrs
            match = header.match(line)
            attrs, field = None, None
            if match:
                name, attrs = match.group(1), {}
            continue
        if attrs is None:
            continue
        m = attr.match(line)
        if m:
            field = m.group(1).lower()
            if field not in _QP_ATTRS:
                field = None
            elif field in attrs or len(m.group(2)) > 65536:
                attrs[field] = ''
                field = None
            else:
                attrs[field] = m.group(2).strip()
        elif field:
            if len(attrs[field]) + len(line) > 65536:
                attrs[field] = ''
                field = None
            else:
                attrs[field] += line.strip()
    if attrs is not None:
        yield name, attrs


def _qp_number(value):
    if re.match(r'^[0-9]{1,10}\Z', value):
        return int(value)
    return None


def _qp_queue(value):
    if re.match(r'^[0-9A-Za-z][A-Za-z0-9_.-]{0,62}\Z', value):
        return value
    return ''


def _qp_bool(value):
    return {'true':True, 'false':False, '1':True, '0':False}.get(value.lower())


def _qp_pick(attrs, keys):
    nums = [_qp_number(attrs[key]) for key in keys if key in attrs]
    if nums and None not in nums and len(set(nums)) == 1:
        return nums[0]
    return None


def _qp_user(attrs, user, entity, legacy):
    """Count limits only. Overall, group, project and soft limits are distinct."""
    if entity not in attrs:
        return _qp_number(attrs.get(legacy, ''))
    if legacy in attrs:
        return None
    limits = {}
    for entry in attrs[entity].split(','):
        m = re.match(r'^\s*\[([ugpo]):([^\]\s=,]+)=([0-9]{1,10})\]\s*\Z', entry)
        if not m:
            return None
        kind, name, amount = m.groups()
        if kind == 'u' and name in (user, 'PBS_GENERIC'):
            if name in limits:
                return None
            limits[name] = int(amount)
    return limits.get(user, limits.get('PBS_GENERIC'))


def _qp_caps(attrs, user):
    walltime = attrs.get('resources_max.walltime', '')
    if not re.match(r'^[0-9]{1,9}(?::[0-5]?[0-9]){0,2}\Z', walltime):
        walltime = ''
    value = attrs.get('resources_max.mem', '')
    memory = None
    if len(value) <= 32:
        memory = _pbs_mb(value)
    return dict(maxRunning=_qp_user(attrs, user, 'max_run', 'max_user_run'),
                maxQueued=_qp_user(attrs, user, 'max_queued', 'max_user_queuable'),
                walltime=walltime,
                cores=_qp_pick(attrs, ('resources_max.procs','resources_max.ncpus')),
                memory=memory,
                nodes=_qp_pick(attrs, ('resources_max.nodect','resources_max.nodes')))


def _qp_parse(server, queues, user):
    records = list(_qp_records(server, 'Server'))
    attrs = records[0][1] if len(records) == 1 else {}
    version = attrs.get('pbs_version') or attrs.get('torque_version', '')
    if not re.match(r'^[A-Za-z0-9._+-]{1,64}\Z', version):
        version = ''
    flavor = 'PBS'
    if ('torque' in version.lower() or any(key in attrs for key in
            ('max_job_array_size','max_slot_limit','moab_array_compatible',
             'clone_batch_size','legacy_vmem','torque_version','mom_job_sync'))
            or ('node_check_rate' in attrs and 'node_ping_rate' in attrs)):
        flavor = 'TORQUE'
    elif ('openpbs' in version.lower() or 'pbspro' in version.lower()
          or 'job_history_enable' in attrs):
        flavor = 'OpenPBS / PBS Pro'
    result = _qp_caps(attrs, user)
    result.update(version=version, flavor=flavor,
                  arrayLimit=_qp_pick(attrs, ('max_job_array_size','max_array_size')),
                  arraySlots=_qp_number(attrs.get('max_slot_limit','')),
                  arrayPolicy=any(key in attrs for key in ('max_job_array_size',
                    'max_array_size','max_slot_limit','clone_batch_size',
                    'moab_array_compatible','idle_slot_limit')),
                  defaultQueue=_qp_queue(attrs.get('default_queue', '')),
                  serverRead=len(records) == 1, queuesRead=False, truncated=False, queues=[])
    seen = set()
    for name, row in _qp_records(queues, 'Queue'):
        if not _qp_queue(name) or name in seen or len(seen) >= 256:
            result['truncated'] = True
            continue
        seen.add(name)
        kind = row.get('queue_type', '').lower()
        q = _qp_caps(row, user)
        q.update(name=name, enabled=_qp_bool(row.get('enabled', '')),
                 started=_qp_bool(row.get('started', '')),
                 type=kind if kind in ('execution', 'route') else '')
        result['queues'].append(q)
    result['queuesRead'] = bool(seen)
    return result


def queue_policy():
    def query(flag):
        try:
            status, text, err = run_cmd(['qstat', flag])
            if status == 0 and len(text) <= 4194304:
                return text
        except (ValueError, OSError):
            pass
        return ''
    return _qp_parse(query('-Bf'), query('-Qf'), REQUEST['user'])
