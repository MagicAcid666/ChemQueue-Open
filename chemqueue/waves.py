"""Local wavefunction handoff. Only native picks and completed downloads mint input tokens."""
from collections import OrderedDict
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import threading
import time

from profiles import DATA as ROOT, local_tool

MULTI = local_tool('MULTIWFN','Multiwfn')
VMD = local_tool('VMD','vmd')
OUTPUT = ROOT / 'local' / 'wave'
SUFFIXES = ('.fch', '.fchk', '.cube', '.cub')
_AUTO = ('mo','density','esp')
_PICK = threading.Lock()
_LIMIT = 1024**3


def _pick():
    import sys
    if sys.platform=='darwin':
        import mac_dialogs
        return mac_dialogs.choose('file',title='ChemQueue · 选择波函数或格点文件')
    if not _PICK.acquire(False):
        raise ValueError('请先完成已打开的文件选择。')
    try:
        import tkinter as tk
        from tkinter import filedialog
        root=tk.Tk()
        try:
            root.withdraw()
            root.attributes('-topmost', True)
            return filedialog.askopenfilename(parent=root,title='ChemQueue · 选择波函数或格点文件',
                filetypes=[('波函数与格点文件',tuple('*'+s for s in SUFFIXES)),
                           ('Gaussian 格式化检查点',('*.fchk','*.fch')),('Cube 格点',('*.cube','*.cub'))])
        finally:
            root.destroy()
    except Exception:
        raise ValueError('无法打开本机文件选择窗口。') from None
    finally:
        _PICK.release()


def _stamp(path):
    st=path.lstat()
    if (not stat.S_ISREG(st.st_mode) or getattr(st,'st_file_attributes',0)&0x400
            or not 0<st.st_size<=_LIMIT):
        raise ValueError('请选择不超过 1 GiB 的本地普通文件。')
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)


def _inspect(path):
    if (not path.is_absolute() or path.suffix.lower() not in SUFFIXES
            or str(path).startswith(('\\\\','//')) or ':' in path.name):
        raise ValueError('请选择本地 .fchk、.fch、.cub 或 .cube 文件。')
    stamp=_stamp(path)
    with path.open('rb') as f:
        header=f.read(131072)
    if b'\0' in header or _stamp(path)!=stamp:
        raise ValueError('文件为二进制或读取期间发生变化，请重新选择。')
    kind='cube' if path.suffix.lower() in ('.cube','.cub') else 'fchk'
    lines=header.decode('ascii','replace').splitlines()
    if kind=='cube':
        try:
            count=abs(int(lines[2].split()[0]))
            for line in lines[2:6]:
                fields=line.split()
                if (len(fields)<4 or not int(fields[0]) or
                        not all(math.isfinite(float(x)) for x in fields[1:4])):
                    raise ValueError()
            if len(lines)<7:
                raise ValueError()
        except (IndexError,ValueError):
            raise ValueError('Cube 头部不完整，请核对格点文件。') from None
    else:
        atoms=re.search(rb'(?m)^Number of atoms\s+I\s+(\d+)\s*$',header)
        if not atoms or b'Atomic numbers' not in header:
            raise ValueError('未识别格式化检查点，请核对 formchk 输出。')
        count=int(atoms[1])
    if not 0<count<=100000:
        raise ValueError('无法确认文件中的原子数。')
    return dict(name=path.name,path=str(path),size=stamp[2],kind=kind,atoms=count),stamp


def _console(directory):
    env=dict(os.environ,Multiwfnpath=str(MULTI.parent))
    subprocess.Popen([str(MULTI),'input.fchk'],cwd=directory,env=env,
                     creationflags=subprocess.CREATE_NEW_CONSOLE,shell=False)


def _folder():
    for path in (OUTPUT.parent,OUTPUT):
        path.mkdir(exist_ok=True)
        if not path.is_dir() or path.resolve()!=path or getattr(path.lstat(),'st_file_attributes',0)&0x400:
            raise ValueError('波函数工作目录不能是链接。')
    folder=OUTPUT/(time.strftime('%Y%m%d-%H%M%S-')+secrets.token_hex(5))
    if not str(folder).isascii() or len(str(folder))>200:
        raise ValueError('请在较短的英文路径中运行 ChemQueue。')
    folder.mkdir()
    return folder


