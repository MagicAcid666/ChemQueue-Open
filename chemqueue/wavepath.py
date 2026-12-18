"""Compare one R / TS / P triple, using only native Wave selections."""
from collections import OrderedDict
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import threading
import time

import waves

ROLES=('R','TS','P')
ENDPOINTS=('reactant','product','optForward','optReverse','forward','reverse')
DEFINITIONS={'charge':'Hirshfeld · normalized · built-in free atoms (e)',
             'bond':'Mayer · total bond order'}
_BUSY='本机正在分析波函数，请稍后再试。'


def selection(raw,n):
    data=json.loads(raw)
    if not isinstance(data,dict) or set(data)!={'atoms','pairs'}:
        raise ValueError('请选择原子和键对。')
    atoms,pairs=data['atoms'],data['pairs']
    valid=lambda x:type(x) is int and 1<=x<=n
    if (not isinstance(atoms,list) or not atoms or not all(map(valid,atoms))
            or len(set(atoms))!=len(atoms)):
        raise ValueError('原子编号从 1 开始，不能重复或越界。')
    if not isinstance(pairs,list) or len(pairs)>64:
        raise ValueError('请选择最多 64 个原子对。')
    unique=set()
    for p in pairs:
        if (not isinstance(p,list) or len(p)!=2 or not all(map(valid,p))
                or p[0]==p[1] or tuple(sorted(p)) in unique):
            raise ValueError('原子对需要两个有效且不同的编号，同一对只填写一次。')
        unique.add(tuple(sorted(p)))
    return data


def references(s,raw):
    if not raw:
        return None,[]
    import transition
    data=json.loads(raw)
    if not isinstance(data,dict) or set(data)!={'keys','maps','sides'}:
        raise ValueError('请从过渡态验证页重新选择结构。')
    keys,maps,sides=data['keys'],data['maps'],data['sides']
    if (not isinstance(keys,dict) or not isinstance(maps,dict) or 'ts' not in keys or
            not isinstance(sides,list) or len(sides)!=2 or
            any(r not in ('',None,*ENDPOINTS) for r in sides) or (sides[0] and sides[0]==sides[1])):
        raise ValueError('请核对反应物、过渡态和产物的来源。')
    refs=[]
    meta=[]
    with transition._GATE:
        for role in (sides[0],'ts',sides[1]):
            if not role:
                refs.append(None)
                meta.append(None)
                continue
            if not isinstance(keys.get(role),str) or not keys[role]:
                raise ValueError('缺少参考结构，请从过渡态验证页重新选择。')
            source=transition._get(s,role,keys[role])
            if source.get('example'):
                raise ValueError('过渡态教学示意不能用于核对实际波函数。')
            n=len(source['atoms'])
            order=maps.get(role,list(range(1,n+1)))
            if (not isinstance(order,list) or len(order)!=n or any(type(v) is not int for v in order)
                    or sorted(order)!=list(range(1,n+1)) or (role=='ts' and order!=list(range(1,n+1)))):
                raise ValueError('请先在过渡态页核对完整的原子映射。')
            refs.append(dict(source,atoms=[source['atoms'][i-1] for i in order]))
            meta.append(dict(role=role,order=order,label=source.get('label','')))
    return refs,meta


def series(rows,answers,chosen):
    out=[]
    for quantity,numbers in [('charge',chosen['atoms']),('bond',chosen['pairs'])]:
        for i,key in enumerate(numbers):
            indices=[key] if quantity=='charge' else key
            labels=[rows[1]['atoms'][k-1][0]+str(k) for k in indices]
            values=[a['charges'][key-1] if quantity=='charge' else a['bonds'][i] for a in answers]
            if not all(math.isfinite(v) for v in values):
                raise ValueError('读到非有限数值，请核对 Multiwfn 日志。')
            a,b,c=values
            d=dict(kind=quantity,indices=indices,label='–'.join(labels),values=values,delta=[b-a,c-b,c-a])
            if quantity=='bond':
                d['distance']=[math.dist(row['atoms'][key[0]-1][1:],row['atoms'][key[1]-1][1:]) for row in rows]
            out.append(d)
    return out


