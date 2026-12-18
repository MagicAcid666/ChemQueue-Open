"""Local evidence export. No SSH, database dump, arbitrary paths or active viewer."""
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time
import unicodedata

import review_zip as archive
import review_wave as wave

_CORE={'index.html':'离线复核报告','chart.svg':'脱敏图形','evidence.json':'数值、来源与处理依据',
       'tables.csv':'可筛选的明细表','verify.py':'离线校验工具','manifest.json':'文件清单与 SHA-256'}
_BUSY='当前已有复核包操作，请先查看进度。'
_STALE='复核内容已变化，请重新预览。'
_PICK=threading.Lock()


def _pick(logs=False):
    import sys
    if sys.platform=='darwin':
        import mac_dialogs
        return mac_dialogs.choose('files' if logs else 'file',title='ChemQueue · 选择原始日志' if logs else 'ChemQueue · 选择复核包')
    if not _PICK.acquire(False):
        raise ValueError('请先关闭已打开的选择窗口。')
    try:
        import tkinter as tk
        from tkinter import filedialog
        root=tk.Tk()
        try:
            root.withdraw()
            root.attributes('-topmost',True)
            if logs:
                return filedialog.askopenfilenames(parent=root,title='ChemQueue · 选择与来源摘要相符的原始日志',
                         filetypes=[('计算日志',('*.log','*.out','*.gout'))])
            return filedialog.askopenfilename(parent=root,title='ChemQueue · 选择待校验的 ZIP',
                                               filetypes=[('ChemQueue 复核包','*.zip')])
        finally:
            root.destroy()
    except Exception:
        raise ValueError('无法打开本机选择窗口，请在桌面版中操作。') from None
    finally:
        _PICK.release()


def _choose(initial):
    import engine
    if engine.native:
        return engine.native.choose_folder(initial)
    raise ValueError('请使用桌面版选择目标目录。')


def _cell(value):
    if isinstance(value,str):
        check=unicodedata.normalize('NFKC',value)
        if re.match(r'^[\s\x00-\x1f\u200b-\u200f\ufeff]*[=+\-@]',check):
            return "'"+value
    return value


def _csv(tables):
    stream=io.StringIO(newline='')
    w=csv.writer(stream)
    width=max(len(t['columns']) for t in tables)
    w.writerow(['表格','行号']+['取值 '+str(i+1) for i in range(width)])
    for t in tables:
        for i,row in enumerate([t['columns'],*t['rows']]):
            if len(row)!=len(t['columns']):
                raise ValueError('复核表格长度不符，未生成文件。')
            w.writerow([_cell(t['title']),i or '字段',*map(_cell,row),*(['']*(width-len(row)))])
    return stream.getvalue().encode('utf-8-sig')


def _local(path):
    p=Path(path)
    if (not p.is_absolute() or str(p).startswith(('//','\\\\')) or ':' in p.name
            or p.resolve(strict=True)!=p):
        raise ValueError('请使用本机原始文件，不支持链接或网络位置。')
    st=p.lstat()
    if (not stat.S_ISREG(st.st_mode) or getattr(st,'st_file_attributes',0)&0x400
            or st.st_nlink!=1 or not st.st_size):
        raise ValueError('所选文件不是有效的普通文件。')
    return st.st_size


def _option(label,src,digest=None):
    if isinstance(src,bytes):
        size=len(src)
        suffix='.xyz'
        digest=hashlib.sha256(src).hexdigest()
    else:
        size=_local(src)
        suffix=src.suffix.lower()
    if not re.fullmatch('[a-f0-9]{64}',digest or ''):
        raise ValueError('附件缺少可核对的来源。')
    return dict(key=secrets.token_hex(10),label=label,size=size,ext=suffix,src=src,sha256=digest)