class Wave:
    def __init__(self,services):
        self.s=services
        self.lock=threading.RLock()
        self.sources=OrderedDict()
        from wavepath import WavePath
        self.path=WavePath(self)
        self.job=None
        self.thread=None
        self.cancel=threading.Event()

    def close(self):
        with self.lock:
            self.cancel.set()
            thread=self.thread
        if thread and thread is not threading.current_thread():
            thread.join(3)

    def select(self,path):
        if self.s.app.demo:
            cube=str(path).lower().endswith(('.cube','.cub'))
            info=dict(name='water.cub' if cube else 'water.fchk',path='演示样例',size=29434,
                      kind='cube' if cube else 'fchk',atoms=3)
            stamp=None
        else:
            info,stamp=_inspect(Path(path))
        with self.lock:
            token=secrets.token_hex(16)
            self.sources[token]=(info,stamp)
            while len(self.sources)>12:
                self.sources.popitem(last=False)
        return dict(info,token=token)

    def handle(self,op,b):
        if op=='wavePick':
            path='water.fchk' if self.s.app.demo else _pick()
            return self.select(path) if path else None
        with self.lock:
            if op=='waveStatus':
                return dict(multi=bool(self.s.app.demo or MULTI.is_file()),
                            vmd=bool(self.s.app.demo or VMD.is_file()),root=str(OUTPUT),
                            job=dict(self.job) if self.job else None)
            if op=='waveStart':
                return self._start(b)
            j=self.job
            if not j or b.get('id')!=j['id']:
                raise ValueError('分析记录已变化，请重新打开波函数面板。')
            if op=='waveCancel' and j['state']=='running' and j['mode'] in _AUTO:
                self.cancel.set()
                return True
            if self.s.app.demo:
                return True
            if j['state']=='running' or not j.get('folder'):
                raise ValueError('请等待本次分析完成。')
            folder=Path(j['folder'])
            if folder.parent!=OUTPUT or folder.resolve()!=folder or not folder.is_dir():
                raise ValueError('工作目录已变化，请重新选择文件。')
            if op=='waveFolder':
                from native import show_folder
                show_folder(folder)
                return True
            if op=='waveView' and j['state']=='done' and j['mode']!='interactive':
                import waveview
                waveview.launch(VMD,folder)
                return True
            raise ValueError('该操作当前不可用。')

    def _start(self,b):
        if self.s.stopped.is_set() or self.path.running() or (self.job and self.job['state']=='running'):
            raise ValueError('一次只运行一项自动分析，请稍后再试。')
        token=b.get('token')
        if token not in self.sources:
            raise ValueError('请重新选择文件。')
        info,stamp=self.sources[token]
        mode=b.get('mode')
        choices=('cube','density','mo') if info['kind']=='cube' else ('structure','interactive',*_AUTO)
        if mode not in choices or b.get('view') not in ('0','1'):
            raise ValueError('请选择与文件格式匹配的操作。')
        generate=info['kind']=='fchk' and mode in _AUTO
        view=mode!='interactive' and (not generate or b['view']=='1')
        orbital=0
        if generate and mode=='mo':
            if not re.fullmatch('[1-9][0-9]{0,5}',b.get('orbital','')):
                raise ValueError('请按 Multiwfn 编号输入一个正整数轨道号。')
            orbital=int(b['orbital'])
        try:
            iso=float(b.get('iso','0.001'))
        except ValueError:
            raise ValueError('请核对等值面数值。') from None
        if not 0<iso<=100:
            raise ValueError('请填写大于 0 且不超过 100 的等值面数值。')
        if not self.s.app.demo:
            if (generate or mode=='interactive') and not MULTI.is_file():
                raise ValueError('未找到 '+str(MULTI))
            if view and not VMD.is_file():
                raise ValueError('未找到 '+str(VMD))
            if _stamp(Path(info['path']))!=stamp:
                raise ValueError('文件已变化，请重新选择。')
        job=dict(id=secrets.token_hex(12),name=info['name'],mode=mode,time=int(time.time()),state='running',
                 orbital=orbital,iso=iso,folder='',files=[],message='正在准备输入副本…')
        self.job=job
        self.cancel=threading.Event()
        if self.s.app.demo:
            job.update(state='done',message='离线演示完成。未生成文件或启动外部程序。')
        else:
            self.thread=threading.Thread(target=self._work,args=(job,info,stamp,generate,view),
                                         name='ChemQueue-Wave',daemon=True)
            self.thread.start()
        return dict(job)

    def _work(self,j,info,stamp,generate,view):
        mode=j['mode']
        folder=None
        copied=None
        keep=mode=='interactive' or info['kind']=='cube'
        outcome='failed'
        message='本地分析未完成，请检查工作目录。'
        try:
            import waveview
            folder=_folder()
            with self.lock:
                j['folder']=str(folder)
            reserve=(64 if generate else 8)*1024**2
            if shutil.disk_usage(folder).free<info['size']+reserve:
                raise ValueError('工作盘剩余空间不足，请先腾出空间。')
            source=Path(info['path'])
            name='input.fchk' if info['kind']=='fchk' else {'cube':'input.cub','mo':'orbital.cub','density':'density.cub'}[mode]
            target=folder/name
            digest=hashlib.sha256()
            with source.open('rb') as src,target.open('xb') as dst:
                copied=target
                written=0
                while True:
                    if self.cancel.is_set():
                        raise ValueError('已取消。')
                    block=src.read(1024**2)
                    if not block:
                        break
                    written+=len(block)
                    if written>stamp[2]:
                        raise ValueError('文件大小已变化，请重新选择。')
                    dst.write(block)
                    digest.update(block)
            if written!=stamp[2] or _stamp(source)!=stamp:
                raise ValueError('输入在复制期间发生变化，请重新选择。')
            metadata=dict(name=info['name'],bytes=written,sha256=digest.hexdigest(),
                          mode=mode,orbital=j['orbital'] or None,isovalue=j['iso'],
                          generated=generate,started=j['time'])
            if generate:
                import wavecalc
                with self.lock:
                    j.update(message='Multiwfn 正在生成格点文件，较大体系可能需要数分钟。')
                wavecalc.generate(MULTI,folder,mode,j['orbital'],self.cancel)
            if self.cancel.is_set():
                raise ValueError('已取消。')
            if mode!='interactive':
                waveview.prepare(folder,mode,j['iso'])
            metadata['outputs']=sorted(f.name for f in folder.iterdir() if f.is_file() and (keep or f!=target))
            with (folder/'manifest.json').open('x',encoding='utf8') as f:
                json.dump(metadata,f,ensure_ascii=False,indent=2)
            with self.lock:
                if self.cancel.is_set():
                    raise ValueError('已取消。')
                if mode=='interactive':
                    _console(folder)
                    message='已请求打开 Multiwfn 交互窗口，后续操作请在新窗口完成。'
                elif view:
                    try:
                        waveview.launch(VMD,folder)
                        message='文件已准备好，已请求 VMD 打开视图。'
                    except (ValueError,OSError):
                        message='文件已生成，但 VMD 启动失败。可打开结果目录核对或重试。'
                else:
                    message='格点文件和 VMD 视图脚本已生成。'
                outcome='done'
        except ValueError as exc:
            message=str(exc)[:320]
        except OSError as exc:
            message='本地文件读写或程序启动失败，请检查路径、权限和空间。系统代码 '+str(exc.errno)
        except Exception:
            message='分析未完成，请检查文件格式及工作目录中的日志。'
        finally:
            if copied and not keep and folder:
                try:
                    if folder.resolve()==folder:
                        copied.unlink(missing_ok=True)
                except OSError:
                    message+=' 工作目录保留了输入副本。'
            files=[]
            if folder:
                try:
                    files=sorted(f.name for f in folder.iterdir() if f.is_file())
                except OSError:
                    pass
            with self.lock:
                if self.cancel.is_set() and outcome!='done':
                    outcome='cancelled'
                    message='分析已取消，已有输出请在工作目录核对。'
                j.update(state=outcome,files=files,message=message)
            if generate and not self.s.stopped.is_set():
                title={'done':'波函数分析完成','cancelled':'波函数分析已取消','failed':'波函数分析未完成'}[outcome]
                try:
                    self.s.ledger.alert(title,info['name']+' · '+message)
                    if self.s.ledger.prefs.get('notify'):
                        self.s.push(title,info['name']+' · '+message)
                except Exception:
                    pass

