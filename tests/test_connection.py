"""In-memory SSH contract checks. No personal configuration or network needed."""
import ast
import importlib.util
import json
from pathlib import Path
import secrets
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / 'chemqueue'
spec = importlib.util.spec_from_file_location('isolated_transport', ROOT/'connection.py')
ssh = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {'profiles': SimpleNamespace(HOSTS={}, PROFILES={})}):
    spec.loader.exec_module(ssh)


def reply(data):
    return b'__LABQUEUE__' + json.dumps({'data': data}).encode('ascii') + b'\n', b''


def decode(program):
    node = ast.parse(program.decode('ascii').splitlines()[1])
    return json.loads(ast.literal_eval(node.body[0].value.args[0]))


class Transport(unittest.TestCase):
    def setUp(self):
        self.servers = {
            alias: dict(id=alias, host=host, port=port, username='researcher', scheduler=kind, keyFile='')
            for alias,host,port,kind in [
                ('East','east.example.org',22,'pbs'), ('West','west.example.org',2022,'slurm')]
        }
        ssh.PROFILES.clear()
        ssh.PROFILES.update(self.servers)
        ssh.HOSTS.clear()
        ssh.HOSTS.update({k:v['host'] for k,v in self.servers.items()})
        runner = patch.object(ssh.subprocess,'run')
        paramiko = patch.object(ssh,'load_paramiko')
        self.run = runner.start()
        self.addCleanup(runner.stop)
        self.pm = paramiko.start().return_value
        self.addCleanup(paramiko.stop)
        self.a = ssh.Account('West')
        self.addCleanup(self.a.close)
        self.result = dict(user='researcher', scheduler='slurm', commands={}, available=False, readOnly=True)
        self.run.return_value=SimpleNamespace(returncode=0,stdout=reply(self.result)[0],stderr=b'')

    def test_disconnected_even_if_saved(self):
        self.assertEqual(self.a.auth,'off')
        with self.assertRaises(ssh.AccessError):
            self.a.call('snapshot',{})
        with self.assertRaises(ssh.AccessError):
            ssh.Account('missing').login('key','')
        self.a.restore(secrets.token_hex(8))
        self.run.assert_not_called()
        self.pm.SSHClient.assert_not_called()

    def test_openssh_explicit_port_key_and_probe_without_scheduler(self):
        identity = str(ROOT/'connection.py')  # Existing non-secret path, no real client is run.
        self.servers['West']['keyFile'] = identity
        info=self.a.login('key','')
        self.assertFalse(info['available'])
        self.assertEqual(info['user'],'West')
        self.assertEqual(self.a.auth,'key')
        args,kw=self.run.call_args
        cmd=args[0]
        self.assertEqual(cmd[cmd.index('-p')+1],'2022')
        self.assertEqual(cmd[cmd.index('-l')+1],'researcher')
        self.assertEqual(cmd[cmd.index('-i')+1],identity)
        self.assertEqual(cmd[cmd.index('-F')+1],'none')
        self.assertIn('StrictHostKeyChecking=yes',cmd)
        self.assertIn('IdentitiesOnly=yes',cmd)
        self.assertEqual(cmd[-2:],['west.example.org',ssh.remote_command(len(kw['input']))])
        self.assertFalse(kw.get('shell'))
        self.assertEqual(decode(kw['input']),dict(user='researcher',scheduler='slurm',op='probe'))

    def test_reject_options_and_untrusted_paths(self):
        for field, candidates in {
            'host':['-wrong','name;echo','bad\tname','person@host','http://address','host:22','a..b','[::1]'],
            'port':['22',True,-1,0,65536], 'username':['-a','has space','bad\nname','host@name'],
            'keyFile':['relative','//server/share','%h','$HOME',str(ROOT/'bad"key')],
            'scheduler':['unknown',None]
        }.items():
            for value in candidates:
                with self.subTest(field=field,value=value),patch.dict(self.servers['West'],{field:value}):
                    with patch.dict(ssh.HOSTS,West=self.servers['West']['host']):
                        with self.assertRaises(ssh.AccessError):
                            self.a.login('key','')
        self.run.assert_not_called()
        self.pm.SSHClient.assert_not_called()

    def test_password_host_verification(self):
        for alias,host_key in [('East','east.example.org'),('West','[west.example.org]:2022')]:
            pm=self.pm
            pm.HostKeys.return_value.lookup.return_value={'ssh-ed25519':object()}
            account=ssh.Account(alias)
            secret=secrets.token_hex(16)
            client=pm.SSHClient.return_value
            result=dict(self.result,scheduler=self.servers[alias]['scheduler'])
            with patch.object(ssh,'_exec_channel',return_value=reply(result)) as channel:
                self.assertEqual(account.login('password',secret)['user'],alias)
                self.assertNotIn(secret.encode(),channel.call_args.args[1])
            pm.HostKeys.return_value.lookup.assert_called_with(host_key)
            client.set_missing_host_key_policy.assert_called_with(pm.RejectPolicy.return_value)
            self.assertEqual(client.get_host_keys.return_value.add.call_args.args[0],host_key)
            args,kw=client.connect.call_args
            self.assertEqual(args,(self.servers[alias]['host'],))
            self.assertEqual(kw['username'],'researcher')
            self.assertEqual(kw['port'],self.servers[alias]['port'])
            self.assertEqual(kw['password'],secret)
            self.assertFalse(kw['look_for_keys'] or kw['allow_agent'])
            account.close()
            self.assertIsNone(account._resume)
        self.run.assert_not_called()

    def test_unknown_host_fails_before_password_use(self):
        self.pm.HostKeys.return_value.lookup.return_value=None
        with self.assertRaises(ssh.AccessError):
            self.a.login('password', secrets.token_hex(12))
        self.pm.SSHClient.return_value.connect.assert_not_called()
        self.assertEqual(self.a.auth,'off')
        self.assertIsNone(self.a._resume)

    def test_target_change_cannot_reuse_cached_password(self):
        self.a.restore(secrets.token_hex(12))
        self.servers['West']['port']=2023
        with self.assertRaises(ssh.AccessError):
            self.a.call('probe',{})
        self.assertEqual(self.a.auth,'off')
        self.pm.SSHClient.assert_not_called()

    def test_same_remote_name_and_job_id_different_profiles(self):
        owner=dict(user='researcher',id='1234',name='researcher')
        values=[]
        for alias in ('West','East'):
            a=ssh.Account(alias)
            a.auth='key'
            old=[dict(user=alias,id='1234')]
            with patch.object(a,'_request',return_value=reply(dict(jobs=[owner],nodes=[]))) as request:
                actual=a.call('snapshot',dict(old=old,scheduler='files'))
                job,=actual['jobs']
                values.append((job['user'],job['id']))
                self.assertEqual(job['name'],'researcher')
                payload=decode(request.call_args.args[1])
                self.assertEqual(payload['scheduler'],self.servers[alias]['scheduler'])
                self.assertEqual(payload['old'][0]['user'],'researcher')
                self.assertEqual(old[0]['user'],alias)
            with patch.object(a,'_request',return_value=reply([owner])):
                self.assertEqual(a.call('jobs',{})[0]['user'],alias)
            a.close()
        self.assertEqual(values,[('West','1234'),('East','1234')])

    def test_pbs_receipt_and_rejection_of_mixed_profile_requests(self):
        a=ssh.Account('East')
        a.auth='key'
        with patch.object(a,'_request',return_value=reply(dict(user='researcher',id='456.pbs'))) as request:
            result=a.call('uploadSubmit',{'continuation':{'user':'East'}})
            self.assertEqual(result,dict(user='East',id='456.pbs'))
            self.assertEqual(decode(request.call_args.args[1])['continuation']['user'],'researcher')
            for op,data in [('snapshot',{'old':[{'user':'West'}]}),
                            ('snapshot',{'old':[None]}), ('snapshot',{'old':{}}),
                            ('uploadSubmit',{'continuation':{'user':'West'}}),('jobs',{'user':'West'})]:
                with self.assertRaises(ssh.AccessError):
                    a.call(op,data)
            self.assertEqual(request.call_count,1)

    def test_unexpected_login_user_or_scheduler_does_not_become_a_session(self):
        for label,val in [('user','other'),('scheduler','pbs')]:
            with patch.object(self.a,'_request',return_value=reply(dict(self.result,**{label:val}))):
                with self.assertRaises(ssh.RemoteError):
                    self.a.login('key','')
                self.assertEqual(self.a.auth,'off')
                self.assertIsNone(self.a.probe)

    def test_write_transport_interruption_not_retried(self):
        a=ssh.Account('East')
        a.auth='key'
        with patch.object(ssh,'_exec_openssh',side_effect=ssh.Unreachable()) as remote:
            with self.assertRaises(ssh.Unreachable):
                a.call('uploadSubmit',{})
            remote.assert_called_once()

    def test_probe_small_and_runnable(self):
        self.a.login('key','')
        program = self.run.call_args.kwargs['input']
        self.assertLess(len(program), 12000)
        import io, contextlib
        stream = io.StringIO()
        fake = SimpleNamespace(getpwuid=lambda uid: SimpleNamespace(pw_name='researcher'))
        with patch.dict(sys.modules, {'pwd':fake}), patch('os.getuid',return_value=42,create=True):
            with contextlib.redirect_stdout(stream):
                exec(program,{})
        self.assertEqual(json.loads(stream.getvalue().split('__LABQUEUE__')[-1])['data']['scheduler'],'slurm')

    def test_builtin_pinned_file_and_reuse(self):
        self.servers['West']['keyFile'] = str(ROOT/'connection.py')
        with patch.object(ssh, '_exec_channel', return_value=reply(self.result)):
            self.a.login('keyBuiltin','')
            self.a.call('probe',{})
        self.pm.SSHClient.return_value.connect.assert_called_once()
        args=self.pm.SSHClient.return_value.connect.call_args.kwargs
        self.assertFalse(args['allow_agent'] or args['look_for_keys'])
        self.assertEqual(args['key_filename'],self.servers['West']['keyFile'])
        self.assertNotIn('password',args)
        self.assertIsNone(self.a._resume)
        self.run.assert_not_called()

    def test_builtin_default_and_unknown_host(self):
        self.pm.HostKeys.return_value.lookup.return_value=None
        with self.assertRaises(ssh.AccessError):
            self.a.login('keyBuiltin','')
        self.pm.SSHClient.return_value.connect.assert_not_called()
        self.pm.HostKeys.return_value.lookup.return_value={}
        with self.assertRaises(ssh.AccessError):
            self.a.login('keyBuiltin','')
        self.pm.HostKeys.return_value.lookup.return_value={'example':object()}
        with patch.object(ssh,'_exec_channel',return_value=reply(self.result)):
            self.a.login('keyBuiltin','')
        args=self.pm.SSHClient.return_value.connect.call_args.kwargs
        self.assertTrue(args['allow_agent'] and args['look_for_keys'])
        self.assertIsNone(args['key_filename'])

    def test_timeout_diagnostics_do_not_echo_server_details(self):
        private=secrets.token_hex(12)
        for marker,op,expected in [(b'','probe','内置 SSH'),(b'CQ_SHELL','probe','Bash'),
                (b'CQ_PYTHON','probe','环境检测'),(b'CQ_PYTHON','snapshot','读取队列'),
                (b'CQ_PYTHON','submit','不会自动重复')]:
            self.run.side_effect=ssh.subprocess.TimeoutExpired([],1,stderr=marker+private.encode())
            self.a.auth='key'
            with self.assertRaises(ssh.RemoteError) as raised:
                self.a.call(op,{})
            self.assertIn(expected,str(raised.exception))
            self.assertNotIn(private,str(raised.exception))
        self.assertEqual(self.run.call_count,5)

    def test_builtin_upload_download_stay_on_verified_session(self):
        with patch.object(ssh,'_exec_channel',return_value=reply(self.result)) as channel:
            self.a.login('keyBuiltin','')
            self.a.call('downloadInfo',{})
            self.a.call('uploadCheck',{})
        self.assertEqual([c.kwargs['op'] for c in channel.call_args_list],['probe','downloadInfo','uploadCheck'])
        self.run.assert_not_called()

    def test_host_compat_is_per_server_and_preserves_strict_checks(self):
        self.run.return_value=SimpleNamespace(returncode=255,stdout=b'',stderr=b'no matching host key type found')
        for enabled in (False,True):
            self.servers['West']['legacyHostRSA']=enabled
            with self.assertRaisesRegex(ssh.AccessError,'主机签名'):
                self.a.login('key','')
            cmd=self.run.call_args.args[0]
            self.assertEqual('HostKeyAlgorithms=+ssh-rsa' in cmd,enabled)
            self.assertIn('StrictHostKeyChecking=yes',cmd)
            self.assertNotIn('PubkeyAcceptedAlgorithms=+ssh-rsa',cmd)
        with self.assertRaises(ssh.AccessError):
            ssh.Account('East').login('key','')
        self.assertNotIn('HostKeyAlgorithms=+ssh-rsa',self.run.call_args.args[0])

    def test_compat_requires_known_rsa_before_sending_password(self):
        self.servers['West']['legacyHostRSA']=True
        self.pm.HostKeys.return_value.lookup.return_value={'other':object()}
        with self.assertRaisesRegex(ssh.AccessError,'RSA'):
            self.a.login('password',secrets.token_urlsafe())
        self.pm.SSHClient.return_value.connect.assert_not_called()
        self.pm.SSHClient.return_value.close.assert_called_once()

    def test_legacy_verifier_is_scoped_to_pinned_host(self):
        import paramiko as pm
        keys = pm.Transport._preferred_keys
        identities = pm.Transport._preferred_pubkeys
        original = dict(pm.Transport._key_info)
        trusted = pm.RSAKey.generate(2048)
        wrong = pm.RSAKey.generate(2048)
        custom = ssh._compat_transport(pm,trusted)
        self.assertEqual(custom._preferred_keys[-1],'ssh-rsa')
        self.assertEqual(custom._preferred_pubkeys,identities)
        self.assertEqual(pm.Transport._preferred_keys,keys)
        self.assertEqual(pm.Transport._key_info,original)
        klass=custom._key_info['ssh-rsa']
        with patch.object(pm.RSAKey,'verify_ssh_sig',return_value=False) as verify:
            self.assertFalse(klass(data=wrong.asbytes()).verify_ssh_sig(b'',None))
            verify.assert_not_called()
            self.assertFalse(klass(data=trusted.asbytes()).verify_ssh_sig(b'',None))
            verify.assert_called_once()
        self.assertFalse(klass(data=trusted.asbytes()).verify_ssh_sig(b'',pm.Message()))

    def test_no_banner_echo(self):
        a=ssh.Account('East')
        a.auth='key'
        line=secrets.token_hex(16)
        with patch.object(a,'_request',return_value=(line.encode(),b'')):
            with self.assertRaises(ssh.RemoteError) as context:
                a.call('jobs',{})
            self.assertNotIn(line,str(context.exception))


if __name__=='__main__':
    unittest.main()
