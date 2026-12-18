"""Local, bounded read-only budget: never open a remote connection or mutate a part."""
from collections import defaultdict, deque
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import stat
import time

import batch
from connection import ROOT
from files_remote import _RF_LOG, _RF_DATA, _RF_PRIVATE
import range_store

_MIB=2**20
_MAX_BYTES=512*_MIB
_MAX_FILES=3000
_SUFFIXES={'.log','.out','.gout','.fchk','.fch','.chk','.gjf','.com','.xyz','.mol',
           '.mol2','.inp','.molden','.wfn','.wfx','.cube','.cub','.sdf','.pdb','.gbw','.hess'}
_UNSAFE=0x400|0x1000|0x40000|0x400000  # reparse point, offline, recall on open or data access


def _check(valid):
    if not valid:
        raise ValueError('请核对输入文件数、空间预算与目标账号。')


def _files(raw, steps):
    _check(isinstance(raw,str) and len(raw)<=80000)
    try:
        files=json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        raise ValueError('请重新选择输入文件。') from None
    _check(isinstance(files,list) and len(files)<=50)
    planned=set()
    for f in files:
        _check(isinstance(f,dict) and set(f)=={'name','size','sha'})
        name=f['name']
        _check(isinstance(name,str) and re.fullmatch(r'[^/\\:\x00-\x1f\x7f\ud800-\udfff]{1,220}\.(?:gjf|com)',name,re.I)
               and type(f['size']) is int and 1<=f['size']<=262144
               and isinstance(f['sha'],str) and range_store.SHA.fullmatch(f['sha']))
        # Same basename generation as batch._plan. Custom %Chk names may differ.
        stem=name.rsplit('.',1)[0]
        base=re.sub(r'[^a-zA-Z0-9_]+','_',stem).strip('_')
        if not base or not base[0].isalpha():
            base='G'+base
        if base!=stem or len(base)>15:
            base=base[:9]+'_'+hashlib.sha256(name.encode()).hexdigest()[:5]
        planned.update((name.lower(),base.lower()+'.'+name.rsplit('.',1)[1].lower(),base.lower()+'.log'))
        for stage in ([''] if steps==1 else ['.opt','.freq','.sp'][:steps]):
            planned.update(base.lower()+stage+ext for ext in ('.log','.chk','.fchk'))
            if stage in ('.freq','.sp'):
                planned.add(base.lower()+stage+'.gjf')
    return files,planned


def _remote(snapshot, parent, need, last):
    # Always use the account's own last observation. A failed poll is not free space.
    disks=snapshot.get('disks') or []
    at=snapshot.get('observed')
    fresh=isinstance(at,(float,int)) and 0<=time.time()-at<300 and last==at
    home=next((d['path'] for d in disks if d.get('name')=='home'),None)
    if parent=='~' or parent.startswith('~/'):
        parent=home+parent[1:] if home else ''
    data=dict(path='',observed=at,free=None,remaining=None,current=fresh,exact=False)
    if not parent.startswith('/') or '..' in parent.split('/') or parent.startswith('//'):
        return data
    path=posixpath.normpath(parent)
    matches=[d for d in disks if d.get('path','').startswith('/') and
             (path==d['path'] or path.startswith(d['path'].rstrip('/')+'/'))]
    if matches:
        base=max(matches,key=lambda d:len(d['path']))
        data.update(path=base['path'],exact=path==base['path'])
        if fresh and type(base.get('free')) is int and base['free']>=0:
            data.update(free=base['free'],remaining=base['free']-need)
    return data


def _local(path):
    if not path:
        raise ValueError
    folder=Path(path)
    if not folder.is_absolute() or (os.name=='nt' and folder.drive.startswith('\\\\')):
        raise ValueError('非本机绝对路径。')
    real=folder.resolve(strict=True)
    if (os.name=='nt' and real.drive.startswith('\\\\')) or not real.is_dir():
        raise ValueError('目录不可用。')
    return real


def _journal(s):
    with s.ranges.lock:
        active=set(s.ranges.active)
    with s.ledger.lock:
        db=s.ledger.db
        rows=[]
        bad=0
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='downloads'").fetchone():
            for jobid,user,data in db.execute('SELECT id,u,data FROM downloads ORDER BY updated DESC'):
                try:
                    item=json.loads(data)
                    if (not isinstance(item,dict) or item.get('id')!=jobid or item.get('user')!=user
                            or user not in batch.ACCOUNT_RESOURCES or not range_store.ID.fullmatch(jobid)
                            or not all(isinstance(item.get(k),str) for k in ('name','folder','state'))
                            or not all(type(item.get(k)) is int for k in ('size','done'))
                            or not 0<=item['done']<=item['size']<=2**53-1):
                        raise ValueError
                except (ValueError, RecursionError, TypeError):
                    bad+=1
                    continue
                rows.append(item)
    return rows,active,bad


