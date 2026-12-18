"""Immutable, local batch templates. A preview never creates the table."""
import json
import re
import time
import unicodedata

import pipeline


def _check(ok, message='模板设置不完整，请核对。'):
    if not ok:
        raise ValueError(message)


def _integer(value, maximum):
    return type(value) is int and 1 <= value <= maximum


def _name(name):
    _check(isinstance(name, str))
    name = unicodedata.normalize('NFC', name.strip())
    _check(0 < len(name) <= 64 and not re.search(r'[\x00-\x1f\x7f\ud800-\udfff]', name),
           '请填写 1 至 64 个字符的模板名称。')
    return name


def _parse(raw):
    _check(isinstance(raw, str) and len(raw) <= 4096)
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError('无法识别模板。') from None
    _check(isinstance(value, dict) and set(value) ==
           {'fixed', 'cores', 'memory', 'hours', 'sync', 'pipeline', 'schedule', 'first'})
    fixed, first = value['fixed'], value['first']
    _check(type(fixed) is bool and type(value['sync']) is bool)
    _check(_integer(value['hours'], 999), '时限应为 1 至 999 小时。')
    if fixed:
        _check(_integer(value['cores'], 1024) and _integer(value['memory'], 8192),
               '请核对固定核数和内存。')
    else:
        _check(value['cores'] is None and value['memory'] is None, '跟随账号时不保存固定资源值。')
    _check(isinstance(first, str) and len(first) <= 160)
    if first:
        _check(pipeline._LEVEL.fullmatch(first.lower()), '首步只填写方法/基组，例如 B3LYP/6-31G(d)。')
        pipeline._route(first)
    steps = value['pipeline']
    if steps is not None:
        _check(isinstance(steps, dict) and set(steps)=={'target','end','freq','sp'})
        _check(steps['target'] in ('ts','min') and steps['end'] in ('freq','sp'))
        pipeline._route(steps['freq'])
        if steps['end']=='sp':
            pipeline._route(steps['sp'])
        else:
            _check(steps['sp']=='')
    schedule = value['schedule']
    if schedule is not None:
        _check(isinstance(schedule, dict) and set(schedule)=={'limit','burst'})
        _check(_integer(schedule['limit'], 50) and _integer(schedule['burst'], schedule['limit']),
               '请核对并发上限和每轮投递数量。')
    return value


def _list(ledger):
    result, skipped = [], 0
    with ledger.lock:
        db = ledger.db
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='batch_presets'").fetchone():
            for name, version, ts, payload in db.execute(
                    'SELECT name, version, ts, data FROM batch_presets ORDER BY ts DESC, version DESC, name'):
                try:
                    _check(_name(name)==name and _integer(version, 2**31-1) and _integer(ts, 2**48))
                    result.append(dict(name=name,version=version,ts=ts,settings=_parse(payload)))
                except ValueError:
                    skipped += 1
    return dict(rows=result, skipped=skipped, demo=bool(ledger.demo))


def _save(ledger, body):
    name = _name(body.get('name'))
    value = _parse(body.get('data'))
    expected = body.get('previous','')
    _check(isinstance(expected,str) and re.fullmatch(r'0|[1-9][0-9]{0,8}', expected))
    _check(not value['fixed'] or body.get('confirmFixed')=='1','请明确选择保存固定的核数和内存。')
    payload = json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'))
    now = int(time.time())
    with ledger.lock, ledger.db as db:
        db.execute("""CREATE TABLE IF NOT EXISTS batch_presets(
            name TEXT NOT NULL, version INTEGER NOT NULL, ts INTEGER NOT NULL,
            data TEXT NOT NULL, PRIMARY KEY(name,version))""")
        current = db.execute('SELECT version,data FROM batch_presets WHERE name=? ORDER BY version DESC LIMIT 1',
                             (name,)).fetchone()
        version = current[0] if current else 0
        _check(int(expected)==version, '同名模板已经更新，请重新打开并核对版本差异。')
        _check(not current or current[1]!=payload, '与最新版本一致，无需重复保存。')
        db.execute('INSERT INTO batch_presets(name,version,ts,data) VALUES(?,?,?,?)',(name,version+1,now,payload))
    return dict(name=name,version=version+1,settings=value,ts=now)


def handle(services, op, body):
    if op=='presetList':
        return _list(services.ledger)
    if op=='presetSave':
        return _save(services.ledger,body)
    if op=='presetBudget':
        import presets_space
        return presets_space.budget(services,body)
    raise ValueError('无法识别模板操作。')

