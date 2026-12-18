"""Explicit, local, append-only checkpoints. No SSH, path input, or log storage."""
import hashlib
import json
from pathlib import Path
import secrets
import threading
import time
import zipfile

import lineage_model as model

_GATE = threading.Lock()
_LIMIT = 4 * 1024**2
_COLUMNS = 'id, at, label, title, has_zip'
_CARD = ('id', 'at', 'label', 'title', 'hasZip')


def _enabled(con):
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lineage_snapshots'").fetchone())


def _linked(src):
    job = src['job']
    if not all(job.get(k) for k in ('user', 'id', 'runKey')):
        return
    for stage in src['files'] or ['summary']:
        yield job['user'], job['id'], job['runKey'], stage


def _store(db, doc, label):
    if not isinstance(label, str) or not model.energy._text(label, 80) or not label.strip():
        raise ValueError('请填写不超过 80 字的本机记录名。')
    body = model.encode(doc).encode('utf-8')
    if len(body) > _LIMIT:
        raise ValueError('这份追溯记录超过 4 MiB，请按通道分开保存。')
    key = secrets.token_hex(16)
    # No schema changes or records on a simple preview or comparison.
    with db.lock, db.db as con:
        con.execute('''CREATE TABLE IF NOT EXISTS lineage_snapshots (
            id TEXT PRIMARY KEY, at REAL NOT NULL, label TEXT NOT NULL, title TEXT NOT NULL,
            has_zip INTEGER NOT NULL, demo INTEGER NOT NULL, body BLOB NOT NULL)''')
        con.execute('''CREATE TABLE IF NOT EXISTS lineage_runs (
            user TEXT, pbs TEXT, run TEXT, stage TEXT, snapshot TEXT,
            PRIMARY KEY(user, pbs, run, stage, snapshot))''')
        total = con.execute('SELECT COALESCE(SUM(length(body)),0) FROM lineage_snapshots').fetchone()[0]
        if total + len(body) > 128 * 1024**2:
            raise ValueError('本机追溯库已到 128 MiB 上限，本次未保存，已有记录仍可查阅。')
        con.execute('INSERT INTO lineage_snapshots VALUES (?,?,?,?,?,?,?)',
                    (key, time.time(), label.strip(), doc['title'], bool(doc.get('zip')), doc['example'], body))
        if not doc['example']:
            links = {(*row, key) for src in doc['sources'].values() for row in _linked(src)}
            con.executemany('INSERT INTO lineage_runs VALUES (?,?,?,?,?)', links)
    return key


def _cards(con, demo, ref=None):
    if not _enabled(con):
        return []
    sql = 'SELECT '+_COLUMNS+' FROM lineage_snapshots WHERE demo=?'
    values = [demo]
    if ref:
        user, pbs, run, stage = ref
        if not run or stage not in ('opt', 'freq', 'sp'):
            return []
        sql += ''' AND id IN (SELECT snapshot FROM lineage_runs
                  WHERE user=? AND pbs=? AND run=? AND stage IN (?, 'log', 'summary'))'''
        values.extend(ref)
    return [dict(zip(_CARD, row)) for row in con.execute(sql+' ORDER BY at DESC, rowid DESC', values)]


def _read(con, cards, key):
    if not any(h['id'] == key for h in cards):
        raise ValueError('找不到与这个作业或图表相符的追溯记录。')
    return json.loads(con.execute('SELECT body FROM lineage_snapshots WHERE id=?', (key,)).fetchone()[0])


def _matrix(services, b):
    import matrix
    stage = b.get('stage')
    if stage not in matrix.STAGES or not isinstance(b.get('project'), str):
        raise ValueError('请从项目完成矩阵选择步骤。')
    db = services.ledger
    with db.lock:
        job = matrix._jobs(services, b['project']).get(b.get('key'))
        if not job:
            raise ValueError('作业实例已变化，请重新打开完成矩阵。')
        ref = (job['user'], job['id'], job.get('runKey') or '', stage)
        history = _cards(db.db, False, ref)
        key = b.get('base') or (history[0]['id'] if history else '')
        doc = _read(db.db, history, key) if key else None
    status = (job.get('pipeline') or {}).get('status') or {}
    current = status.get('manifestSha256')
    matches = {}
    if doc:
        for sid, src in doc['sources'].items():
            for row in _linked(src):
                if row[:3] == ref[:3] and row[3] in (stage, 'log', 'summary'):
                    saved = src['remote'].get('manifest')
                    if row[3] != stage:
                        note = '仅作业实例一致，单份日志或摘要无法证明对应步骤。'
                    elif saved and current:
                        note = ('与矩阵上次核对的归档清单一致。' if saved == current else
                                '归档清单不同，请重查该步骤原件。')
                    else:
                        note = '归档清单尚未核对。'
                    matches[sid] = note
    return dict(history=history, doc=doc, base=key, matches=matches, matrix=dict(
        user=ref[0], id=ref[1], runKey=ref[2], stage=stage, checked=job.get('checked'),
        manifest=current, conflict=bool(job.get('report', {}).get('sourceConflict'))))


