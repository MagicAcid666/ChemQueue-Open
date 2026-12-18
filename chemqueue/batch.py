"""Local Gaussian upload approvals. No file data or passphrases are persisted here."""
import hashlib
import hmac
import json
import posixpath
import re
import secrets
import threading
import time

try:
    from .batch_remote import _batch_script
except ImportError:
    from batch_remote import _batch_script


_KEY = secrets.token_bytes(32)
_CONSUMED = {}
_LOCK = threading.Lock()
_EXPIRES = 3600
_FIELDS = ('user', 'parent', 'file', 'content', 'cores', 'memory', 'hours',
           'executable', 'queue', 'sync', 'project')
_NUMBERS = (('cores', 1024, '核数'), ('memory', 8192, '内存'), ('hours', 999, '时限'))
from profiles import PROFILES, RESOURCES as ACCOUNT_RESOURCES, queue_scheduler


def _initial_checkpoint(route):
    """Only reject explicit reads. A %Chk name can also be output-only."""
    required = {'geom': ('check', 'checkpoint', 'allcheck', 'chk'),
                'guess': ('read','input'), 'opt': ('restart','readfc','rcfc','readcartesianfc'),
                'freq': ('restart','readfc'), 'irc': ('restart','rcfc','readcartesianfc'),
                'scf': ('restart',), 'scan': ('restart',), 'polar': ('restart',),
                'cis': ('read','restart'), 'td': ('read','restart')}
    text = re.sub(r'^#(?:[pnt](?=\s))?\s*', '', route.strip(), flags=re.I)
    if re.search(r'(?:^|[\s,/])chkbasis(?=[\s,]|$)',text,re.I):
        return 'ChkBasis'
    options = r'(?<![^\s,])('+'|'.join(required)+r')\s*(?:=\s*(\w+)|(?:=\s*)?\(([^()]*)\))(?=[\s,]|$)'
    conditional = None
    for match in re.finditer(options, text.lower()):
        for value in (match[2] or match[3]).split(','):
            if value.strip() in required[match[1]]:
                if match[1]=='guess' and value.strip()=='input':
                    conditional='Guess=Input'
                    continue
                return match[1].capitalize() + '=' + value.strip().capitalize()
    return conditional


