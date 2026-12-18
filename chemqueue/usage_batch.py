"""Read-only PBS resource review for one local batch journal entry."""
import json
import posixpath
import re

import batches
from batch import ACCOUNT_RESOURCES
from pbs import _pbs_key


def _bound(services, user, item):
    # Reconciliation belongs to Batch History. Never repair an empty receipt
    # during reporting, even if the same PBS number currently exists.
    job_id, run, folder = item['job_id'], item['run'], item['folder']
    if (item['moved'] is not None or not isinstance(run, str) or not run
            or not isinstance(folder, str) or not folder):
        return None
    try:
        _pbs_key(job_id)
        job = services.job_record(dict(user=user, id=job_id, runKey=run))
        if not batches._matches(job, folder):
            return None
        path = job.get('workdir') or posixpath.dirname(job.get('stdout') or '')
        path = path.rstrip('/')
        if not path.startswith('/') or posixpath.normpath(path) != path:
            return None
        if job.get('batchLog') and posixpath.dirname(job['batchLog']) != path:
            return None
    except (ValueError, TypeError, AttributeError, RecursionError):
        return None
    return user, job_id, run


def scope(services, batch):
    """Return only currently bound runs. Caller may hold the reentrant ledger lock."""
    if not isinstance(batch, str) or not re.fullmatch('[1-9][0-9]{0,17}', batch):
        raise ValueError('请选择有效批次。')
    ledger = services.ledger
    with ledger.lock:
        db = ledger.db
        # The batch journal is lazy. Even batches._init would change the database.
        if db.execute("""SELECT count(*) FROM sqlite_master WHERE type='table'
                         AND name IN ('batches','batch_items')""").fetchone()[0] != 2:
            raise ValueError('本机没有批次记录。')
        row = db.execute('SELECT u,settings FROM batches WHERE id=?', (batch,)).fetchone()
        if row is None:
            raise ValueError('未找到批次。')
        user = row['u']
        try:
            settings = json.loads(row['settings'])
        except (TypeError, ValueError, RecursionError):
            settings = None
        if user not in ACCOUNT_RESOURCES or not isinstance(settings, dict) or settings.get('user') != user:
            raise ValueError('批次账号信息不一致，请核对批次记录。')
        items = db.execute("""SELECT state,job_id,run,folder,moved FROM batch_items
                              WHERE batch=?""", (batch,)).fetchall()
        accepted = [i for i in items if i['state'] == 'accepted']
        keys = {_bound(services, user, i) for i in accepted}
        keys.discard(None)
        return dict(user=user, keys=keys, total=len(items), accepted=len(accepted),
                    missing=len(accepted)-len(keys))