def _empty_scan():
    return dict(checked=0,hashed=0,ignored=0,partial=False,groups=[],found=0)


def _stamp(path):
    st=path.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size<=0 or
            getattr(st,'st_file_attributes',0)&_UNSAFE):
        raise ValueError
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns


def _scan(folder,completed,files,planned):
    """Inspect only result file types in the configured tree and named download receipts."""
    result=_empty_scan()
    start=time.monotonic()
    by_size=defaultdict(list)
    by_name=defaultdict(list)
    by_digest=defaultdict(list)
    counted=set()
    candidates=0
    def add(path):
        name=path.name
        is_result=(_RF_LOG.search(name) and (not name.lower().endswith('.txt') or
                   _RF_LOG.search(name[:-4]) or name.lower().endswith('.com.txt')))
        if (name.startswith('.') or _RF_PRIVATE.search(name) or not
                (path.suffix.lower() in _SUFFIXES or is_result or _RF_DATA.search(name))):
            result['ignored']+=1
            return
        stamp=_stamp(path)
        key=stamp[:2] if stamp[1] else str(path)
        if key in counted:
            return
        counted.add(key)
        by_name[path.name.lower()].append(str(path))
        by_size[stamp[2]].append((path,stamp))
        result['checked']+=1
    for f in files:
        ref='本批输入 · '+f['name']
        by_digest[f['sha']].append(ref)
    for item in completed:
        try:
            directory=_local(item['folder'])
            saved=Path(item['saved'])
            if directory!=saved.parent:
                raise ValueError
            range_store.verify_path(item,saved)
            add(saved)
        except (KeyError,OSError,ValueError,TypeError,RuntimeError):
            result['ignored']+=1
    todo=deque()
    if folder and folder!=Path(folder.anchor):
        todo.append((folder,0))
    else:
        result['partial']=True
    while todo:
        directory,depth=todo.popleft()
        try:
            if directory.resolve(strict=True)!=directory or not directory.is_dir():
                result['ignored']+=1
                continue
            with os.scandir(directory) as entries:
                for entry in entries:
                    candidates+=1
                    if candidates>_MAX_FILES or time.monotonic()-start>2:
                        todo.clear()
                        result['partial']=True
                        break
                    if entry.name.startswith('.'):
                        continue
                    try:
                        st=entry.stat(follow_symlinks=False)
                        if stat.S_ISLNK(st.st_mode) or getattr(st,'st_file_attributes',0)&_UNSAFE:
                            result['ignored']+=1
                            continue
                        path=Path(entry.path)
                        if stat.S_ISDIR(st.st_mode):
                            if depth<8:
                                todo.append((path,depth+1))
                            else:
                                result['partial']=True
                        elif stat.S_ISREG(st.st_mode):
                            add(path)
                    except (OSError,ValueError):
                        result['ignored']+=1
        except (OSError,ValueError,RuntimeError):
            result['ignored']+=1
    budget=_MAX_BYTES
    sizes={f['size'] for f in files}
    for size,rows in sorted(by_size.items()):
        if len(rows)==1 and size not in sizes:
            continue
        for path,stamp in rows:
            if size>budget or time.monotonic()-start>5:
                result['partial']=True
                continue
            budget-=size
            try:
                if path.resolve(strict=True)!=path or _stamp(path)!=stamp:
                    raise ValueError
                h=hashlib.sha256()
                with path.open('rb') as f:
                    held=os.fstat(f.fileno())
                    if (held.st_dev,held.st_ino,held.st_size)!=stamp[:3]:
                        raise ValueError
                    left=size
                    while left:
                        if time.monotonic()-start>5:
                            result['partial']=True
                            raise ValueError
                        chunk=f.read(min(left,_MIB))
                        if not chunk:
                            raise ValueError
                        h.update(chunk)
                        left-=len(chunk)
                if _stamp(path)!=stamp:
                    raise ValueError
                by_digest[h.hexdigest()].append(str(path))
                result['hashed']+=1
            except (OSError,ValueError,RuntimeError):
                result['ignored']+=1
    def note(label,paths,digest=''):
        result['found']+=1
        if len(result['groups'])<50:
            result['groups'].append(dict(label=label,paths=paths[:10],n=len(paths),sha=digest))
    for digest,paths in by_digest.items():
        if len(paths)>1:
            note('内容相同',paths,digest)
    for name,paths in by_name.items():
        if len(paths)>1 or name in planned:
            note('本批同名文件' if name in planned else '同名文件',paths)
    return result