def _wave(s,b):
    wp=s.wave.path
    if s.app.demo:
        from sample_data import sn2
        if b.get('job')!='sample':
            raise ValueError('离线演示仅提供教学示例。')
        data,inputs,record,view=sn2(),[],None,None
    else:
        with s.wave.lock:
            if not wp.report or wp.report['job']!=b.get('job') or not wp.current:
                raise ValueError('请重新打开波函数比较结果。')
            record,view,inputs=wp.report,wp.view,wp.current[1]
            if b.get('view','')!=(view['job'] if view else ''):
                raise ValueError('关联视图已变化，请重新打开对照表。')
            data=record['data']
    example=bool(s.app.demo)
    result=wave.build(data,view,example)
    choices=[]
    missing=0
    def offer(label,path,digest):
        nonlocal missing
        try:
            choices.append(_option(label,path,digest))
        except (ValueError,OSError):
            missing+=1
    for i,role in enumerate(wave.ROLES):
        choices.append(_option(role+' · 对齐结构',wave._xyz(data['aligned'][i],example)))
        if record:
            source=Path(inputs[i][0]['path'])
            if source.suffix.lower() in ('.fch','.fchk'):
                offer(role+' · 原始检查点',source,data['sources'][i]['sha256'])
            for file,label in wave.OUTPUTS.items():
                if file=='pathcalc.inp':
                    continue
                offer(role+' · '+label,Path(record['folder'])/role/file,data['outputSHA256'][role+'/'+file])
        if view:
            for file,label in wave.GRIDS.items():
                digest=view['parameters']['files'].get(role+'/'+file)
                if digest:
                    offer(role+' · '+label+'格点',Path(view['folder'])/role/file,digest)
    return result,choices,missing


def _logs(plan,paths):
    # Only a local, explicit picker can grant access. A browser-supplied path
    # or a filename match alone must never attach a file.
    known={}
    for row in plan['base'].get('logs',[]):
        known.setdefault(row['sha256'],[]).append(row['label'])
    added=[]
    seen={opt['sha256'] for opt in plan['choices']}
    if len(paths)>64:
        raise ValueError('请一次选择不超过 64 份日志。')
    for file in paths:
        path=Path(file)
        if path.suffix.lower() not in ('.log','.out','.gout') or _local(path)>48*1024**2:
            raise ValueError('请选用 48 MiB 内的原始计算日志。')
        with path.open('rb') as f:
            h=hashlib.sha256()
            tail=b''
            for chunk in iter(lambda:f.read(1024**2),b''):
                block=tail+chunk
                if b'\0' in chunk or re.search(rb'-----BEGIN [^\r\n]*PRIVATE KEY|PuTTY-User-Key-File-',block):
                    raise ValueError('发现二进制或私钥内容，已取消本次添加。')
                tail=block[-128:]
                h.update(chunk)
        digest=h.hexdigest()
        if digest not in known:
            raise ValueError('有日志与所选图中的来源 SHA-256 不符，本次均未添加。')
        if digest in seen:
            continue
        seen.add(digest)
        added.append(_option('、'.join(known[digest])+' · 原始日志',path,digest))
    if len(plan['choices'])+len(added)>64:
        raise ValueError('同一复核包最多选取 64 个附件。')
    plan['choices'].extend(added)
    return [x['key'] for x in added]


def _options(plan):
    return [{k:x[k] for k in ('key','label','size','ext')} for x in plan['choices']]


