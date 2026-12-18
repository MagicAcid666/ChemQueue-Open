"""ChemQueue review archive v1. Standard library only, no extraction or networking.

Use a trusted copy of this file. The internal checksum list detects changes
against the manifest. An independent ZIP digest is needed to pin a whole bundle.
"""
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import struct
import time
import zipfile


_FORMAT='ChemQueue.review.1'
_CORE={'index.html','chart.svg','evidence.json','tables.csv','verify.py'}
_MANIFEST='manifest.json'
_ATTACHMENT=re.compile(r'attachments/A(0(?:0[1-9]|[1-5]\d|6[0-4]))\.(?:log|out|gout|xyz|cub|cube|fchk|fch|chg|txt)',re.ASCII)
_SHA=re.compile('[0-9a-f]{64}')
_BLOCK=1024**2
_BAD='复核包格式或文件清单异常，无法确认完整性。'
_CHANGED='文件或目录已更换，请重新选择并核对。'
_IO='无法读写复核包或附件，请检查文件位置、权限与磁盘空间。'


def _require(ok,reason=_BAD):
    if not ok:
        raise ValueError(reason)


def _check(cancelled):
    if cancelled is not None and cancelled.is_set():
        raise ValueError('已取消复核包操作。')


@contextmanager
def _errors():
    try:
        yield
    except (OSError,RuntimeError,zipfile.BadZipFile,zipfile.LargeZipFile,
            EOFError,UnicodeError,struct.error,OverflowError) as exc:
        raise ValueError(_IO if isinstance(exc,OSError) else _BAD) from None


def _names(names):
    seen=set()
    ids=set()
    for name in names:
        _require(isinstance(name,str) and name not in seen)
        if name not in _CORE:
            match=_ATTACHMENT.fullmatch(name)
            _require(match and match[1] not in ids)
            ids.add(match[1])
        seen.add(name)
    _require(_CORE.issubset(seen))


def _row(name,size,sha256):
    _require(type(size) is int and 0<size<2**63 and
             isinstance(sha256,str) and _SHA.fullmatch(sha256))
    return dict(name=name,size=size,sha256=sha256)


def manifest_bytes(manifest):
    _require(isinstance(manifest,dict) and set(manifest)=={'format','kind','files'}
             and manifest['format']==_FORMAT and manifest['kind'] in ('energy','wave'))
    rows=manifest['files']
    _require(isinstance(rows,list) and len(rows)<=len(_CORE)+64)
    for row in rows:
        _require(isinstance(row,dict) and set(row)=={'name','size','sha256'})
        _row(**row)
    _names(row['name'] for row in rows)
    return (json.dumps(manifest,sort_keys=True,indent=2)+'\n').encode('ascii')


def _parse(data):
    try:
        manifest=json.loads(data.decode('ascii'))
    except ValueError:
        raise ValueError(_BAD) from None
    # Also rejects duplicate JSON keys, extra data and non-canonical encodings.
    _require(manifest_bytes(manifest)==data)
    return manifest


def _path(path,folder=False):
    path=Path(path).absolute()
    _require(not str(path).startswith(('//','\\\\')) and path.resolve(strict=True)==path,_CHANGED)
    st=path.lstat()
    _require(not getattr(st,'st_file_attributes',0)&0x400,_CHANGED)
    if folder:
        _require(stat.S_ISDIR(st.st_mode),_CHANGED)
    return path


def _stamp(st):
    _require(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and
             not getattr(st,'st_file_attributes',0)&0x400,_CHANGED)
    # On Windows, Python 3.12 can report different st_ctime values for a path
    # and its open handle. The creation time remains comparable in both views.
    born=getattr(st,'st_birthtime_ns',st.st_ctime_ns) if os.name=='nt' else st.st_ctime_ns
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,born


def _snapshot(src):
    if isinstance(src,bytes):
        return
    _require(isinstance(src,Path))
    return _stamp(_path(src).lstat())


