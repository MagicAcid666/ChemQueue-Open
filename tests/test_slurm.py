"""Offline protocol checks for the same concatenated program sent over SSH."""
from importlib.util import spec_from_file_location,module_from_spec
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase,main
from unittest.mock import Mock,patch
import os
import posixpath
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]/'chemqueue'
spec=spec_from_file_location('slurm_transport',ROOT/'connection.py')
ssh=module_from_spec(spec)
with patch.dict(sys.modules,{'profiles':SimpleNamespace(PROFILES={},HOSTS={})}):
    spec.loader.exec_module(ssh)
script,marker,_=ssh.SOURCE.partition("\ntry:\n    response = {'data': dispatch(REQUEST)}")
assert marker and script.isascii()
SOURCE=compile(script,'remote','exec')
USER='researcher'
SEP='\x1f'
QUEUE='2026-01-05T08:01:02'
START='2026-01-05T08:05:01'
END='2026-01-05T09:00:00'


def queue(key='41',owner=USER,state='RUNNING',reason='None',folder='/model/run',name='water',elapsed='1-04:00:12'):
    return SEP.join((key,owner,state,QUEUE,START,elapsed,'6','short','n01',reason,name,folder,'(null)'))+'\n'


def node(name='n01',state='mixed',cpus='3/4/1/8',partition='up',ram='4096'):
    return SEP.join((name,state,cpus,'8',ram,'1250','3.5',partition))+'\n'


def accounting(key='41',user=USER,state='COMPLETED',code='0:0',submit=QUEUE,start=START):
    return '|'.join((key,user,state,code,submit,start,END,'3299','01:30:00','6','1','4Gn'))+'\n'


