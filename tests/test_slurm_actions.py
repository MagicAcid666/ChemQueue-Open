"""Run the real controller and remote worker against a local scheduler double."""
import json
import subprocess
import hashlib
import shutil
import os
import posixpath
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import test_slurm as protocol

sys.path.insert(0,str(protocol.ROOT))
import app
import profiles
import connection
import batch
import usage

WATER='#p HF/STO-3G Opt\n\nWater\n\n0 1\nO 0 0 0\nH .96 0 0\nH -.24 .93 0\n\n'
FIXTURE=r"""#!/bin/bash
set -e
spec=$(cat)
old=$(printf '%s\n' "$spec" | sed -n 's/^%OldChk=//p')
chk=$(printf '%s\n' "$spec" | sed -n 's/^%Chk=//p')
[[ ! -e "$chk" ]]
step=${chk%.chk}
step=${step#*.}
if [[ "$step" != opt ]]; then
  [[ -s "$old" && "$spec" == *Geom=AllCheck* ]]
fi
printf '%s\n' "$step" >> calls.txt
printf 'Mock checkpoint %s\n' "$step" > "$chk"
echo ' Entering Gaussian System'
echo ' NAtoms=    3 NActive=    3'
echo ' SCF Done: E(RHF) = -74.9612345 A.U.'
case "$step" in
  opt)
    [[ "$FIXTURE" == noconv ]] || echo ' Optimization completed.'
    if [[ "$FIXTURE" == tamper ]]; then printf 'x' >> water.freq.gjf; fi
    if [[ "$FIXTURE" == nochk ]]; then : > "$chk"; fi
    ;;
  freq)
    cat <<'DATA'
 Standard orientation:
 ------------------------------------------
 Center Atomic Atomic Coordinates
 Number Number Type X Y Z
 ------------------------------------------
 1 8 0 0.0 0.0 0.0
 2 1 0 0.96 0.0 0.0
 3 1 0 -0.24 0.93 0.0
 ------------------------------------------
 Harmonic frequencies (cm**-1)
DATA
    case "$FIXTURE" in
      short) echo ' Frequencies -- 1.0 2.0' ;;
      ts) echo ' Frequencies -- -999.0 20.0 30.0' ;;
      invalid) echo ' Frequencies -- 100.2 ***** 30' ;;
      *) echo ' Frequencies -- 100.0 20.0 30.0' ;;
    esac
    ;;
  sp)
    if [[ "$FIXTURE" == crash ]]; then echo ' Normal termination of Gaussian 16'; exit 48; fi
    ;;
esac
echo ' Normal termination of Gaussian 16'
"""
SITE='Sim'
USER=protocol.USER