def _prepare(plan,keys,cancel=None,progress=None):
    import review_reader
    if (not isinstance(keys,list) or not all(isinstance(k,str) for k in keys)
            or len(set(keys))!=len(keys) or len(keys)>64):
        raise ValueError(_STALE)
    selected=[x for x in plan['choices'] if x['key'] in keys]
    if len(selected)!=len(keys):
        raise ValueError(_STALE)
    extra={}
    meta=[]
    for i,x in enumerate(selected,1):
        name='attachments/A%03d'%i+x['ext']
        extra[name]=x['src']
        meta.append(dict(name=name,label=x['label'],size=x['size'],sha256=x['sha256']))
    record=dict(plan['base'],attachments=meta)
    files={'index.html':review_reader.render(record),'chart.svg':review_reader.chart(record),
           'evidence.json':(json.dumps(record,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode('utf8'),
           'tables.csv':_csv(record['tables']),'verify.py':Path(archive.__file__).with_suffix('.py').read_bytes(),**extra}
    manifest=archive.describe(files,{m['name']:m['sha256'] for m in meta},record['kind'],cancel,progress)
    labels={**_CORE,**{m['name']:m['label'] for m in meta}}
    rows=[dict(x,label=labels[x['name']]) for x in manifest['files']]
    raw=archive.manifest_bytes(manifest)
    rows.append(dict(name='manifest.json',label=_CORE['manifest.json'],size=len(raw),sha256=hashlib.sha256(raw).hexdigest()))
    token=secrets.token_hex(24)
    preview=dict(id=plan['id'],token=token,entries=rows,size=archive.estimate(manifest),
                 options=_options(plan),selected=keys,missing=plan['missing'],kind=record['kind'],
                 heading=record['title'],example=record['example'],summary=record['summary'],
                 tables=[dict(title=t['title'],rows=len(t['rows'])) for t in record['tables']],
                 logs=len(record.get('logs',[])),notes=record['notes'],
                 svg=base64.b64encode(files['chart.svg']).decode('ascii'))
    plan.update(preview=preview,files=files,manifest=manifest,token=token,at=time.monotonic())
    return preview


def _verify(path,digest,cancel,progress):
    manifest,actual=archive.verify(path,cancel,progress,with_digest=True)
    if not actual or digest and not secrets.compare_digest(actual,digest):
        raise ValueError('整包 SHA-256 与给定值不同，请重新核对来源。')
    return dict(sha256=actual,matched=bool(digest),entries=manifest['files'],
                kind=manifest['kind'],size=path.stat().st_size)


class Review:
    """One preview and one local worker per app. No client-controlled OS paths."""
    def __init__(self,services):
        self.s=services
        self.plan=self.job=self.worker=None
        self.lock=threading.RLock()
        self.gate=threading.Lock()
        self.cancel=threading.Event()

    def close(self):
        with self.lock:
            self.cancel.set()
            job=self.worker
        if job and job.is_alive() and job is not threading.current_thread():
            job.join(3)

    def _launch(self,operation,action):
        task=dict(id=secrets.token_hex(12),operation=operation,state='running',done=0,total=0,
                  name='',message='',result=None)
        cancel=threading.Event()
        def progress(done,total,name):
            with self.lock:
                task.update(done=done,total=total,name=name)
        def run():
            try:
                result=action(cancel,progress)
            except Exception as exc:
                detail=str(exc)[:320] if isinstance(exc,ValueError) else '处理失败，请核对文件和可用空间。'
                with self.lock:
                    task.update(state='cancelled' if cancel.is_set() else 'failed',message=detail)
            else:
                with self.lock:
                    task.update(state='done',result=result)
        with self.lock:
            if self.s.stopped.is_set():
                raise ValueError('程序正在退出。')
            self.cancel=cancel
            self.job=task
            self.worker=threading.Thread(target=run,name='ChemQueue-Review',daemon=True)
            try:
                self.worker.start()
            except Exception:
                self.job=None
                raise
            return dict(task)

    def handle(self,op,b):
        if op in ('reviewStatus','reviewCancel','reviewFolder'):
            with self.lock:
                job=self.job
                if b.get('id') and (not job or b['id']!=job['id']):
                    raise ValueError('任务已更新，请重新查看。')
                if op=='reviewStatus':
                    return dict(job) if job else None
                if not job or job['id']!=b.get('id'):
                    raise ValueError(_STALE)
                if op=='reviewCancel':
                    if job['state']=='running':
                        self.cancel.set()
                    return True
                if job['state']=='done' and job['operation']=='export':
                    folder=Path(job['result']['path']).parent
                    if folder.is_dir() and folder.resolve()==folder:
                        from native import show_folder
                        show_folder(folder)
                        return True
                raise ValueError('结果目录不可用。')
        if not self.gate.acquire(False):
            raise ValueError(_BUSY)
        try:
            if self.s.stopped.is_set() or self.job and self.job['state']=='running':
                raise ValueError(_BUSY)
            permitted={
                'reviewPlan':('kind','sources','plan','metric','ti','example','imported','job','view','comparison'),
                'reviewInspect':('id','confirm','name'),'reviewLogs':('id',),
                'reviewUpdate':('id','keys'),'reviewStart':('id','confirm','raw'),
                'reviewVerify':('digest',)}
            if op not in permitted or set(b)-{'op',*permitted[op]}:
                raise ValueError('复核包请求含未支持的参数。')
            return self._handle(op,b)
        except (TypeError,KeyError,IndexError,AttributeError,OverflowError,RecursionError,json.JSONDecodeError):
            raise ValueError('复核依据不完整，请回到原分析页检查所选结果。') from None
        except OSError:
            raise ValueError('所选文件已移动或不可读取，请核对文件。') from None
        finally:
            self.gate.release()

    def _handle(self,op,b):
        if op=='reviewPlan':
            if b.get('kind')=='wave':
                record,options,missing=_wave(self.s,b)
            elif b.get('kind')=='energy':
                import review_energy
                record,options,missing=review_energy.build(b),[],0
            else:
                raise ValueError('请从能垒图或波函数对照表打开。')
            record['producer']='ChemQueue · stage 11 · evidence schema 1'
            plan=dict(id=secrets.token_hex(16),base=record,choices=options,missing=missing)
            result=_prepare(plan,[])
            self.plan=plan
            return result
        if op=='reviewVerify':
            digest=b.get('digest','').strip().lower()
            if digest and not re.fullmatch('[0-9a-f]{64}',digest):
                raise ValueError('整包 SHA-256 应为 64 位十六进制字符，也可以留空。')
            chosen=_pick()
            if not chosen:
                return None
            path=Path(chosen)
            if path.suffix.lower()!='.zip':
                raise ValueError('请选择 ZIP 复核包。')
            _local(path)
            return self._launch('verify',lambda c,p:_verify(path,digest,c,p))
        plan=self.plan
        if not plan or plan['id']!=b.get('id') or time.monotonic()-plan['at']>1800:
            raise ValueError(_STALE)
        if op=='reviewLogs':
            if self.s.app.demo or plan['base']['kind']!='energy' or not plan['base'].get('logs'):
                raise ValueError('没有可匹配的原始日志摘要。')
            paths=_pick(True)
            if not paths:
                return None
            added=_logs(plan,paths)
            if not added:
                raise ValueError('所选日志已在候选列表中。')
            return dict(options=_options(plan),added=added)
        if op=='reviewUpdate':
            keys=json.loads(b['keys'])
            plan['token']=None
            return self._launch('preview',lambda c,p:_prepare(plan,keys,c,p))
        if not plan.get('token') or plan['token']!=b.get('confirm'):
            raise ValueError(_STALE)
        if op=='reviewInspect':
            name=b.get('name')
            if name not in _CORE:
                raise ValueError('这里只预览自动生成的文件。')
            data=archive.manifest_bytes(plan['manifest']) if name=='manifest.json' else plan['files'][name]
            return dict(text=data[:128*1024].decode('utf-8-sig','ignore'),clipped=len(data)>128*1024)
        if op=='reviewStart':
            if plan['preview']['selected'] and b.get('raw')!='1':
                raise ValueError('请确认已核对附件正文及其中可能包含的敏感信息。')
            chosen=_choose(self.s.ledger.prefs.get('folder',''))
            if not chosen:
                return None
            plan['token']=None
            def publish(cancel,progress):
                result=archive.export(Path(chosen),plan['files'],plan['manifest'],cancel,progress)
                return dict(result,count=len(plan['preview']['entries']),extra=len(plan['preview']['selected']))
            return self._launch('export',publish)
        raise ValueError(_STALE)