def _zip(services, b, choice, previous=None):
    import review
    import review_energy
    import review_zip
    if services.app.demo:
        raise ValueError('演示面板不访问本机复核包。')
    expected = previous
    if choice == 'recent':
        with services.review.lock:
            task = services.review.job or {}
            if task.get('operation') != 'export' or task.get('state') != 'done':
                raise ValueError('本次启动后没有可用的最近导出，请手选 ZIP。')
            path = Path(task['result']['path'])
            expected = task['result']['sha256']
    elif choice == 'pick':
        picked = review._pick()
        if not picked:
            return None
        path = Path(picked)
    else:
        raise ValueError('请选择关联方式。')
    if path.suffix.lower() != '.zip':
        raise ValueError('请选择复核包 ZIP。')
    review._local(path)
    stamp = review_zip._snapshot(path)
    manifest, digest = review_zip.verify(path, with_digest=True)
    if not digest or manifest['kind'] != 'energy':
        raise ValueError('仅支持已校验的能垒复核包。')
    if expected and digest != expected:
        raise ValueError('与留存的整包 SHA-256 不符，请核对原包。')
    if not previous:
        entry = next(f for f in manifest['files'] if f['name'] == 'evidence.json')
        if entry['size'] > 16*1024**2:
            raise ValueError('复核包中的数值记录过大。')
        with review_zip._reader(path, stamp) as stream, zipfile.ZipFile(stream) as archive:
            with archive.open('evidence.json') as fp:
                data = fp.read(entry['size']+1)
        if hashlib.sha256(data).hexdigest() != entry['sha256']:
            raise ValueError('复核期间文件发生变化。')
        record = json.loads(data.decode('utf-8'))
        target = review_energy.build(b)
        # Archives deliberately contain neither account nor file path. Compare
        # only reproducible numerical evidence and sanitized source hashes.
        fields = ('format', 'kind', 'example', 'summary', 'chart', 'tables', 'logs')
        if not isinstance(record, dict) or any(record.get(k) != target[k] for k in fields):
            raise ValueError('包中数值、参数或来源摘要与当前图不符。请打开当时的方案再关联。')
    return dict(path=str(path), sha256=digest, at=time.time())


def _handle(s, op, b):
    if op == 'lineageMatrix':
        return _matrix(s, b)
    db = s.ledger
    if op == 'lineageCheckZip':
        with db.lock:
            cards = _cards(db.db, b.get('example') == '1')
            doc = _read(db.db, cards, b.get('base'))
        if not doc.get('zip'):
            raise ValueError('这条记录没有关联复核包。')
        return _zip(s, b, 'pick', doc['zip']['sha256'])
    if op not in ('lineageView', 'lineageSave', 'lineageCompare'):
        raise ValueError('未知的追溯操作。')
    doc = model.project(b)
    result = dict(doc=doc)
    if op == 'lineageSave':
        choice = b.get('bundle', 'none')
        if choice != 'none':
            doc['zip'] = _zip(s, b, choice)
            if not doc['zip']:
                return None
        result['saved'] = _store(db, doc, b.get('label'))
    with db.lock:
        result['history'] = _cards(db.db, doc['example'])
        if op == 'lineageCompare':
            old = _read(db.db, result['history'], b.get('base'))
    if op == 'lineageCompare':
        result.update(base=b['base'], before=old, diff=model.compare(old, doc))
    return result


def handle(s, op, b):
    if not _GATE.acquire(False):
        raise ValueError('正在处理上一份追溯记录，请稍后再试。')
    try:
        return _handle(s, op, b)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError, RecursionError, UnicodeError, json.JSONDecodeError):
        raise ValueError('来源记录不完整，请重新检查计算方案。') from None
    except (OSError, zipfile.BadZipFile):
        raise ValueError('复核包不可读，请核对文件。') from None
    finally:
        _GATE.release()