def write_report(folder,report):
    with (folder/'manifest.json').open('x',encoding='utf8') as f:
        json.dump(report,f,ensure_ascii=False,indent=2,allow_nan=False)
    with (folder/'comparison.csv').open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['定义','TS 编号',*ROLES,'TS−R','P−TS','P−R','R 距离 (Å)','TS 距离 (Å)','P 距离 (Å)'])
        for row in report['series']:
            w.writerow([DEFINITIONS[row['kind']],row['label'],
                        *(format(v,'.10f') for v in row['values']+row['delta']),
                        *([format(v,'.6f') for v in row['distance']] if 'distance' in row else ['']*3)])


def drawing(b,meta):
    mode=b.get('mode')
    if mode not in ('structure','mo','density','esp'):
        raise ValueError('请选择并排视图的类型。')
    iso=float(b.get('iso','0.001')) if mode!='structure' else .001
    limit=float(b.get('limit','0.05')) if mode=='esp' else .05
    if not all(1e-12<=v<=100 for v in [iso,limit]):
        raise ValueError('等值面与色标半宽须在 1e-12 至 100 之间。')
    spin,orbitals='',[]
    if mode=='mo':
        spin=b.get('spin','')
        opened=any(x['unrestricted'] or x['multiplicity']!=1 for x in meta)
        if spin not in (('alpha','beta') if opened else ('paired',)):
            raise ValueError('请明确选择轨道的自旋通道。')
        for role,row in zip(ROLES,meta):
            value=b.get(role,'')
            if not re.fullmatch('[1-9][0-9]{0,5}',value) or int(value)>row['orbitals']:
                raise ValueError('请填写 '+role+' 对应自旋通道内的有效轨道号。')
            orbitals.append(int(value))
    return dict(mode=mode,iso=iso,limit=limit,spin=spin,orbitals=orbitals)


