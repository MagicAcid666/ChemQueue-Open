"""Local-only connection profiles. An immutable alias is the ledger partition key."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading

def _data_root():
    parent=os.environ.get('CHEMQUEUE_OPEN_DATA_PARENT')
    if not parent:
        if os.name=='nt':
            parent=os.environ.get('LOCALAPPDATA') or Path.home()/'AppData'/'Local'
        elif sys.platform=='darwin':
            parent=Path.home()/'Library'/'Application Support'
        else:
            parent=os.environ.get('XDG_DATA_HOME') or Path.home()/'.local'/'share'
    base=Path(parent).expanduser()
    if not base.is_absolute():
        raise ValueError('本地数据目录必须是绝对路径。')
    return base/'ChemQueueOpen'

DATA=_data_root()
CONFIG=DATA/'connections.json'
# BACKUP_PROFILES includes inactive connections for local identity checks only.
# Never use it for network access, polling, automatic login or submission.
BACKUP_PROFILES={}
PROFILES={}
HOSTS={}
RESOURCES={}
LOCK=threading.RLock()
_RESERVED={'constructor','prototype','tostring','valueof','isprototypeof','hasownproperty','tolocalestring',
           'propertyisenumerable','con','prn','aux','nul','clock','undefined','null','true','false','all'}
_FIELDS={'id','username','host','port','scheduler','authMode','keyFile','cores','memory','queue','autoConnect','executable','enabled','legacyHostRSA'}

def require(ok,message='配置无效，请核对输入。'):
    if not ok:
        raise ValueError(message)

def _int(x,lo,hi):
    require(type(x) is int and lo<=x<=hi,'端口、核数或内存超出有效范围。')
    return x

def validate(entry):
    require(isinstance(entry,dict) and set(entry)<=_FIELDS,'配置中包含不支持的字段。密码不能写入配置。')
    p=dict(port=22,scheduler='pbs',authMode='key',keyFile='',cores=4,memory=4,queue='',
           executable='g16',autoConnect=False,enabled=True,legacyHostRSA=False)
    p.update(entry)
    require(all(type(p.get(k)) is str and len(p[k])<=1024 and
                not re.search(r'[\x00-\x1f\x7f\ud800-\udfff]',p[k])
                for k in _FIELDS-{'port','cores','memory','autoConnect','enabled','legacyHostRSA'}))
    alias=p['id']
    require(re.fullmatch('[A-Za-z][A-Za-z0-9_-]{0,23}',alias) and alias.lower() not in _RESERVED and
            not re.fullmatch(r'(?i)(com|lpt)[0-9]',alias),'别名请用字母开头的 1–24 位英文、数字、下划线或短横线，避开系统保留名。')
    host=p['host'].lower()
    require('%' not in host and 1<=len(host)<=253,'请核对服务器地址。')
    try:
        host=str(ipaddress.ip_address(host))
    except ValueError:
        require(not re.fullmatch(r'[0-9.]+',host) and all(re.fullmatch(
            '[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',s) for s in host.split('.')),
            '地址请填写主机名或 IP，端口单独填写。')
    p['host']=host
    require(re.fullmatch('[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,63}',p['username']),'请核对 SSH 登录名。')
    require(p['scheduler'] in ('pbs','slurm','files') and p['authMode'] in ('key','keyBuiltin','password'))
    require(type(p['autoConnect']) is bool and type(p['enabled']) is bool and type(p['legacyHostRSA']) is bool)
    _int(p['port'],1,65535)
    _int(p['cores'],1,1024)
    _int(p['memory'],1,8192)
    require(not p['queue'] or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,30}',p['queue']),'队列名只能包含字母、数字、下划线或短横线。')
    require(p['executable']=='g16' or len(p['executable'])<=250 and re.fullmatch(
        r'/(?:[A-Za-z0-9_][A-Za-z0-9_.+-]*/)*g16',p['executable']),'请输入 g16 或其绝对路径。')
    path=p['keyFile']
    require(not path or (p['authMode'] in ('key','keyBuiltin') and Path(path).is_absolute() and not path.startswith(('\\\\','//'))
            and not re.search(r'[%$"]',path)), '密钥只接受本机绝对路径，留空可使用默认密钥。')
    return p

def binding(p):
    return hashlib.sha256(json.dumps([p[k] for k in ('id','host','port','username','scheduler')],
                                     ensure_ascii=True,separators=(',',':')).encode()).hexdigest()

def _revision(b):
    return hashlib.sha256(b).hexdigest()

def read():
    data={'profiles':[],'bindings':{}}
    if not os.path.lexists(CONFIG):
        return data,_revision(b'')
    require(CONFIG.is_file() and not CONFIG.is_symlink() and CONFIG.stat().st_size<512*1024,
            '无法安全读取连接配置。')
    raw=CONFIG.read_bytes()
    try:
        data=json.loads(raw)
        require(set(data)=={'profiles','bindings'} and isinstance(data['bindings'],dict)
                and isinstance(data['profiles'],list) and len(data['profiles'])<=32)
        data['profiles']=[validate(p) for p in data['profiles']]
        require(len({p['id'].casefold() for p in data['profiles']})==len(data['profiles']))
        for p in data['profiles']:
            require(data['bindings'].get(p['id'].casefold())==binding(p),
                    '服务器身份和历史绑定不一致，请还原配置或使用新别名。')
    except (KeyError,TypeError,UnicodeError,json.JSONDecodeError):
        raise ValueError('连接配置损坏。请先还原本地配置。') from None
    return data,_revision(raw)

def save(op,body):
    with LOCK:
        data,revision=read()
        require(body.get('revision')==revision,'连接列表已更新，请重新载入页面。')
        items={p['id']:p for p in data['profiles']}
        if op=='profileSelect':
            try:
                chosen=json.loads(body.get('selected',''))
            except ValueError:
                raise ValueError('请选择要启用的服务器。') from None
            require(isinstance(chosen,list) and chosen and all(type(k) is str and k in items for k in chosen),
                    '请至少启用一台已配置的服务器。')
            for k,p in items.items():
                p['enabled']=k in chosen
        elif op=='profileDelete':
            k=body.get('id')
            require(k in items)
            items.pop(k)
        else:
            try:
                p=validate(json.loads(body.get('profile','')))
            except json.JSONDecodeError:
                raise ValueError('连接格式无效。') from None
            k=p['id']
            require(data['bindings'].setdefault(k.casefold(),binding(p))==binding(p),
                    '别名已经绑定过其他服务器、登录名或调度器，请为新连接使用不同别名。')
            require(k in items or len(items)<32,'最多可同时配置 32 个连接。')
            if k in items:p['enabled']=items[k]['enabled']
            items[k]=p
        data['profiles']=list(items.values())
        raw=json.dumps(data,indent=2,ensure_ascii=False).encode('utf8')
        require(len(raw)<512*1024)
        DATA.mkdir(mode=0o700,parents=True,exist_ok=True)
        temp=DATA/('.connections-'+secrets.token_hex(12))
        with os.fdopen(os.open(temp,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'wb') as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        try:
            temp.replace(CONFIG)
        finally:
            if temp.exists():temp.unlink()
        return _revision(raw)

def activate(demo=False):
    with LOCK:
        if demo:
            items=[validate(dict(id=alias,host=alias.lower()+'.example.org',username='researcher',
                                 cores=cores,memory=8)) for alias,cores in [('Alpha',8),('Beta',16)]]
        else:
            items=read()[0]['profiles']
        for collection in (PROFILES,HOSTS,RESOURCES,BACKUP_PROFILES):collection.clear()
        for p in items:
            BACKUP_PROFILES[p['id']]=p
            if not p['enabled']:continue
            key=p['id']
            PROFILES[key]=p
            HOSTS[key]=p['host']
            RESOURCES[key]=(p['cores'],p['memory'])

def queue_scheduler(alias,*,backup=False):
    kind=(BACKUP_PROFILES if backup else PROFILES).get(alias,{}).get('scheduler')
    require(kind in ('pbs','slurm'),'请选择 PBS 或 Slurm 连接。')
    return kind

def script_name(alias,*,backup=False):
    return 'submit.'+queue_scheduler(alias,backup=backup)

def job_key(alias,ident,*,backup=False):
    if queue_scheduler(alias,backup=backup)=='slurm':
        from slurm_remote import _SLURM_ID
        require(isinstance(ident,str) and _SLURM_ID.fullmatch(ident),'Slurm 作业 ID 无效。')
        return ident
    from pbs import _pbs_key
    return _pbs_key(ident)

def local_tool(env, fallback):
    val=os.environ.get('CHEMQUEUE_OPEN_'+env,'')
    if val and Path(val).is_absolute():
        return Path(val)
    return DATA/'unconfigured'/fallback

