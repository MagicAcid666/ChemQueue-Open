"""User-selected, versioned history ZIPs. Only confirmed previews can merge."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import tempfile
import threading
import time
import zipfile
import zlib

import profiles
import backup_records
import backup_store as store
import engine

_GATE=threading.Lock()
_LIMIT=256*1024**2
_FORMAT='ChemQueueOpen.backup.1'


def _choose(directory):
    import sys
    if sys.platform=='darwin':
        import mac_dialogs
        return mac_dialogs.choose('folder' if directory else 'file', title='ChemQueue · 本地记录备份')
    try:
        import tkinter as tk
        from tkinter import filedialog
        with engine.native._dialog_lock:
            root=tk.Tk()
            try:
                root.withdraw()
                root.attributes('-topmost',True)
                if directory:
                    return filedialog.askdirectory(parent=root,mustexist=True,title='ChemQueue · 选择记录备份目录')
                return filedialog.askopenfilename(parent=root,title='ChemQueue · 选择本地记录备份',
                                                  filetypes=[('ChemQueue 备份','*.zip')])
            finally:
                root.destroy()
    except Exception:
        raise ValueError('无法打开本机选择窗口，请在桌面版中操作。') from None


def _folder():
    return _choose(True)


def _pick():
    return _choose(False)


def _bad(*args):
    raise ValueError('文件不是完整的 ChemQueue 本地记录备份，请重新选择。')


def _unique(pairs):
    obj=dict(pairs)
    if len(pairs)!=len(obj):
        _bad()
    return obj


def _decode(raw):
    try:
        obj=json.loads(raw.decode('utf8'),object_pairs_hook=_unique,parse_constant=_bad)
    except ValueError:
        _bad()
    if not isinstance(obj,dict):
        _bad()
    return obj


def _encode(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf8')


def _read(path,demo):
    # No ZIP entry is extracted to disk. Hash and parse the same open file.
    with path.open('rb') as src:
        info=os.fstat(src.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0<info.st_size<=_LIMIT+1024**2:
            _bad()
        sha=hashlib.sha256()
        for block in iter(lambda:src.read(1024**2),b''):
            sha.update(block)
        with zipfile.ZipFile(src) as z:
            entries=z.infolist()
            if len(entries)!=2 or set(z.namelist())!={'manifest.json','records.json'}:
                _bad()
            for e in entries:
                limit=4096 if e.filename=='manifest.json' else _LIMIT
                if (e.flag_bits&1 or e.compress_type not in (zipfile.ZIP_DEFLATED,zipfile.ZIP_STORED)
                        or e.filename!=e.orig_filename or not 0<e.file_size<=limit):
                    _bad()
            manifest=_decode(z.read('manifest.json'))
            raw=z.read('records.json')
            if manifest!=dict(format=_FORMAT,size=len(raw),sha256=hashlib.sha256(raw).hexdigest()):
                raise ValueError('备份完整性校验失败，文件可能已损坏或被修改。')
        after=os.fstat(src.fileno())
        if (info.st_size,info.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
            raise ValueError('读取时文件发生变化，请重新选择备份。')
    doc=_decode(raw)
    if (set(doc)!={'demo','at','data','bindings'} or type(doc['at']) is not int or
            not 0<doc['at']<253402300800 or type(doc['demo']) is not bool):
        _bad()
    if doc['demo']!=demo:
        raise ValueError('演示和正式版的备份不能相互恢复。')
    if not isinstance(doc['bindings'],dict) or any(
            k not in profiles.BACKUP_PROFILES or profiles.binding(profiles.BACKUP_PROFILES[k])!=v
            for k,v in doc['bindings'].items()):
        raise ValueError('连接身份不符。请先恢复备份时使用的别名、服务器、端口、账号和调度模式。')
    data=doc['data']
    if not isinstance(data,dict) or not all(isinstance(row,list) and row and row[0] in doc['bindings']
                                             for row in data.get('tasks',[])):
        _bad()
    store.validate(data)
    return dict(path=str(path),sha256=sha.hexdigest(),size=info.st_size,at=doc['at'],
                stars=sum(bool(r[5].get('starred')) for r in data['tasks'])),data


def _transaction(db,work,write=False):
    with db.lock:
        con=db.db
        if con.in_transaction:
            raise ValueError('本机正在写入其他记录，请稍后再试。')
        con.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        try:
            result=work(con)
            if write:
                if con.execute('PRAGMA quick_check').fetchone()[0]!='ok':
                    raise ValueError('本地记录未通过完整性检查，恢复已撤回。')
                con.commit()
            return result
        finally:
            if con.in_transaction:
                con.rollback()


def _create(db,folder):
    data=_transaction(db,lambda con:store.extract(con,db.prefs.get('folder','')))
    now=int(time.time())
    raw=_encode(dict(at=now,demo=db.demo,data=data,bindings={k:profiles.binding(p) for k,p in profiles.BACKUP_PROFILES.items()}))
    if len(raw)>_LIMIT:
        raise ValueError('本机记录超出当前备份上限（解压后 256 MiB）。')
    manifest=_encode(dict(format=_FORMAT,size=len(raw),sha256=hashlib.sha256(raw).hexdigest()))
    target=folder/time.strftime('ChemQueueOpen-记录备份-%Y%m%d-%H%M%S.zip',time.localtime(now))
    fd,name=tempfile.mkstemp(dir=folder,prefix='.cq-backup-',suffix='.tmp')
    tmp=Path(name)
    identity=os.fstat(fd)
    try:
        with os.fdopen(fd,'wb') as dst:
            with zipfile.ZipFile(dst,'w',zipfile.ZIP_DEFLATED) as z:
                z.writestr('manifest.json',manifest)
                z.writestr('records.json',raw)
            dst.flush()
            os.fsync(dst.fileno())
        result,checked=_read(tmp,db.demo)
        if checked!=data or not os.path.samestat(tmp.lstat(),identity):
            raise ValueError('未能验证新备份，请更换目录后重试。')
        saved=engine._finish_download(tmp,target)
        return dict(result,path=str(saved),groups=store.totals(data))
    finally:
        try:
            if os.path.samestat(tmp.lstat(),identity):
                tmp.unlink()
        except FileNotFoundError:
            pass


def _exists(name,directory):
    # Avoid UNC, mapped drives, device names, links and cloud reparse points.
    p=Path(name)
    if not p.is_absolute() or '..' in p.parts or name.startswith(('\\\\','//')):
        return None
    if os.name=='nt':
        if (len(p.drive)!=2 or not p.drive[0].isalpha() or ':' in name[2:] or
                any(Path(part).is_reserved() for part in p.parts[1:]) or
                ctypes.windll.kernel32.GetDriveTypeW(p.anchor) not in (2,3,6)):
            return None
    try:
        for entry in [*reversed(p.parents),p]:
            st=entry.lstat()
            if stat.S_ISLNK(st.st_mode) or getattr(st,'st_file_attributes',0)&0x1400:
                return None
        return stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)
    except (FileNotFoundError,NotADirectoryError):
        return False
    except (ValueError,OSError):
        return None


def _paths(data):
    refs=[('下载目录',data['folder'])]
    for row in data['tasks']:
        log=row[5].get('autoLog') or {}
        refs.append(('星标日志',log.get('saved') or log.get('previousPath')))
    refs.extend(('复核包',p) for p in backup_records.attachments(data['extra']))
    issues=[]
    skipped=0
    end=time.monotonic()+2
    for n,(label,path) in enumerate(dict.fromkeys((l,p) for l,p in refs if p)):
        ok=_exists(path,label=='下载目录') if n<1000 and time.monotonic()<end else None
        if ok is False:
            issues.append(dict(label=label,path=path,reason='本机未找到对应目录或文件'))
        elif ok is None:
            skipped+=1
    return dict(missing=issues[:20],missingCount=len(issues),unchecked=skipped,
                warnings=['关联位置只检查是否存在，不验证文件内容。'] if issues or skipped else [])


def _preview(s,path):
    db=s.ledger
    meta,data=_read(path,db.demo)
    summary,stamp,_=_transaction(db,lambda c:store.merge(c,data))
    checks=_paths(data)
    token=''
    if summary['canRestore']:
        token=secrets.token_hex(24)
        s._backup_draft=(token,time.monotonic()+600,path,meta['sha256'],stamp)
    return dict(meta,**summary,**checks,token=token,live=sum(r[3] for r in data['tasks']))


def _restore(s,b):
    draft=getattr(s,'_backup_draft',None)
    s._backup_draft=None
    if (not draft or draft[1]<time.monotonic() or b.get('confirm')!='merge' or
            b.get('token')!=draft[0]):
        raise ValueError('预检已过期或尚未确认，请重新选择备份。')
    db=s.ledger
    meta,data=_read(draft[2],db.demo)
    if meta['sha256']!=draft[3]:
        raise ValueError('预检后备份文件已变化，已取消恢复。')
    def apply(con):
        summary,stamp,stars=store.merge(con,data,apply=True)
        if stamp!=draft[4]:
            raise ValueError('预检后待恢复的记录已变化，请重新核对。')
        return summary,set(stars)
    with db.lock:
        result,stars=_transaction(db,apply,True)
        for user,snap in list(s.cache.items()):
            for j in snap.get('jobs',[]):
                if (user,j['id'],j.get('runKey','')) in stars:
                    j.update(starred=True,restoredStar=True)
        # The open queue may be visible with automatic refresh turned off.
        return dict(result,updatedStars=sorted(stars))


def handle(s,op,b):
    keys={'op','token','confirm'} if op=='backupRestore' else {'op'}
    if set(b)!=keys or b.get('op')!=op:
        raise ValueError('请从本机设置选择备份文件。')
    if not _GATE.acquire(False):
        raise ValueError('正在备份或恢复，请稍后重试。')
    try:
        if op=='backupCreate':
            folder=_folder()
            return _create(s.ledger,Path(folder)) if folder else None
        if op=='backupPreview':
            s._backup_draft=None
            name=_pick()
            return _preview(s,Path(name)) if name else None
        if op=='backupRestore':
            return _restore(s,b)
        _bad()
    except (zipfile.BadZipFile,zlib.error,EOFError,OverflowError,RecursionError,UnicodeError,
            KeyError,IndexError,TypeError,NotImplementedError):
        _bad()
    except sqlite3.Error:
        raise ValueError('无法完成本机数据库操作。请检查磁盘空间，稍后重试。') from None
    except OSError:
        raise ValueError('文件读写失败，请核对位置、读写权限和剩余空间。') from None
    finally:
        _GATE.release()