class WavePath:
    def __init__(self,wave):
        self.wave=wave
        self.plans=OrderedDict()
        self.job=None
        self.current=None
        self.report=None
        self.view=None
        self.gate=threading.Lock()

    def running(self):
        return bool(self.job and self.job['state']=='running')

    def _preview(self,b):
        import pathmap
        tokens=json.loads(b['tokens'])
        if not isinstance(tokens,list) or len(tokens)!=3 or not all(isinstance(t,str) for t in tokens):
            raise ValueError('请依次载入 R、TS、P 的三份波函数。')
        refs,meta=references(self.wave.s,b.get('refs',''))
        with self.wave.lock:
            sources=[self.wave.sources.get(t) for t in tokens]
        rows=[]
        public=[]
        for role,source in zip(ROLES,sources):
            if not source or source[0]['kind']!='fchk':
                raise ValueError(role+' 需要重新选取 .fch 或 .fchk 文件。')
            info,stamp=source
            path=Path(info['path'])
            if waves._stamp(path)!=stamp:
                raise ValueError(role+' 文件已更改，请重新选择。')
            try:
                row=pathmap.read(path)
            except ValueError as exc:
                raise ValueError(role+' · '+str(exc)) from None
            if waves._stamp(path)!=stamp or not 1<=len(row['atoms'])<=512:
                raise ValueError('读取期间文件变化或原子数超过 512。')
            rows.append(row)
            public.append(dict({k:v for k,v in row.items() if k!='atoms'},role=role,name=info['name'],size=stamp[2]))
        if len({r['sha256'] for r in rows})!=3:
            raise ValueError('三份文件中存在相同内容，请检查是否重复选择。')
        result=pathmap.compare(rows,references=refs)
        plan=dict(**result,sources=public,refs=meta,id=secrets.token_hex(16))
        with self.wave.lock:
            self.plans[plan['id']]=(plan,sources,rows)
            while len(self.plans)>6:
                self.plans.popitem(last=False)
        return plan

    def _launch(self,context,settings,draw=False):
        w=self.wave
        if w.s.stopped.is_set() or self.running() or w.job and w.job['state']=='running':
            raise ValueError(_BUSY)
        if not waves.MULTI.is_file() and (not draw or settings['mode']!='structure'):
            raise ValueError('未找到本机 Multiwfn。')
        for info,stamp in context[1]:
            if waves._stamp(Path(info['path']))!=stamp:
                raise ValueError('输入已改变，请重新载入三份波函数。')
        job=dict(id=secrets.token_hex(12),plan=context[0]['id'],state='running',draw=draw,
                 message='正在核对文件摘要…',folder='',step=0)
        old=self.job
        self.job=job
        w.cancel=threading.Event()
        w.thread=threading.Thread(target=self._work,args=(job,context,settings,w.cancel),
                                  daemon=True,name='ChemQueue-WavePath')
        try:
            w.thread.start()
        except Exception:
            self.job=old
            raise
        if not draw:
            self.current=context
            self.report=self.view=None
        return dict(job)

    def _work(self,j,context,settings,cancel):
        import wavecalc
        plan,sources,rows=context
        def note(message,step=None):
            wavecalc._check(cancel)
            with self.wave.lock:
                j['message']=message
                if step is not None:
                    j['step']=step
        state='failed'
        message='分析未完成，请核对工作目录中的日志。'
        copies=[]
        answers=[]
        try:
            folder=waves._folder()
            with self.wave.lock:
                j['folder']=str(folder)
            if shutil.disk_usage(folder).free<sum(s[1][2] for s in sources)+32*1024**2:
                raise ValueError('工作盘空间不足，请核对三份文件大小。')
            for i,(role,(info,stamp),row) in enumerate(zip(ROLES,sources,rows)):
                note(role+' · 核对输入与 SHA-256…',i)
                sub=folder/role
                sub.mkdir()
                source,target=Path(info['path']),sub/'input.fchk'
                h=hashlib.sha256()
                if waves._stamp(source)!=stamp:
                    raise ValueError(role+' 文件已变化。')
                with source.open('rb') as f,target.open('xb') as out:
                    copies.append((target,os.fstat(out.fileno()).st_ino))
                    while True:
                        wavecalc._check(cancel)
                        block=f.read(1024**2)
                        if not block:
                            break
                        if out.tell()+len(block)>stamp[2]:
                            raise ValueError('文件大小已改变。')
                        out.write(block)
                        h.update(block)
                if h.hexdigest()!=row['sha256'] or waves._stamp(source)!=stamp:
                    raise ValueError(role+' 的内容已改变，请重新核对文件。')
                if not j['draw']:
                    import pathcalc
                    note(role+' · Multiwfn 正在计算 Hirshfeld 电荷与 Mayer 键级…')
                    a=pathcalc.calculate(waves.MULTI,sub,[t[0] for t in row['atoms']],
                                         [tuple(p) for p in settings['pairs']],cancel)
                    if (not all(map(math.isfinite,a['charges']+a['bonds']))
                            or abs(math.fsum(a['charges'])-row['charge'])>.00001
                            or len(a['charges'])!=len(row['atoms']) or len(a['bonds'])!=len(settings['pairs'])):
                        raise ValueError(role+' 的电荷之和或结果数量异常，请核对输出。')
                    answers.append(a)
            if j['draw']:
                import pathview
                note('正在生成三联视图…',3)
                plot=pathview.prepare(waves.MULTI,folder,cancelled=cancel,progress=note,
                                      expected=[r['sha256'] for r in rows],**settings)
                manifest=dict(parameters=plot,sources=plan['sources'],definitions=DEFINITIONS)
                with (folder/'manifest.json').open('x',encoding='utf8') as f:
                    json.dump(manifest,f,ensure_ascii=False,indent=2,allow_nan=False)
                message='VMD 并排视图已生成。'
            else:
                note('核对结果并保存对照表…',3)
                if len({a['version'] for a in answers})!=1:
                    raise ValueError('三份分析使用的 Multiwfn 版本不同。')
                report=dict(analysis='ChemQueue WavePath',definitions=DEFINITIONS,version=answers[0]['version'],
                            sources=plan['sources'],references=plan['refs'],selection=settings,
                            rmsd=plan['rmsd'],orders=plan['orders'],warnings=plan['warnings'],
                            aligned=plan['aligned'],confirmed=True,series=series(rows,answers,settings))
                report['outputSHA256']={
                    role+'/'+name:hashlib.sha256((folder/role/name).read_bytes()).hexdigest()
                    for role in ROLES for name in ('pathcalc.inp','pathcalc.log','input.chg','bndmat.txt')}
                write_report(folder,report)
                message='三份波函数已比较，完整结果和日志已保存。'
            with self.wave.lock:
                wavecalc._check(cancel)
                if j['draw']:
                    self.view=dict(job=j['id'],folder=str(folder),parameters=plot)
                else:
                    self.report=dict(data=report,folder=str(folder),job=j['id'])
                state='done'
        except ValueError as exc:
            message=str(exc)[:380]
        except OSError:
            message='无法读写波函数文件或启动程序，请核对路径与可用空间。'
        except Exception as exc:
            message+='（'+type(exc).__name__+'）'
        finally:
            for path,inode in copies:
                try:
                    if (path.resolve()==path and path.parent.parent==folder and
                            path.lstat().st_ino==inode and not path.is_symlink()):
                        path.unlink()
                except OSError:
                    message+=' 输入副本未能清理。'
            with self.wave.lock:
                if cancel.is_set() and state!='done':
                    state='cancelled'
                    message='本次分析已取消。'
                j.update(message=message,state=state)
            if not self.wave.s.stopped.is_set():
                try:
                    self.wave.s.ledger.alert('反应路径波函数比较',message)
                except Exception:
                    pass

    def handle(self,op,b):
        try:
            return self._handle(op,b)
        except OSError:
            raise ValueError('文件已移动或不可读，请核对文件、目录与软件位置后重新选择。') from None

    def _handle(self,op,b):
        w=self.wave
        if w.s.app.demo:
            if op=='wpExample':
                from sample_data import sn2
                return sn2()
            if op=='wpStatus':
                return dict(job=None,report=None,view=None)
            raise ValueError('离线演示请查看 SN2 教学示例。')
        example=waves.MULTI.parent/'examples'/'SN2'
        if op=='wpExample':
            paths=[example/(r+'.fch') for r in ROLES]
            if any(not p.is_file() or p.resolve()!=p for p in paths):
                raise ValueError('未找到 Multiwfn 的 SN2 示例文件，请分别选取三份检查点。')
            return [w.select(p) for p in paths]
        if op=='wpPreview':
            if not self.gate.acquire(False):
                raise ValueError('正在核对另一组文件，请稍后再试。')
            try:
                return self._preview(b)
            finally:
                self.gate.release()
        with w.lock:
            j=self.job
            if op=='wpStatus':
                return dict(job=dict(j) if j else None,report=self.report,view=self.view)
            if op=='wpStart':
                context=self.plans.get(b.get('id'))
                if not context or b.get('confirm')!='1':
                    raise ValueError('请先核对原子对应关系和文件来源。')
                if set(b)-{'op','id','confirm','selection'}:
                    raise ValueError('电荷与键级定义由固定分析流程确定。')
                chosen=selection(b.get('selection',''),len(context[2][1]['atoms']))
                out=self._launch(context,chosen)
                self.plans.pop(b['id'])
                return out
            if op=='wpCancel' and self.running() and j['id']==b.get('id'):
                w.cancel.set()
                return True
            if op=='wpDraw' and self.report and self.report['job']==b.get('id'):
                return self._launch(self.current,drawing(b,self.current[0]['sources']),True)
            record=next((r for r in (self.report,self.view) if r and r['job']==b.get('id')),None)
            if not record:
                raise ValueError('记录已更新，请重新打开比较页。')
            folder=Path(record['folder'])
            if folder.parent!=waves.OUTPUT or not folder.is_dir() or folder.resolve()!=folder:
                raise ValueError('结果目录已移动。')
            if op=='wpFolder':
                from native import show_folder
                show_folder(folder)
                return True
            if op=='wpView' and record is self.view:
                import pathview
                pathview.launch(waves.VMD,folder)
                return True
            raise ValueError('请核对当前波函数分析状态。')