@contextmanager
def _reader(src,stamp):
    if isinstance(src,bytes):
        with io.BytesIO(src) as stream:
            yield stream
    else:
        _require(_snapshot(src)==stamp,_CHANGED)
        with src.open('rb') as stream:
            _require(_stamp(os.fstat(stream.fileno()))==stamp,_CHANGED)
            yield stream
            _require(_stamp(os.fstat(stream.fileno()))==stamp and _snapshot(src)==stamp,_CHANGED)


class _Meter:
    def __init__(self,total,cancelled,progress):
        self.total=total
        self.done=0
        self.cancelled=cancelled
        self.progress=progress

    def digest(self,src,size,name,dst=None,expected=None):
        h=hashlib.sha256()
        left=size
        while left:
            _check(self.cancelled)
            chunk=src.read(min(left,_BLOCK))
            _require(chunk,'文件内容被截断，请重新核对。')
            if dst:
                _require(dst.write(chunk)==len(chunk),_IO)
            h.update(chunk)
            left-=len(chunk)
            self.done+=len(chunk)
            if self.progress:
                self.progress(self.done,self.total,name)
        _check(self.cancelled)
        _require(not src.read(1),_CHANGED)
        result=h.hexdigest()
        _require(expected is None or result==expected,'SHA-256 校验失败，请核对 '+name)
        return result


class _Preview(dict):
    """Keep file identities in process, outside the serializable manifest."""


def describe(files,expected,kind,cancelled=None,progress=None):
    """Hash selected sources into a path-free, JSON-compatible checklist."""
    _check(cancelled)
    _names(files)
    _require(kind in ('energy','wave') and isinstance(expected,dict) and set(expected)<=set(files))
    _require(all(isinstance(h,str) and _SHA.fullmatch(h) for h in expected.values()))
    with _errors():
        manifest=_Preview(format=_FORMAT,kind=kind,files=[])
        stamps=manifest.stamps={k:_snapshot(v) for k,v in files.items()}
        sizes={k:len(v) if isinstance(v,bytes) else stamps[k][2] for k,v in files.items()}
        meter=_Meter(sum(sizes.values()),cancelled,progress)
        for name,src in files.items():
            with _reader(src,stamps[name]) as stream:
                digest=meter.digest(stream,sizes[name],name,expected=expected.get(name))
            manifest['files'].append(_row(name,sizes[name],digest))
        return manifest


def estimate(manifest):
    """Stored members use fixed ASCII names and no timestamps from the host."""
    size=central=0
    rows=[(r['name'],r['size']) for r in manifest['files']]
    rows.append((_MANIFEST,len(manifest_bytes(manifest))))
    for name,n in rows:
        # Python zipfile reserves 5% extra capacity for large streams.
        extra=16*(n>zipfile.ZIP64_LIMIT)+8*(size>zipfile.ZIP64_LIMIT)
        central+=46+len(name)+(4+extra if extra else 0)
        size+=30+len(name)+n+(20 if n*1.05>zipfile.ZIP64_LIMIT else 0)
    return size+central+22+(76 if size>zipfile.ZIP64_LIMIT else 0)


def _preflight(src,size):
    """Bound central directory allocation before handing input to ZipFile."""
    _require(size>=22 and src.read(4)==b'PK\x03\x04')
    src.seek(size-22)
    sig,disk,first,count,n,cd,offset,comment=struct.unpack('<4s4H2IH',src.read(22))
    _require(sig==b'PK\x05\x06' and disk==first==comment==0 and
             count==n and 6<=n<=70 and 0<cd<=16384)
    src.seek(size-42)
    fields=struct.unpack('<4sIQI',src.read(20))
    if fields[0]==b'PK\x06\x07':
        _require(fields[1:]==(0,size-98,1))
        src.seek(size-98)
        header=struct.unpack('<4sQ2H2I4Q',src.read(56))
        _require(header[:9]==(b'PK\x06\x06',44,45,45,0,0,count,count,cd))
        _require(header[9]+cd==size-98 and offset==min(header[9],0xffffffff))
    else:
        _require(offset+cd==size-22)