class Scheduler(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.active={}
        self.sent=[]
        self.outage=''
        self.accounting=''
        self.answer=None
        fake=SimpleNamespace(getpwuid=lambda uid:SimpleNamespace(pw_name=USER))
        profile=profiles.validate(dict(id=SITE,host='cluster.example.org',username=USER,
                                      scheduler='slurm',queue='test',memory=3,cores=2))
        for d in [patch.dict(sys.modules,{'pwd':fake}),
                  patch.dict(profiles.PROFILES,{SITE:profile},clear=True),
                  patch.dict(profiles.BACKUP_PROFILES,{SITE:profile},clear=True),
                  patch.dict(profiles.HOSTS,{SITE:profile['host']},clear=True),
                  patch.dict(profiles.RESOURCES,{SITE:(2,3)},clear=True)]:
            d.start()
            self.addCleanup(d.stop)
        w=self.w={}
        exec(protocol.SOURCE,w)
        class System:
            path=posixpath
            getuid=staticmethod(lambda:os.stat(tmp.name).st_uid)
            @staticmethod
            def fstat(fd):
                info=os.fstat(fd)
                if os.name!='nt' or not hasattr(info,'st_birthtime_ns'):
                    return info
                # This double stands in for a POSIX login host. Windows 3.12
                # exposes creation time via lstat().st_ctime_ns but may expose
                # change time on an open handle. Use the same clock on both.
                fields={k:getattr(info,k) for k in dir(info) if k.startswith('st_')}
                fields.update(st_ctime=info.st_birthtime,st_ctime_ns=info.st_birthtime_ns)
                return SimpleNamespace(**fields)
            def __getattr__(self,k):return getattr(os,k)
        w.update(run_cmd=self.command,disk_report=lambda:[],os=System(),
                 _rf_path=lambda p:'/sandbox' if p=='~' else p,
                 _rf_owned_dir=lambda p:self.native(p).is_dir(),
                 _rf_os=lambda p:self.native(p).as_posix())
        self.panel=app.Dashboard()
        self.s=self.panel.services
        self.s.dispatcher.auto=False
        self.addCleanup(self.s.ledger.db.close)
        self.addCleanup(self.panel.close)
        self.account=self.panel.accounts[SITE]
        self.account.auth='key'
        self.account.call=self.call

    def native(self,p):
        self.assertTrue(p.startswith('/sandbox/') or p=='/sandbox')
        fp=self.root.joinpath(*p.split('/')[2:]).resolve()
        self.assertTrue(fp==self.root.resolve() or self.root.resolve() in fp.parents)
        return fp

    def command(self,args,cwd=None):
        self.sent.append(args)
        if self.outage==args[0]:return 1,'','denied'
        if args[0]=='squeue':return 0,''.join(self.active.values()),''
        if args[0]=='sacct':return 0,self.accounting,''
        if args[0]=='sinfo':
            return 0,(protocol.SEP.join(['test*','up','2-00:00:00']) if '%P' in args[-1] else protocol.node()),''
        if args[0]=='sbatch':
            self.assertEqual(args[1],'--parsable')
            file=Path(args[-1])
            self.assertEqual(file.parent.as_posix(),cwd)
            self.assertTrue(file.is_file())
            job=str(900+sum(c[0]=='sbatch' for c in self.sent))
            self.active[job]=protocol.queue(job,state='PENDING',folder='/sandbox/'+file.parent.name,
                name=file.parent.name.split('_')[-1])
            return 0,(self.answer if self.answer is not None else job+';example\n'),''
        if args[0] in ('scancel','scontrol'):
            self.assertIn(args[-1],self.active)
            return 0,'',''
        raise AssertionError(args[0])

    def call(self,op,data):
        raw=connection._remote_request(SITE,USER,'slurm',op,data)
        result=self.w['dispatch'](json.loads(raw))
        return connection._local_result(SITE,USER,'slurm',op,result)

    def api(self,op,**data):
        return self.panel.api(dict(op=op,**data))

    def snapshot(self):
        return self.api('snapshot',user=SITE)['jobs']

    def set_job(self,key='41',**kwargs):
        self.active[key]=protocol.queue(key,**kwargs)
        row=self.snapshot()[0]
        return dict(user=SITE,id=key,confirm=key,runKey=row['runKey'])

    def test_control_array_exact_and_held(self):
        ref=self.set_job('41_7',state='PENDING')
        self.api('hold',**ref)
        self.assertEqual(self.sent[-1],['scontrol','hold','41_7'])
        ref=self.set_job('41_7',state='PENDING',reason='JobHeldUser')
        self.api('release',**ref)
        self.assertEqual(self.sent[-1],['scontrol','release','41_7'])
        ref=self.set_job('41_7')
        self.api('delete',**ref)
        self.assertEqual(self.sent[-1][-1],'41_7')
        self.assertEqual(self.sent[-1][0],'scancel')

    def test_cancel_rechecks_scope_state_and_identity(self):
        ref=self.set_job()
        for wrong in [dict(runKey='stale'),dict(confirm='42'),dict(id='42',confirm='42')]:
            with self.assertRaises(ValueError):self.api('delete',**dict(ref,**wrong))
        for changed in [dict(owner='another'),dict(folder='/elsewhere'),dict(name='replaced'),dict(state='PENDING')]:
            self.active['41']=protocol.queue(**changed)
            with self.assertRaises(ValueError):self.api('delete',**ref)
        self.active['41']=protocol.queue()
        self.s.ledger.prefs['monitorFolders'][SITE]=['/model']
        with self.assertRaises(ValueError):self.api('delete',**ref)
        self.assertFalse(any(c[0]=='scancel' for c in self.sent))

    def test_admin_hold_heterogeneous_and_running_hold_rejected(self):
        for key,state,reason,action in [('41','PENDING','JobHeldAdmin','release'),
                 ('41','RUNNING','None','hold'),('41+0','PENDING','None','delete')]:
            self.active.clear()
            ref=self.set_job(key,state=state,reason=reason)
            with self.assertRaises(ValueError):self.api(action,**ref)
        self.assertFalse(any(c[0] in ('scontrol','scancel') for c in self.sent))

    def test_remote_script_and_partition(self):
        policy=self.api('queuePolicy',user=SITE)
        self.assertEqual(policy['defaultQueue'],'test')
        self.assertTrue(policy['queues'][0]['enabled'])
        path='/sandbox/demo.sbatch'
        self.native(path).write_bytes(b'#!/bin/bash\ntrue\n')
        self.assertEqual(self.api('submit',user=SITE,path=path,confirm=path),'901')
        self.native(path).write_bytes(b'#!/bin/bash\n#PBS -N bad\ntrue\n')
        with self.assertRaises(ValueError):self.api('submit',user=SITE,path=path,confirm=path)
        self.assertEqual(sum(c[0]=='sbatch' for c in self.sent),1)

    def data(self,name='water',**extra):
        return dict(user=SITE,parent='~',file=name+'.gjf',content=WATER,executable='g16',
                    cores='2',memory='3',hours='50',sync='account',project='Example',**extra)

    def submit(self,data):
        plan=self.api('prepareBatch',**data)
        bid=self.api('beginBatch',receipts=json.dumps([plan['receipt']]))['batch']
        self.api('submitBatch',batch=bid,confirm=plan['confirm'],**data)
        return plan,bid

    def test_pbs_preview_is_still_pbs(self):
        with patch.dict(profiles.PROFILES[SITE],scheduler='pbs'):
            script=self.api('prepareBatch',**self.data())['script']
            self.assertIn('#PBS -q test',script)
            self.assertIn('ppn=2,mem=3gb,walltime=50:00:00',script)
            self.assertNotIn('SBATCH',script)

    def test_signed_upload_and_no_double_submit(self):
        data=self.data()
        p,bid=self.submit(data)
        script=self.native('/sandbox/'+p['folder']+'/submit.slurm').read_text()
        self.assertEqual(script,p['script'])
        for x in ['--partition=test','--time=2-02:00:00','--ntasks=1','--cpus-per-task=2','--mem=3G','SLURM_SUBMIT_DIR']:
            self.assertIn(x,script)
        self.assertNotIn('PBS',script)
        with self.assertRaises(ValueError):
            self.api('submitBatch',batch=bid,confirm=p['confirm'],**data)
        self.assertEqual(sum(c[0]=='sbatch' for c in self.sent),1)

    def test_lost_receipt_is_not_retried(self):
        self.answer='uncertain\n'
        with self.assertRaises(ValueError):self.submit(self.data())
        self.assertEqual(sum(c[0]=='sbatch' for c in self.sent),1)
        self.assertEqual(self.s.ledger.db.execute('select state from batch_items').fetchone()[0],'unknown')

    def test_dispatch_cap_and_cluster_outage(self):
        draft='';receipts=[]
        for name in ['first','second']:
            data=self.data(name,schedule=json.dumps(dict(limit=1,burst=1,condition='normal',predecessors=[])))
            plan=self.api('prepareBatch',**data)
            receipts.append(plan['receipt'])
            draft=self.api('dispatchStage',draft=draft,confirm=plan['confirm'],**data)['draft']
        bid=self.api('dispatchStart',draft=draft,receipts=json.dumps(receipts))['batch']
        tick=lambda:self.s.dispatcher.tick(bid)
        tick();self.assertEqual(list(self.active),['901'])
        tick();self.assertEqual(list(self.active),['901'])
        self.active.clear()
        self.outage='squeue'
        tick();self.assertFalse(self.active)
        self.outage=''
        tick();self.assertEqual(list(self.active),['902'])

    def test_departure_and_usage(self):
        self.set_job()
        self.active.clear()
        self.accounting=protocol.accounting()
        self.snapshot()
        job=self.s.ledger.archive()['rows'][0]
        self.assertEqual(job['cpuTime'],'01:30:00')
        self.assertEqual(job['requestedMemory'],4096)
        self.assertEqual(job['rawState'],'COMPLETED')
        self.assertEqual(usage._row(job,False)['kind'],'final')

    def test_active_prevents_resume(self):
        self.set_job()
        with self.assertRaisesRegex(ValueError,'still in Slurm'):
            self.w['_resume_admit'](USER,dict(scheduler='slurm',id='41',ids=[],limit=0))
        with self.assertRaisesRegex(ValueError,'concurrency limit'):
            self.w['_resume_admit'](USER,dict(scheduler='slurm',id='40',ids=['41'],limit=1))


    def run_script(self,path,fail=False):
        if os.name=='nt':
            exe=Path(os.environ.get('ProgramFiles',''))/'Git'/'bin'/'bash.exe'
        else:
            exe=Path(shutil.which('bash') or 'missing')
        if not exe.is_file():self.skipTest('Bash not available')
        (path/'g16').write_bytes(FIXTURE.encode('ascii'))
        (path/'g16').chmod(0o700)
        py=Path(sys.executable).parent
        py='/'+py.drive[0].lower()+py.as_posix()[2:] if os.name=='nt' else str(py)
        env=dict(os.environ,SLURM_SUBMIT_DIR='.',FIXTURE='crash' if fail else '',GAUSS_EXEDIR='',CQPY=py)
        for k in ['BASH_ENV','ENV','PBS_O_WORKDIR','PBS_O_PATH']:env.pop(k,None)
        res=subprocess.run([str(exe),'--noprofile','--norc','-c',
             'export PATH="./:/usr/bin:/bin:$CQPY"; exec /bin/bash submit.slurm'],
             cwd=path,env=env,capture_output=True,timeout=50)
        self.assertEqual(res.returncode,48 if fail else 0,res.stderr[-500:])
        return (path/'calls.txt').read_text().split()

    def test_run_failure_resume_archive(self):
        pipeline=json.dumps(dict(target='min',end='sp',freq='HF/STO-3G',sp='HF/3-21G'))
        plan,bid=self.submit(self.data(pipeline=pipeline))
        path=self.root/plan['folder']
        self.assertEqual(self.run_script(path,True),['opt','freq','sp'])
        self.assertFalse((path/'pipeline-sha256.txt').exists())
        self.active.clear()
        self.snapshot()
        j=self.api('batchJob',batch=bid,folder=plan['folder'])
        self.assertEqual(j['flag'],'error')
        ref=dict(user=SITE,id=j['id'],runKey=j['runKey'],batch=bid,folder=plan['folder'])
        preview=self.api('continuePreview',**ref)
        result=self.api('continueSubmit',confirm=preview['confirm'])
        nxt=self.root/result['folder']
        self.assertEqual(self.run_script(nxt),['sp'])
        self.active.clear()
        self.snapshot()
        saved=self.api('pipelineStatus',batch=result['batch'],folder=result['folder'])
        self.assertEqual(saved['steps'][-1]['state'],'OK')
        self.assertIn('submit.slurm',{f['name'] for f in saved['files']})
        for entry in saved['files']:
            self.assertEqual(hashlib.sha256((nxt/entry['name']).read_bytes()).hexdigest(),entry['sha256'])
        self.assertEqual((nxt/'water.freq.chk').read_bytes(),(path/'water.freq.chk').read_bytes())
        import backup
        saved=backup._create(self.s.ledger,self.root)
        data=backup._read(Path(saved['path']),False)[1]
        self.assertEqual(len(data['extra']['batches']),2)
        with self.assertRaises(ValueError):
            self.api('continueSubmit',confirm=preview['confirm'])