def _input(text, sync, cores, memory, exact=False):
    """Keep scientific input intact. Restrict batch mode to self-contained jobs."""
    if not 0 < len(text.encode('utf-8')) <= 262144:
        raise ValueError('单个输入文件须非空且不大于 256 KiB。')
    if re.search(r'[\0-\x08\x0b\x0c\x0e-\x1f\x7f]', text):
        raise ValueError('包含非文本字符，请使用 Gaussian 文本输入。')
    text = text.lstrip('\ufeff').replace('\r\n', '\n').replace('\r', '\n')
    if re.search(r'^\s*@', text, re.M):
        raise ValueError('当前模板只上传单个独立输入，不支持 @ 引用文件。')
    parts = re.split(r'(?im)^[ \t]*--link1--[ \t]*\n', text)
    if len(parts) > 100:
        raise ValueError('单个输入最多支持 100 段 Link1。')
    checked = []
    checkpoints = set()
    for section in parts:
        raw = section.lstrip('\n').split('\n')
        header = []
        checkpoint = None
        i = 0
        while i < len(raw) and raw[i].lstrip().startswith('%'):
            line = raw[i]
            i += 1
            key, sep, val = line.strip()[1:].partition('=')
            key, val = key.lower().strip(), val.strip()
            if not sep:
                raise ValueError('Link 0 指令缺少等号。')
            if key in ('mem', 'nproc', 'nprocshared'):
                if sync:
                    continue
                if key == 'mem':
                    match = re.fullmatch(r'([1-9][0-9]{0,12})\s*([kmgt]?)([bw]?)', val.lower())
                    if not match:
                        raise ValueError('无法核对 %Mem，请开启资源同步。')
                    requested = int(match[1]) * 1024 ** (' kmgt'.index(match[2] or ' '))
                    if match[3] != 'b':
                        requested *= 8
                    if requested > memory * 1024 ** 3:
                        raise ValueError('输入中 %Mem 超过作业申请内存，请调整或同步。')
                elif not re.fullmatch(r'[1-9][0-9]{0,3}', val) or int(val) > cores:
                    raise ValueError('输入文件的核数不合规或超过申请值，请调整或同步。')
            elif key in ('chk', 'oldchk'):
                if not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_+.-]{0,119}\.chk', val, re.I):
                    raise ValueError('检查点文件必须是作业目录内的独立 .chk 文件名。')
                if key == 'oldchk' and val not in checkpoints:
                    raise ValueError('%OldChk 依赖外部文件，本次无法直接上传。')
                if key == 'chk':
                    checkpoint = val
            else:
                raise ValueError('此单节点模板不支持 %' + key[:32] + '，请使用已核对的远程脚本。')
            header.append(line)
        if i >= len(raw) or not raw[i].lstrip().startswith('#'):
            raise ValueError('未找到以 # 开头的 Gaussian 计算路线。')
        if any(line.lstrip().startswith('%') for line in raw[i:]):
            raise ValueError('Link 0 参数应放在计算路线前。')
        if not checked:
            # A regular batch starts in an empty directory. Link1 may consume
            # the preceding step's file. Verified continuations use a separate path.
            lines = []
            for line in raw[i:]:
                if not line.strip():
                    break
                lines.append(line.partition('!')[0])
            needed = _initial_checkpoint(' '.join(lines))
            if needed=='Guess=Input':
                # Guess=Input can explicitly request generation instead of a
                # checkpoint. Only accept an unambiguous generate-only block.
                blocks=re.split(r'\n[ \t]*\n',section.strip())
                if len(blocks)<4 or not all(v.strip().lower()=='generate'
                                             for v in blocks[3].splitlines()):
                    raise ValueError('首段 Guess=Input 可能依赖外部检查点。请核实初猜输入或改用已备好检查点的服务器脚本。')
                needed=None
            if needed:
                raise ValueError('首段 '+needed+' 需要已有检查点。批量提交会新建空目录，仅写 %Chk 不会上传旧文件。请改用已备好检查点的服务器脚本。')
        route = ''.join('\n'.join(raw[i:]).split('\n\n', 1)[0].lower().split())
        if 'external' in route:
            raise ValueError('该路线需要定制环境，请改用已核对的远程脚本。')
        if sync:
            mem = str(memory)+'GB' if exact else str(memory * 1024 * 85 // 100)+'MB'
            header += ['%NProcShared=' + str(cores), '%Mem=' + mem]
        checked.append('\n'.join(header + raw[i:]).rstrip('\n') + '\n\n')
        # Only a previous Link1 step can supply %OldChk in an empty workdir.
        if checkpoint:
            checkpoints.add(checkpoint)
    return '--Link1--\n'.join(checked)


def _plan(data, nonce):
    d = {k: data.get(k, '') for k in _FIELDS}
    # Bind local provenance to the approved input without sending it to SSH.
    for key in ('retryOf', 'resume', 'pipeline', 'schedule'):
        if data.get(key):
            d[key] = data[key]
    if not all(isinstance(x, str) for x in d.values()):
        raise ValueError('提交参数格式错误。')
    if d['user'] not in ACCOUNT_RESOURCES:
        raise ValueError('请选择目标账号。')
    d['scheduler']=queue_scheduler(d['user'])
    if not d['queue'].strip():
        d['queue']=PROFILES[d['user']]['queue']
    if d['sync'] not in ('1', '0', 'account'):
        raise ValueError('请选择是否同步资源。')
    if d['sync']=='account' and (d['cores'],d['memory'])!=tuple(map(str,ACCOUNT_RESOURCES[d['user']])):
        raise ValueError('资源与当前账号默认值不符，请重新选择模板并预览。')
    if len(d['project']) > 80 or re.search(r'[\x00-\x1f\x7f]', d['project']):
        raise ValueError('项目名最多 80 个字符，不得包含控制字符。')
    if not re.fullmatch(r'[^/\\\x00-\x1f\x7f]{1,220}\.(?:gjf|com)', d['file'], re.I):
        raise ValueError('仅支持 .gjf 和 .com 输入文件。')
    if not d['parent'] or len(d['parent']) > 512 or re.search(r'[\x00-\x1f\x7f]', d['parent']):
        raise ValueError('请选择存在的本人目录。')
    if (d['parent'].startswith('~') and d['parent'] != '~' and not d['parent'].startswith('~/')
            or any(p.startswith('.') for p in d['parent'].split('/'))):
        raise ValueError('请使用自己的主目录或远端实际路径，不能包含隐藏路径或 ..。')
    for k, bound, label in _NUMBERS:
        if not re.fullmatch(r'[1-9][0-9]{0,3}', d[k]) or int(d[k]) > bound:
            raise ValueError('%s应为 1 到 %d 的整数。' % (label, bound))
    stem, ext = d['file'].rsplit('.', 1)
    name = re.sub(r'[^a-zA-Z0-9_]+', '_', stem).strip('_')
    if not name or not name[0].isalpha():
        name = 'G' + name
    if name != stem or len(name) > 15:
        name = name[:9] + '_' + hashlib.sha256(d['file'].encode()).hexdigest()[:5]
    folder = 'LQ_' + nonce + '_' + name
    d.update(name=name, input=name + '.' + ext.lower(), folder=folder)
    if d.get('retryOf') and (d.get('pipeline') or d.get('schedule')):
        raise ValueError('重算只接受单项即时提交。')
    if d.get('schedule'):
        import dispatch
        dispatch.config(d)
    d['content'] = _input(d['content'], d['sync']!='0', int(d['cores']), int(d['memory']),
                          exact=d['sync']=='account')
    if d.get('pipeline'):
        import pipeline
        pipeline.prepare(d)
    try:
        d['script'] = _batch_script(d)
    except ValueError:
        raise ValueError('请核对队列和可执行文件。仅接受 g16 或以 /g16 结尾的绝对路径。')
    return d


def _tag(plan, issued):
    canonical = json.dumps([issued, plan], sort_keys=True, ensure_ascii=True)
    return hmac.new(_KEY, canonical.encode('ascii'), hashlib.sha256).hexdigest()


def prepare(data):
    """Preview without opening an SSH connection or changing any file."""
    nonce = secrets.token_hex(8)
    plan = _plan(data, nonce)
    issued = str(int(time.time()))
    return dict(plan, confirm='.'.join((issued, nonce, _tag(plan, issued))))


def _demo_submit(demo, d):
    user = d['user']
    try:
        parent = demo._path(user, d['parent'])
    except ValueError as exc:
        exc.not_sent = True
        raise
    workdir = posixpath.join(parent, d['folder'])
    path = posixpath.join(workdir, 'submit.pbs')
    with demo._lock:
        if parent not in demo._dirs or workdir in demo._dirs:
            exc = ValueError('演示目录不存在或已被使用。')
            exc.not_sent = True
            raise exc
        demo._dirs[workdir] = parent
        demo._files[path] = ('script', 'G16', d['name'])
        demo._files[posixpath.join(workdir, d['input'])] = ('file', 'G16', d['name'])
        j = demo._make_job(user, d['name'], 'G16', workdir, int(d['cores']))
        j.update(requestedMemory=int(d['memory']) * 1024, queue=d.get('queue') or 'batch')
        demo._jobs[user].append(j)
        return dict(user=user, name=d['name'], id=j['id'], path=path,
                    input=d['input'], workdir=workdir, log=j['stdout'])


def verified(data, managed=False):
    token = data.get('confirm', '')
    now = time.time()
    if not re.fullmatch(r'[0-9]{10}\.[a-f0-9]{16}\.[a-f0-9]{64}', token):
        raise ValueError('请重新预览参数并确认提交。')
    issued, nonce, signature = token.split('.')
    d = _plan(data, nonce)
    if not hmac.compare_digest(_tag(d, issued), signature):
        raise ValueError('提交内容已变动，请重新预览。')
    if not managed and not 0 <= now - int(issued) <= _EXPIRES:
        raise ValueError('预览已过期，请重新核对参数。')
    return d


def submit(account, data, demo=None, before_send=None, *, managed=False):
    """Managed inputs were approved in memory while their signatures were fresh."""
    d = verified(data, managed)
    if d['user'] != account.user or bool(d.get('schedule')) != managed:
        raise ValueError('账号或调度模式不匹配，请重新预览。')
    token = data['confirm']
    issued = token.split('.')[0]
    now = time.time()
    with _LOCK:
        for key in [k for k, expiry in _CONSUMED.items() if expiry < now]:
            del _CONSUMED[key]
        if token in _CONSUMED:
            raise ValueError('本次预览已经执行过，请先核对队列。')
        _CONSUMED[token] = int(issued) + _EXPIRES
    if before_send:
        before_send(d)
    if demo is not None:
        return _demo_submit(demo, d)
    remote = {k: v for k, v in d.items() if k not in ('file', 'project', 'sync', 'user', 'retryOf', 'resume', 'schedule')}
    return account.call('uploadSubmit', remote)