def _zip_members(src,z):
    infos=z.infolist()
    _require(6<=len(infos)<=70 and infos[-1].filename==_MANIFEST)
    _names(i.filename for i in infos[:-1])
    pos=0
    for item in infos:
        _require(item.orig_filename==item.filename and item.header_offset==pos
                 and item.file_size==item.compress_size and item.compress_type==zipfile.ZIP_STORED
                 and not item.flag_bits and not item.comment and item.date_time==(1980,1,1,0,0,0)
                 and item.external_attr==(stat.S_IFREG|0o644)<<16)
        # Only the numeric ZIP64 size/offset fields are allowed as extra data.
        if item.extra:
            _require(len(item.extra) in (12,20,28) and
                     item.extra[:4]==struct.pack('<HH',1,len(item.extra)-4))
        src.seek(pos)
        local=struct.unpack('<4s5H3I2H',src.read(30))
        _require(local[0]==b'PK\x03\x04' and local[2:7]==(0,0,0,33,item.CRC)
                 and local[9]==len(item.filename) and local[10] in (0,20))
        _require(src.read(local[9])==item.filename.encode('ascii'))
        if local[10]:
            _require(src.read(20)==struct.pack('<HHQQ',1,16,item.file_size,item.file_size))
        _require(local[7:9] in ((item.file_size,item.file_size),(0xffffffff,0xffffffff)))
        pos=src.tell()+item.file_size
    _require(pos==z.start_dir and 0<infos[-1].file_size<=32768)
    return {i.filename:i.file_size for i in infos}


def _verify_contents(sizes,opener,cancelled,progress,meter):
    with opener(_MANIFEST) as src:
        data=src.read(32769)
    _require(len(data)==sizes[_MANIFEST] and 0<len(data)<=32768)
    manifest=_parse(data)
    rows=manifest['files']
    _require(sizes=={_MANIFEST:len(data),**{r['name']:r['size'] for r in rows}},
             '清单与文件名或大小不符，请检查缺失及额外的文件。')
    if meter is None:
        meter=_Meter(sum(sizes.values()),cancelled,progress)
    meter.digest(io.BytesIO(data),len(data),_MANIFEST)
    for row in rows:
        name=row['name']
        with opener(name) as stream:
            meter.digest(stream,row['size'],name,expected=row['sha256'])
    return manifest


def _dir_index(root):
    """Limit traversal to the known attachment subdirectory, never follow links."""
    files={}
    for path in root.iterdir():
        if path.name=='attachments':
            _path(path,True)
            for file in path.iterdir():
                _require(len(files)<70)
                files['attachments/'+file.name]=_snapshot(file)
            _require(any(k.startswith('attachments/') for k in files))
        else:
            _require(len(files)<70)
            files[path.name]=_snapshot(path)
    _require(_MANIFEST in files)
    _names(k for k in files if k!=_MANIFEST)
    return files


def _verify_zip(stream,size,cancelled=None,progress=None,meter=None,with_digest=False):
    _preflight(stream,size)
    with zipfile.ZipFile(stream,'r') as archive:
        sizes=_zip_members(stream,archive)
        if with_digest:
            meter=_Meter(sum(sizes.values())+size,cancelled,progress)
        manifest=_verify_contents(sizes,archive.open,cancelled,progress,meter)
    if with_digest:
        stream.seek(0)
        return manifest,meter.digest(stream,size,'ZIP')
    return manifest


def verify(path,cancelled=None,progress=None,with_digest=False):
    """Check files in place. With digest return (manifest, ZIP SHA-256 or None)."""
    _check(cancelled)
    with _errors():
        path=_path(path)
        if path.is_dir():
            stamps=_dir_index(path)
            def opener(name):
                return _reader(path/name,stamps[name])
            manifest=_verify_contents({k:v[2] for k,v in stamps.items()},opener,cancelled,progress,None)
            _require(_dir_index(path)==stamps,_CHANGED)
            return (manifest,None) if with_digest else manifest
        stamp=_snapshot(path)
        with _reader(path,stamp) as stream:
            return _verify_zip(stream,stamp[2],cancelled,progress,with_digest=with_digest)


def _write(archive,name,src,size,meter,digest=None):
    info=zipfile.ZipInfo(name)
    info.create_system=3
    info.external_attr=(stat.S_IFREG|0o644)<<16
    info.file_size=size
    with archive.open(info,'w') as output:
        meter.digest(src,size,name,output,digest)


