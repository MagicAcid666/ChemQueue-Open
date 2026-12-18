"""On-demand local and PBS stage imports. Raw log bytes never enter saved profiles."""
import base64
import hashlib
import json
import posixpath
import re
import secrets
import threading
import time

import batches
import energy_pair
import transition

_STAGES=('opt','freq','sp')
_NAME=re.compile(r'([^\x00-\x1f\x7f/:\\]{1,214})\.(opt|freq|sp)\.log',re.I)
_FOLDER=re.compile(r'LQ_[a-f0-9]{16}_([a-zA-Z][A-Za-z0-9_]{0,14})')
_LOCK=threading.RLock()


def _provenance(row):
    p=row['pair']
    data=[row['origin'],row['name'],p['evidence'],row.get('job'),p.get('remote'),
          [p[k]['name'] for k in _STAGES]]
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode('ascii')).hexdigest()


def validate(row):
    energy_pair.validate(row)
    try:
        p=row['pair']
        matches=[_NAME.fullmatch(p[k]['name']) for k in _STAGES]
        if any(not m or m[2].lower()!=k for m,k in zip(matches,_STAGES)):
            raise ValueError()
        if len({m[1] for m in matches})!=1 or p.get('provenance')!=_provenance(row):
            raise ValueError()
        if 'remote' in p:
            r=p['remote']
            if (not isinstance(r,dict) or row['origin']!='多步配对'
                    or not re.fullmatch('[1-9][0-9]{0,18}',r['batch'])
                    or not re.fullmatch('[a-f0-9]{64}',r['manifest'])
                    or not _FOLDER.fullmatch(r['folder']) or r['folder'][20:]!=matches[0][1]
                    or not all(row['job'][k] for k in ('user','id','runKey'))
                    or not re.fullmatch(r'/[^\x00-\x1f\x7f]{1,1023}',r['workdir'])
                    or posixpath.basename(r['workdir'])!=r['folder']):
                raise ValueError()
        elif row['origin']!='本地配对' or 'job' in row or matches[0][1]!=row['name']:
            raise ValueError()
    except (ValueError,KeyError,TypeError,RecursionError):
        raise ValueError('配对的文件名、作业或归档信息已变化，请重新核对原始日志。') from None


def _result(source):
    source['pair']['provenance']=_provenance(source)
    validate(source)
    return dict(source=source)


def _drop(s):
    pending=getattr(s,'pair_upload',None)
    if pending:
        pending['timer'].cancel()
        s.pair_upload=None


def _expire(s,token):
    with _LOCK:
        p=getattr(s,'pair_upload',None)
        if p and p['token']==token:
            delay=p['at']+120-time.monotonic()
            if delay<=0:
                _drop(s)
            else:
                p['timer']=threading.Timer(delay,_expire,args=(s,token))
                p['timer'].daemon=True
                p['timer'].start()


def _chunk(s,b):
    """Exactly one bounded, ordered local triplet per dashboard session."""
    with _LOCK:
        p=getattr(s,'pair_upload',None)
        if p and time.monotonic()-p['at']>120:
            _drop(s)
            p=None
        if b.get('token'):
            if not p or b['token']!=p['token']:
                raise ValueError('本地配对已过期，请重新选择三份文件。')
            if b.get('abort')=='1':
                _drop(s)
                return {}
        elif p:
            raise ValueError('正在载入另一组日志，请稍后再试。')
        else:
            p=s.pair_upload=dict(token=secrets.token_hex(16),at=time.monotonic(),
                                 names=[],logs=[],data=bytearray(),stem='')
            _expire(s,p['token'])
        try:
            name=b['name']
            m=_NAME.fullmatch(name)
            size=int(b['size'])
            if (not m or not m[1].strip() or m[2].lower()!=_STAGES[len(p['logs'])]
                    or p['stem'] and m[1]!=p['stem'] or not 0<size<=transition.LIMIT):
                raise ValueError('请按同一文件名前缀依次提供 .opt.log、.freq.log、.sp.log，每份不超过 48 MiB。')
            chunk=base64.b64decode(b['chunk'],validate=True)
            data=p['data']
            if not data:
                p.update(stem=m[1],file=name,size=size)
            if (p['file']!=name or p['size']!=size or int(b['offset'])!=len(data) or
                    not 0<len(chunk)<=1048576 or len(data)+len(chunk)>size):
                raise ValueError('日志分块不连续或文件已变化，请重新选择。')
            data.extend(chunk)
            if len(data)==size:
                p['logs'].append(data)
                p['names'].append(name)
                p['data']=bytearray()
            p['at']=time.monotonic()
            if len(p['logs'])<3:
                return dict(token=p['token'])
            _drop(s)
        except Exception:
            _drop(s)
            raise
    target=energy_pair.infer_target(p['logs'][0])
    source=energy_pair.combine(p['stem'],*p['logs'],target)
    for key,name in zip(_STAGES,p['names']):
        source['pair'][key]['name']=name
    source.update(origin='本地配对')
    return _result(source)


def _listing(s):
    db=s.ledger
    batches._init(db)
    rows=[]
    with db.lock:
        raw=db.db.execute("""SELECT b.id,b.u,i.job_id,i.file,i.folder,i.run,b.settings
          FROM batches b JOIN batch_items i ON i.batch=b.id
          JOIN tasks t ON t.u=b.u AND t.id=i.job_id
          WHERE i.state='accepted' AND i.moved IS NULL AND i.run<>'' AND
          t.active=0 AND t.flag='normal' AND instr(b.settings,'"pipeline"')>0
          ORDER BY b.id DESC,i.slot""")
        for item in raw:
            settings=json.loads(item['settings'])
            spec=json.loads(settings.get('pipeline') or '{}')
            if spec.get('end')!='sp':
                continue
            ref=dict(user=item['u'],id=item['job_id'],runKey=item['run'])
            try:
                job=s.job_record(ref)
            except ValueError:
                continue
            if (job['report'].get('sourceConflict') or not batches._matches(job,item['folder'])
                    or job.get('exitStatus') not in (None,0)):
                continue
            rows.append(dict(ref,batch=str(item['id']),folder=item['folder'],file=item['file'],
                             project=job.get('project',''),target=spec['target']))
            if len(rows)>256:
                break
    return dict(rows=rows[:256],more=len(rows)>256)


def handle(s,op,b):
    if op=='energyPairList':
        return _listing(s)
    if op=='energyPairRemote':
        import pair_remote
        return _result(pair_remote.load(s,b))
    if op=='energyPairUpload':
        try:
            return _chunk(s,b)
        except (KeyError,TypeError,OverflowError):
            raise ValueError('请重新选择同一组完整的阶段日志。') from None
    raise ValueError('无效的配对操作。')