def _local_budget(folder,journal,active,files,planned,output,scan):
    volumes={}
    parts=[]
    completed=[]
    root=None
    def volume(directory):
        dev=directory.stat().st_dev
        if dev not in volumes:
            volumes[dev]=dict(disk=directory.anchor,labels=[],free=shutil.disk_usage(directory).free,
                              parts=0,pending=0,result=0,unknown=0)
        return volumes[dev]
    try:
        root=_local(folder)
        dl=volume(root)
        dl['labels'].append('默认下载目录')
        dl['result']=output
    except (OSError,ValueError,RuntimeError):
        root=None
    try:
        volume(_local(ROOT))['labels'].append('程序所在盘')
    except (OSError,ValueError,RuntimeError):
        pass
    for item in journal:
        if item['state']=='complete':
            completed.append(item)
            continue
        row=dict(name=item['name'],folder=item['folder'],user=item['user'],state='unverified',
                 occupied=None,remaining=None,done=item['done'])
        parts.append(row)
        vol=None
        try:
            folder=_local(item['folder'])
            vol=volume(folder)
            part=range_store.part(item)
            range_store.verify_path(item,part)
            size=part.lstat().st_size
            row['occupied']=size
            vol['parts']+=size
            if item['state']=='blocked':
                row['state']='blocked'
                # This source must be rechecked. Its previous length is not
                # a reliable size estimate for a replacement download.
                vol['unknown']+=1
            elif (item['state'] not in ('running','paused','new')
                  or not item['done']<=size<=min(item['done']+range_store.BLOCK,item['size'])
                  or (item['done']!=item['size'] and item['done']%range_store.BLOCK)):
                vol['unknown']+=1
            else:
                row['state']='running' if item['id'] in active else 'paused'
                row['remaining']=item['size']-item['done']
                # An interrupted block still occupies disk. A later resume must
                # retransmit it, but only the net file growth needs more space.
                vol['pending']+=item['size']-size
        except (OSError,ValueError,TypeError,KeyError,RuntimeError):
            if vol:
                vol['unknown']+=1
    for row in volumes.values():
        # Free space already excludes bytes held by a partial download.
        row['remaining']=row['free']-row['pending']-row['result']
    return dict(local=str(root) if root else '',volumes=list(volumes.values()),parts=parts,
                complete=len(completed),scan=_scan(root,completed,files,planned) if scan else None)


def _demo(output,scan):
    # Entirely synthetic, including drives and duplicate filenames.
    volume=dict(disk='Demo',labels=['默认下载目录','程序所在盘'],free=8*1024*_MIB,
                parts=256*_MIB,pending=768*_MIB,result=output,unknown=0,
                remaining=8*1024*_MIB-768*_MIB-output)
    row=dict(user='Beta',name='demo.chk',folder='Demo/Downloads',state='paused',
             occupied=volume['parts'],done=volume['parts'],remaining=volume['pending'])
    demo=dict(_empty_scan(),checked=4,hashed=4,found=2,groups=[
        dict(label='内容相同',paths=['A/示例.log','B/示例副本.log'],n=2,sha=''),
        dict(label='同名文件',paths=['A/示例.chk','B/示例.chk'],n=2,sha='')])
    return dict(local='Demo/Downloads',volumes=[volume],parts=[row],complete=4,scan=demo if scan else None)


def budget(services,b):
    user=b.get('user')
    parent=b.get('parent','~')
    _check(isinstance(user,str) and user in batch.ACCOUNT_RESOURCES and isinstance(parent,str) and len(parent)<=512)
    _check(not set(b)-{'op','user','parent','steps','parallel','result','scratch','files','scan'})
    def integer(key,maximum,zero=False):
        n=b.get(key,'')
        _check(isinstance(n,str) and re.fullmatch('[0-9]{1,7}',n) and int(not zero)<=int(n)<=maximum)
        return int(n)
    steps,parallel=integer('steps',3),integer('parallel',50)
    result,scratch=integer('result',1048576),integer('scratch',1048576,True)
    _check(b.get('scan','0') in ('0','1'))
    scan=b.get('scan')=='1'
    files,planned=_files(b.get('files','[]'),steps)
    count=len(files)
    output=count*steps*result*_MIB
    ephemeral=min(parallel,count)*scratch*_MIB
    inputs=sum(f['size'] for f in files)
    need=output+ephemeral+inputs
    ledger=services.ledger
    with ledger.lock:
        snap=services.cache.get(user,{})
        last=services.last.get(user)
        folder=ledger.prefs.get('folder')
    remote=_remote(snap,parent,need,last)
    if ledger.demo:
        local=_demo(output,scan)
        bad=0
    else:
        rows,active,bad=_journal(services)
        local=_local_budget(folder,rows,active,files,planned,output,scan)
    return dict(local,user=user,demo=bool(ledger.demo),count=count,steps=steps,parallel=min(count,parallel),
                input=inputs,output=output,scratch=ephemeral,needed=need,remote=remote,quota=None,unread=bad)