def _identity(path):
    st=path.lstat()
    return st.st_dev,st.st_ino


def export(folder,files,manifest,cancelled,progress):
    """Write to an exclusive same-directory file. Do not replace any existing path."""
    _check(cancelled)
    data=manifest_bytes(manifest)
    rows=json.loads(data)['files']
    _require(set(files)=={row['name'] for row in rows})
    total=estimate(manifest)
    meter=_Meter(2*(sum(r['size'] for r in rows)+len(data))+total,cancelled,progress)
    with _errors():
        folder=_path(folder,True)
        folder_id=_identity(folder)
        _require(shutil.disk_usage(folder).free>=total,'目标盘空间不足，请换用其他本机目录。')
        name=time.strftime('ChemQueue-review-%Y%m%d-')+secrets.token_hex(5)+'.zip'
        dest=folder/name
        temp=folder/('.cq-review-'+secrets.token_hex(12)+'.part')
        stamps={k:_snapshot(v) for k,v in files.items()}
        _require(getattr(manifest,'stamps',stamps)==stamps,_CHANGED)
        for row in rows:
            source=files[row['name']]
            n=len(source) if isinstance(source,bytes) else stamps[row['name']][2]
            _require(n==row['size'],_CHANGED)
        created=None
        try:
            with temp.open('xb') as out:
                created=_stamp(os.fstat(out.fileno()))[:2]
                with zipfile.ZipFile(out,'w',allowZip64=True) as archive:
                    for row in rows:
                        key=row['name']
                        with _reader(files[key],stamps[key]) as stream:
                            _write(archive,key,stream,row['size'],meter,row['sha256'])
                    _write(archive,_MANIFEST,io.BytesIO(data),len(data),meter)
                out.flush()
                os.fsync(out.fileno())
            _check(cancelled)
            stamp=_snapshot(temp)
            _require(stamp[:2]==created and stamp[2]==total,_CHANGED)
            with _reader(temp,stamp) as stream:
                verified=_verify_zip(stream,total,meter=meter)
                _require(manifest_bytes(verified)==data)
                stream.seek(0)
                digest=meter.digest(stream,total,name)
            _check(cancelled)
            _require(_identity(folder)==folder_id and _snapshot(temp)==stamp,_CHANGED)
            # NTFS rename refuses an occupied name. On POSIX use atomic create
            # via hard link and remove our own temporary directory entry only.
            if os.name=='nt':
                temp.rename(dest)
                created=None
            else:
                os.link(temp,dest)
            return dict(path=str(dest),sha256=digest,size=total)
        finally:
            if (created is not None and created[1] and _identity(folder)==folder_id
                    and os.path.lexists(temp) and _identity(temp)==created):
                temp.unlink()


def main():
    import argparse
    import sys
    parser=argparse.ArgumentParser(description='核对 ChemQueue 复核包，仅读取文件，不解压。')
    parser.add_argument('path',nargs='?',type=Path,default=Path(__file__).resolve().parent,
                        help='复核包 ZIP 或已解压的目录，默认使用脚本所在目录')
    parser.add_argument('sha256',nargs='?',help='从可信渠道另行获得的整个 ZIP 的 SHA-256')
    args=parser.parse_args()
    try:
        with _errors():
            path=_path(args.path)
            if args.sha256:
                _require(path.is_file() and _SHA.fullmatch(args.sha256.lower()),
                         '请指定 ZIP 和 64 位 SHA-256。')
                stamp=_snapshot(path)
                with _reader(path,stamp) as stream:
                    _Meter(stamp[2],None,None).digest(stream,stamp[2],'ZIP',expected=args.sha256.lower())
            manifest=verify(path)
            if args.sha256:
                _require(_snapshot(path)==stamp,_CHANGED)
        print('SHA-256 OK',manifest['kind'],len(manifest['files']))
        if not args.sha256:
            print('已核对内部清单。请另行比对整个 ZIP 的可信摘要以确认来源。')
    except ValueError as exc:
        print('FAILED',exc,file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