class Protocol(TestCase):
    def setUp(self):
        self.env=w={}
        with patch.dict(sys.modules,{'pwd':SimpleNamespace(getpwuid=lambda uid:SimpleNamespace(pw_name=USER))}):
            exec(SOURCE,w)
        self.outputs={'squeue':queue(),'sinfo':node(),'sacct':''}
        self.calls=[]
        self.run_cmd=w['run_cmd']
        w.update(run_cmd=self.fake,disk_report=lambda:[],os=SimpleNamespace(getuid=lambda:87,
            path=posixpath,environ={},pathsep=':',name='posix',access=Mock(return_value=False),X_OK=1),
            _rf_path=lambda p:p,_rf_owned_dir=lambda p:False)

    def fake(self,cmd,cwd=None):
        self.assertIsNone(cwd)
        self.assertIn(cmd[0],self.outputs)
        self.calls.append(cmd)
        data=self.outputs[cmd[0]]
        return data if isinstance(data,tuple) else (0,data,'')

    def query(self,op='snapshot',scheduler='slurm',**body):
        return self.env['dispatch'](dict(op=op,scheduler=scheduler,user=USER,**body))

    def test_probe_examines_path_without_commands(self):
        with tempfile.TemporaryDirectory() as root:
            for exe in ('qstat','sinfo'):
                (Path(root)/exe).write_bytes(b'')
            self.env['os']=SimpleNamespace(getuid=lambda:87,environ={'PATH':root},pathsep=os.pathsep,
                                          path=os.path,access=lambda path,mode:True,X_OK=1)
            for scheduler,available in [('pbs',True),('slurm',False),('files',True)]:
                info=self.query('probe',scheduler)
                self.assertEqual((info['scheduler'],info['user'],info['available']),(scheduler,USER,available))
                self.assertTrue(info['commands']['sinfo'])
                self.assertFalse(info['commands']['squeue'])
                self.assertEqual(info['readOnly'],scheduler!='pbs')
        self.assertEqual(self.calls,[])

    def test_files_only_is_not_a_scheduler(self):
        for kind in ('files',):
            for op in ('submit','delete','hold','release','formchk','queuePolicy','dispatchAbsent',
                       'uploadSubmit','resumeSource','resolveLogs','pipelineStatus','unrecognized'):
                with self.subTest(scheduler=kind,op=op),self.assertRaises(ValueError):
                    self.query(op,kind)
        self.assertEqual(self.query(scheduler='files')['jobs'],[])
        self.assertEqual(self.query('nodes','files'),[])
        for kind in ('files','slurm'):
            self.env['download_read']=Mock(return_value={'size':5})
            self.assertEqual(self.query('downloadInfo',kind,path='/model/run/water.log'),{'size':5})
            self.env['transfer_upload']=Mock(return_value={'received':0})
            self.assertEqual(self.query('uploadBegin',kind),{'received':0})
        self.assertEqual(self.calls,[])

    def test_login_mismatch_or_wrong_mode(self):
        for req in (dict(op='probe',user='someone-else'),dict(op='jobs',user=USER,scheduler='lsf')):
            with self.assertRaises(ValueError):self.env['dispatch'](req)
        self.assertEqual(self.calls,[])

    def test_pbs_keeps_the_same_contract(self):
        self.env['pbs_jobs']=Mock(return_value=[])
        self.env['pbs_nodes']=Mock(return_value=[])
        snap=self.query(scheduler='pbs')
        self.assertEqual((snap['nodes'],snap['jobs']),([],[]))
        self.env['pbs_jobs'].assert_called_once_with(USER)
        item=self.env['_pbs_detail']({'_id':'87[2].cluster','job_state':'Q','Job_Name':'test'},USER)
        self.assertEqual((item['id'],item['user'],item['state']),('87[2].cluster',USER,'queued'))

    def test_arrays_and_heterogeneous_ids_and_elapsed(self):
        self.outputs['squeue']=queue('41_0')+queue('41_1',elapsed='28:02')+queue('64+1',elapsed='03:23:45')
        jobs=self.query('jobs')
        self.assertEqual([j['id'] for j in jobs],['41_0','41_1','64+1'])
        self.assertEqual([j['elapsed'] for j in jobs],['28:00:12','00:28:02','03:23:45'])
        self.assertEqual(jobs[0]['user'],USER)
        self.assertEqual(jobs[0]['rawState'],'RUNNING')
        self.assertEqual(jobs[0]['workdir'],'/model/run')
        self.assertEqual(jobs[0]['cores'],6)
        self.assertIsNone(jobs[0]['requestedMemory'])
        self.assertIn('--user='+USER,self.calls[0])
        self.assertIn('--array',self.calls[0])
        self.assertIn('--local',self.calls[0])

    def test_pending_start_is_not_evidence_of_running(self):
        self.outputs['squeue']=(queue('1',state='PENDING')+queue('2',state='PENDING',reason='JobHeldUser')+
            queue('3',state='PENDING',reason='JobHeldAdmin')+queue('4',state='CUSTOM_STATE')+
            queue('5',state='COMPLETING')+queue('6',state='PREEMPTED'))
        jobs=self.query('jobs')
        self.assertEqual([j['state'] for j in jobs],['queued','held','held','other','exiting','completed'])
        self.assertEqual([j['holdTypes'] for j in jobs[1:3]],['u','s'])
        self.assertTrue(all(j['started'] is None for j in jobs[:4]))

    def test_never_turn_a_bad_response_into_an_empty_queue(self):
        for out in (queue(owner='other'),queue()+queue(),queue('33_[1-9]'),queue('56.batch'),
                    queue(name='bad\nname'),queue()+ 'short row',(1,'','denied'),
                    (0,'','squeue: error: RPC failure')):
            self.outputs['squeue']=out
            with self.assertRaises(ValueError):self.query()
        self.outputs['squeue']=''
        self.assertEqual(self.query()['jobs'],[])

    def test_node_duplicates_and_unavailable_partitions(self):
        self.outputs['sinfo']=(node()+node(partition='down')+node('n02','idle','0/8/0/8')+
            node('n03','drained','0/8/0/8')+node('n04','planned','0/8/0/8')+
            node('n05','idle','0/8/0/8','down')+node('n06','idle*','0/8/0/8')+
            node('n07','future_state','0/8/0/8')+node('n08','mixed','0/12/0/8')+
            node('n09')+node('n09','idle','0/8/0/8'))
        nodes=self.query('nodes')
        self.assertEqual([j['free'] for j in nodes],[4,8,0,0,0,0,None,None,None])
        self.assertEqual(nodes[0]['status'],'partial')
        self.assertEqual(nodes[0]['memTotal'],4096)
        self.assertEqual(nodes[0]['memFree'],1250)
        self.assertIsNone(nodes[0]['physical'])

    def test_permissions_do_not_erase_visible_jobs(self):
        self.outputs.update(sinfo=(1,'','permission denied'),sacct=(1,'','permission denied'))
        snap=self.query(old=[dict(id='50',submittedAt=12,active=True,workdir='/model/old')])
        self.assertEqual([j['id'] for j in snap['jobs']],['41'])
        self.assertEqual(snap['nodes'],[])
        self.assertEqual(snap['accounting'],{})

    def test_accounting_only_on_departure_and_only_matching_run(self):
        old=self.query('jobs')
        self.assertFalse(self.query(old=old)['accounting'])
        self.assertNotIn('sacct',[a[0] for a in self.calls])
        self.outputs.update(squeue='',sacct=accounting()+accounting('41.batch',code='1:0')+
                       accounting('42')+accounting('41',submit='2025-01-01T00:00:00'))
        results=self.query(old=old)['accounting']
        self.assertEqual(list(results),['41'])
        self.assertEqual(results['41']['state'],'COMPLETED')
        self.assertEqual(results['41']['exitStatus'],0)
        self.assertEqual(results['41']['finishedAt'],self.env['_slurm_date'](END))
        self.assertEqual(self.calls[-1][0],'sacct')
        self.assertIn('--user='+USER,self.calls[-1])
        self.assertIn('--jobs=41',self.calls[-1])
        for text in (accounting(user='other'),accounting(start='Unknown'),accounting()+accounting(),
                     accounting(state='RUNNING'),accounting('41_7')):
            self.outputs['sacct']=text
            self.assertFalse(self.query(old=old)['accounting'])
        self.outputs['sacct']=accounting(code='0:9',state='CANCELLED by 100')
        result=self.query(old=old)['accounting']
        self.assertEqual(result['41']['exitStatus'],137)
        self.calls.clear()
        self.assertFalse(self.query(old=[dict(old[0],active=False)])['accounting'])
        self.assertNotIn('sacct',[a[0] for a in self.calls])

    def test_scope_blocks_accounting_and_read(self):
        old=self.query('jobs')
        self.outputs.update(squeue=queue('42',folder='/blocked'),sacct=accounting())
        self.env['_slurm_log']=Mock(side_effect=AssertionError('unexpected log scan'))
        self.assertEqual(self.query(old=old,include=['/safe'])['reports'],{})
        self.assertNotIn('sacct',[a[0] for a in self.calls])
        with self.assertRaises(ValueError):self.query('joblog',id='42',exclude=['/blocked'])
        self.env['_slurm_log'].assert_not_called()

    def test_confirmed_chemistry_log_and_shared_directory(self):
        start=self.env['_slurm_date'](START)
        info=SimpleNamespace(st_mtime=start+20,st_size=123,st_dev=2,st_ino=9)
        path='/model/run/water.com.log'
        log=dict(path=path,stamp=self.env['_log_identity'](info),size=123,mtime=info.st_mtime,
                 text=' Entering Gaussian System\n Normal termination of Gaussian 16\n')
        def sibling(folder,real,name,scope):
            if name!='water.com.log':raise FileNotFoundError(2,'missing')
            return path,info
        self.env.update(_rf_owned_dir=lambda path:True,_log_sibling=sibling,
                        remote_tail=lambda p:dict(log),report_text=lambda p,limit:dict(log,packed='body'))
        self.assertEqual(self.query('joblog',id='41')['path'],path)
        self.assertEqual(self.query(include=['/model'])['reports']['41']['path'],path)
        old=self.query('jobs')
        self.assertEqual(self.query('resolveLogs',old=old),{})
        self.outputs['squeue']=''
        self.assertEqual(self.query('resolveLogs',old=old)['41']['path'],path)
        self.assertEqual(self.query('resolveLogs',old=old,exclude=['/model']),{})
        self.outputs['squeue']=queue('41_1')+queue('41_2')
        self.assertEqual(self.query('resolveLogs',old=old),{})
        self.assertEqual(self.query()['reports'],{})
        with self.assertRaises(ValueError):self.query('joblog',id='41_1')
        self.outputs['squeue']=queue()
        info.st_mtime=start-400
        self.assertEqual(self.query()['reports'],{})

    def test_stale_environment_not_used_by_squeue(self):
        proc=Mock(returncode=0)
        proc.communicate.return_value=(b'',b'')
        self.env['os'].environ.update(SQUEUE_STATES='pending',SINFO_PARTITION='queue',SACCT_USER='other',
                                     SLURM_CLUSTERS='all',SLURM_TIME_FORMAT='relative',PATH='safe')
        with patch.object(self.env['subprocess'],'Popen',return_value=proc) as start:
            self.run_cmd(['squeue','--noheader'])
            self.assertEqual(start.call_args.kwargs['env'],dict(PATH='safe',LC_ALL='C',SLURM_TIME_FORMAT='standard'))

if __name__=='__main__':main()

