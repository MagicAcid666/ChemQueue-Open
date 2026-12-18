"""Read-only verification. Loaded alongside pbs.py and files_remote.py."""
import os
import re


def dispatch_absent(user, request):
    keys = [_pbs_key(v) for v in request['ids']]
    if not 1 <= len(keys) <= 60:
        raise ValueError('Invalid check count')
    # A missing ID in qstat -u alone cannot release a slot. _pbs_fetch
    # rejects an incomplete answer unless qstat explicitly reports expiry.
    for start in range(0, len(keys), 30):
        if _pbs_fetch(user, keys[start:start+30]):
            return False
    return True


def pipeline_status(request):
    path = _rf_path(request['workdir'])
    if (not _rf_owned_dir(path) or os.path.basename(path) != request['folder']
            or not re.match(r'^LQ_[0-9a-f]{16}_[A-Za-z][a-zA-Z0-9_]{0,14}\Z', request['folder'])):
        raise ValueError('Invalid workflow directory')
    def read(name):
        filename = os.path.join(path, name)
        if not os.path.lexists(_rf_os(filename)):
            return ''
        data, info, clipped = _rf_read(filename, 8192)
        if clipped:
            raise ValueError('Workflow status is too long')
        return data.decode('ascii')
    return dict(status=read('pipeline-status.txt'), manifest=read('pipeline-sha256.txt'))

