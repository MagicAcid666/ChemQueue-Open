"""Durable per-block journal. Only a held revision may mutate its own part."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time
from contextlib import contextmanager

BLOCK=3*1024*1024
SHA=re.compile('[0-9a-f]{64}')
ID=re.compile('[0-9a-f]{32}')


class Changed(ValueError):
    pass


class Superseded(ValueError):
    pass


def setup(db):
    with db.lock, db.db:
        if getattr(db,'_range_schema',False):
            return
        db.db.execute("""CREATE TABLE IF NOT EXISTS downloads(
            id TEXT PRIMARY KEY, u TEXT NOT NULL, updated REAL, data TEXT NOT NULL)""")
        db.db.execute("""CREATE TABLE IF NOT EXISTS download_blocks(
            id TEXT, pos INTEGER, sha TEXT NOT NULL, PRIMARY KEY(id,pos))""")
        db._range_schema=True


def rows(db,user):
    with db.lock:
        return [json.loads(r[0]) for r in db.db.execute(
            'SELECT data FROM downloads WHERE u=? ORDER BY updated DESC',(user,))]


def load(db,user,key):
    if not ID.fullmatch(key):
        raise ValueError('请选择下载记录。')
    with db.lock:
        record=db.db.execute('SELECT data FROM downloads WHERE id=? AND u=?',(key,user)).fetchone()
    if not record:
        raise ValueError('没有这个账号的下载记录，请切回原账号。')
    item=json.loads(record[0])
    if item['user']!=user or item['id']!=key:
        raise Changed('下载记录与账号不一致。')
    return item


@contextmanager
def change(db,item=None):
    # Serialize the short local updates, never hold SQLite during SSH or hashing.
    with db.lock,db.db:
        db.db.execute('BEGIN IMMEDIATE')
        if item is not None:
            current=load(db,item['user'],item['id'])
            if current['revision']!=item['revision']:
                raise Superseded('下载进度已改变，请重新核对。')
        yield


def store(db,item):
    item['revision']=item.get('revision',0)+1
    db.db.execute('INSERT OR REPLACE INTO downloads VALUES(?,?,?,?)',
                  (item['id'],item['user'],time.time(),json.dumps(item)))
    if item['state']=='complete':
        db.db.execute('DELETE FROM download_blocks WHERE id=?',(item['id'],))
        # Completed records are UI history only. Never remove completed files.
        db.db.execute("""DELETE FROM downloads WHERE id IN (
            SELECT id FROM downloads WHERE u=? AND json_extract(data,'$.state')='complete'
            ORDER BY updated DESC LIMIT -1 OFFSET 40)""",(item['user'],))


def _identity(st):
    if not st.st_ino:
        raise ValueError('此目录不支持可靠的文件身份核对，请改选本地磁盘。')
    result=[str(st.st_dev),str(st.st_ino)]
    if os.name=='nt':
        result.append(str(getattr(st,'st_birthtime_ns',st.st_ctime_ns)))
    return result


def directory(folder):
    if not folder or not Path(folder).is_absolute():
        raise ValueError('请选择有效的本地下载目录。')
    root=Path(folder).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('本地下载目录不存在。')
    return str(root),_identity(root.stat())


def root(item):
    path=Path(item['folder'])
    if directory(path)!=(str(path),item['rootId']):
        raise Changed('下载目录已移动或磁盘已更换，请恢复原目录。')
    return path


def space(item):
    free=shutil.disk_usage(root(item)).free
    occupied=item['done']
    if 'fileId' in item and occupied<item['size']:
        # A write may have reached disk before the journal commit. Its tail
        # already consumes space but is never trusted as downloaded progress.
        path=part(item)
        verify_path(item,path)
        length=path.lstat().st_size
        if occupied<=length<=min(occupied+BLOCK,item['size']):
            occupied=length
    return free,item['size']-occupied


def check_space(item):
    free,needed=space(item)
    if free<needed:
        raise ValueError('目标磁盘空间不足，请释放空间后继续。')


def part(item):
    if not ID.fullmatch(item['id']):
        raise Changed('临时文件标识无效。')
    return root(item)/('.cq-download-'+item['id']+'.part')


def identity(info):
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1
            or getattr(info,'st_file_attributes',0)&0x400):
        raise Changed('本地文件不是独立的普通文件，请手动核对。')
    return _identity(info)


def verify_path(item,path,fp=None):
    if (path.parent!=root(item) or identity(path.lstat())!=item['fileId']
            or fp is not None and identity(os.fstat(fp.fileno()))!=item['fileId']):
        raise Changed('本地文件已被替换，请手动核对。')


def create(db,item):
    path=part(item)
    with path.open('xb') as fp:
        item['fileId']=identity(os.fstat(fp.fileno()))
    try:
        with change(db):
            if any(x['path']==item['path'] and x['rootId']==item['rootId'] and x['state']!='complete'
                   for x in rows(db,item['user'])):
                raise ValueError('该文件已有下载任务，请从下载中心继续。')
            store(db,item)
    except Exception:
        verify_path(item,path)
        path.unlink()
        raise


def discard(db,item):
    with change(db,item):
        if item['state']!='complete':
            path=part(item)
            if os.path.lexists(path):
                verify_path(item,path)
                path.unlink()
        db.db.execute('DELETE FROM download_blocks WHERE id=?',(item['id'],))
        db.db.execute('DELETE FROM downloads WHERE id=?',(item['id'],))


def recheck(db,item,check):
    """Recover an incomplete write, then hash each committed block on disk."""
    path=part(item)
    verify_path(item,path)
    done=item['done']
    if done>item['size'] or done!=item['size'] and done%BLOCK:
        raise Changed('断点记录异常，无法续传。')
    with path.open('r+b',buffering=0) as fp:
        verify_path(item,path,fp)
        length=os.fstat(fp.fileno()).st_size
        if length<done or length>min(done+BLOCK,item['size']):
            raise Changed('临时文件长度与记录不符，请核对后重新下载。')
        if length>done:
            with change(db,item):
                verify_path(item,path,fp)
                fp.truncate(done)
                os.fsync(fp.fileno())
        for pos in range(0,done,BLOCK):
            check()
            with db.lock:
                saved=db.db.execute('SELECT sha FROM download_blocks WHERE id=? AND pos=?',
                                    (item['id'],pos)).fetchone()
            raw=fp.read(min(BLOCK,done-pos))
            if not saved or hashlib.sha256(raw).hexdigest()!=saved[0]:
                raise Changed('已下载块的 SHA-256 不匹配，请清理本次临时文件后重新下载。')
        verify_path(item,path,fp)


def append(db,item,raw,digest):
    pos=item['done']
    check_space(item)
    path=part(item)
    with change(db,item):
        verify_path(item,path)
        with path.open('r+b',buffering=0) as fp:
            verify_path(item,path,fp)
            if fp.seek(0,os.SEEK_END)!=pos or len(raw)!=min(BLOCK,item['size']-pos):
                raise Changed('本地文件长度或下载位置发生变化。')
            if fp.write(raw)!=len(raw):
                raise OSError('short write')
            os.fsync(fp.fileno())
            verify_path(item,path,fp)
        db.db.execute('INSERT INTO download_blocks VALUES(?,?,?)',(item['id'],pos,digest))
        item['done']=pos+len(raw)
        store(db,item)


def _stamp(info):
    # A Windows fstat and lstat can give st_ctime_ns different meanings
    # on Python 3.12. Compare the same creation clock used by _identity.
    clock=getattr(info,'st_birthtime_ns',info.st_ctime_ns) if os.name=='nt' else info.st_ctime_ns
    return info.st_size,info.st_mtime_ns,clock


def verify_file(item,path,expected,check):
    verify_path(item,path)
    h=hashlib.sha256()
    with path.open('rb') as fp:
        verify_path(item,path,fp)
        initial=_stamp(os.fstat(fp.fileno()))
        if initial[0]!=item['size']:
            raise Changed('本地文件长度不符，请核对后重新下载。')
        while True:
            check()
            data=fp.read(BLOCK)
            if not data:
                break
            h.update(data)
        verify_path(item,path,fp)
    if initial!=_stamp(path.lstat()) or h.hexdigest()!=expected:
        raise Changed('本地与远程文件的 SHA-256 不符，已停止交付，请重新下载。')
    return initial


def _after_move(item,path,before):
    # NTFS file tunneling may restore the previous name owner's birth time
    # during a rename. Only across the move, compare volume, file ID, size
    # and last write time, then pin the new birth time for all later checks.
    info=path.lstat()
    key=identity(info)
    if (path.parent!=root(item) or key[:2]!=item['fileId'][:2]
            or _stamp(info)[:2]!=before[:2]):
        raise Changed('本地文件在保存时发生变化，请手动核对。')
    item['fileId']=key
    return _stamp(info)


def _restore_part(item,path,finished,published):
    dest=Path(finished['saved'])
    try:
        verify_path(finished,dest)
        if _stamp(dest.lstat())!=published:
            raise Changed()
        # The part name may have been reused. Never replace it.
        if os.name=='nt':
            dest.rename(path)
        else:
            os.link(dest,path)
            if not dest.samefile(path) or _identity(dest.lstat())!=item['fileId']:
                raise Changed()
            dest.unlink()
        _after_move(item,path,published)
    except (OSError,ValueError):
        raise Changed('下载记录写入失败，无法安全恢复断点，请手动核对 '+str(dest)) from None


def moved_file(item):
    """A crash between final rename and COMMIT leaves a verified file, no part."""
    from engine import _download_targets, validate_result_name
    if not item.get('ready') or os.path.lexists(part(item)):
        return None
    if (item['done']!=item['size'] or not SHA.fullmatch(item['ready']['sha256'])
            or validate_result_name(item['path'].rsplit('/',1)[-1])!=item['name']):
        raise Changed('下载完成记录异常，请手动核对。')
    for dest in _download_targets(root(item)/item['name']):
        try:
            info=dest.lstat()
        except FileNotFoundError:
            continue
        if [str(info.st_dev),str(info.st_ino)]==item['fileId'][:2]:
            _after_move(item,dest,tuple(item['ready']['stamp']))
            return dest
    raise Changed('未找到原下载文件，请核对保存目录后移除记录。')


def recover(db,item,dest,check):
    # Never rename or delete a completed file during journal repair.
    digest=item['ready']['sha256']
    stamp=verify_file(item,dest,digest,check)
    with change(db,item):
        check()
        verify_path(item,dest)
        if _stamp(dest.lstat())!=stamp:
            raise Changed('保存的文件已改变，无法恢复记录。')
        finished=dict(item,saved=str(dest),sha256=digest,state='complete',
                      message='已恢复完成记录，SHA-256 校验通过')
        del finished['ready']
        store(db,finished)
    item.update(finished)


def publish(db,item,digest,stamp):
    from engine import _finish_download, validate_result_name
    path=part(item)
    if validate_result_name(item['path'].rsplit('/',1)[-1])!=item['name']:
        raise Changed('目标文件名与原记录不一致。')
    # Persist proof of verification before the only cross-resource operation.
    with change(db,item):
        item['ready']=dict(sha256=digest,stamp=stamp)
        store(db,item)
    # SQLite cannot roll back a rename. Keep the old revision and part name
    # recoverable until the transaction (including its COMMIT) has succeeded.
    published=None
    with db.lock:
        try:
            with change(db,item):
                verify_path(item,path)
                if _stamp(path.lstat())!=stamp:
                    raise Changed('本地文件在校验后已更改。')
                dest=_finish_download(path,root(item)/item['name'])
                if os.name!='nt':
                    path.unlink()
                finished=dict(item,saved=str(dest),sha256=digest,state='complete',
                              message='整份文件 SHA-256 校验通过')
                del finished['ready']
                published=_after_move(finished,dest,stamp)
                store(db,finished)
        except Exception:
            if published is not None:
                _restore_part(item,path,finished,published)
            raise
        item.update(finished)

