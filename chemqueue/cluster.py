"""Read-only node snapshots for Torque. Never send other users' job IDs."""
import re


def _slot_count(text, total):
    occupied = set()
    if not text.strip():
        return 0
    if len(text) > 2000000 or not (0 < total <= 1000000):
        return None
    pending = False
    for part in text.split(','):
        slot, sep, job = part.strip().partition('/')
        match = re.match(r'^([0-9]+)(?:-([0-9]+))?$', slot.strip())
        if not match or (sep and not job.strip()):
            return None
        first, last = int(match.group(1)), int(match.group(2) or match.group(1))
        if not 0 <= first <= last < total:
            return None
        occupied.update(range(first, last + 1))
        # e.g. "0-5,8-9/42.example" names two ranges owned by the same task.
        pending = not sep
    return None if pending else len(occupied)


def _node_record(name, attrs):
    metrics = {}
    for item in attrs.get('status', '').split(','):
        k, _, v = item.partition('=')
        if k.strip() in ('availmem', 'totmem', 'physmem', 'ncpus', 'loadave'):
            metrics[k.strip()] = v.strip()
    total = attrs.get('np') or attrs.get('resources_available.ncpus') or metrics.get('ncpus', '')
    total = int(total) if total.isdigit() else 0
    state = attrs.get('state', 'unknown').lower().strip()
    flags = set(re.split(r'[,\s]+', state))
    power = attrs.get('power_state', 'running').lower()
    assigned = attrs.get('resources_assigned.ncpus', '')
    if assigned.isdigit():
        used = int(assigned)
    else:
        used = _slot_count(attrs.get('jobs', ''), total)
    free = None
    if power != 'running' or flags.intersection(('down', 'offline', 'offline_by_mom', 'stale')):
        condition = 'down'
        free = 0
        if power != 'running':
            state = power
    elif flags.intersection(('job-exclusive', 'job_exclusive', 'busy', 'reserve',
                             'reserved', 'maintenance', 'job-busy')):
        condition = 'busy'
        free = 0
    elif not flags.issubset(('free', 'job-sharing', 'job_sharing', 'time-shared')) or not total or used is None or used > total:
        condition = 'unknown'
    else:
        free = total - used
        condition = 'idle' if free == total else ('partial' if free else 'busy')
    def getsize(k):
        return _pbs_mb(metrics.get(k, '')) if condition != 'down' else None
    load = metrics.get('loadave', '')
    return dict(name=name, state=state, status=condition, total=total or None,
                used=used if condition not in ('down', 'unknown') else None, free=free,
                load=float(load) if condition != 'down' and re.match(r'^\d+(\.\d+)?$', load) else None,
                memFree=getsize('availmem'), memTotal=getsize('totmem'), physical=getsize('physmem'))


def parse_nodes(text):
    nodes = []
    name = None
    attrs = {}
    key = None
    for line in text.splitlines():
        if not line.strip():
            continue
        if not line[0].isspace():
            if name:
                nodes.append(_node_record(name, attrs))
            name = line.strip()
            attrs = {}
            key = None
            continue
        entry = re.match(r'^\s+([\w.]+)\s+=\s*(.*)$', line)
        if entry:
            key = entry.group(1)
            attrs[key] = entry.group(2).strip()
        elif key:
            attrs[key] += line.strip()
    if name:
        nodes.append(_node_record(name, attrs))
    if not nodes or not any(n['total'] for n in nodes):
        raise ValueError('No readable PBS node status')
    nodes.sort(key=lambda n: n['name'])
    return nodes


def pbs_nodes():
    code, out, err = run_cmd(['pbsnodes', '-a'])
    if code:
        raise ValueError('pbsnodes unavailable')
    return parse_nodes(out)

