"""Temporary state only. All calls to SSH and the system vault are mocked."""
import json
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'chemqueue'))
import app
import engine
import profiles
import timing
import usage


class Startup(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)/'ChemQueueOpen'
        for mock in (patch.object(profiles,'DATA',root),patch.object(profiles,'CONFIG',root/'connections.json'),
                     patch.object(engine,'native',None),patch.object(app.Account,'call',side_effect=AssertionError)):
            mock.start()
            self.addCleanup(mock.stop)
        profiles.activate()
        self.addCleanup(lambda:[m.clear() for m in (profiles.PROFILES,profiles.HOSTS,profiles.RESOURCES,profiles.BACKUP_PROFILES)])
        self.panel=app.Dashboard()
        self.panel.services.start()
        self.addCleanup(self.shutdown)
        self.revision=self.panel.api(dict(op='profilesRead'))['revision']

    def shutdown(self):
        self.panel.close()
        self.panel.services.ledger.db.close()

    def save(self,k='Demo',**kw):
        p=dict(id=k,host='cluster.example.org',username='member')
        p.update(kw)
        self.revision=self.panel.api(dict(op='profileSave',revision=self.revision,profile=json.dumps(p)))

    def start(self):
        self.panel.api(dict(op='profilesStart',revision=self.revision))

    def test_legacy_host_opt_in_only(self):
        self.save()
        self.save('Old',legacyHostRSA=True)
        with self.assertRaises(ValueError):
            self.save('Other',legacyHostRSA='true')
        self.start()
        self.assertFalse(profiles.PROFILES['Demo']['legacyHostRSA'])
        self.assertTrue(profiles.PROFILES['Old']['legacyHostRSA'])

    def test_first_login_isolation(self):
        self.save(authMode='password')
        self.start()
        self.assertEqual(self.panel.api(dict(op='init'))['modes'],{'Demo':'off'})
        token=secrets.token_urlsafe()
        with patch.object(app.Account,'login',autospec=True,side_effect=lambda a,m,p:setattr(a,'auth',m)) as login:
            self.assertEqual(self.panel.api(dict(op='login',user='Demo',mode='password',password=token)),'password')
            login.assert_called_once()
        with self.assertRaises(ValueError):
            self.panel.api(dict(op='profileDelete',id='Demo',revision=self.revision))
        self.panel.api(dict(op='logout',user='Demo'))
        for p in profiles.DATA.rglob('*'):
            if p.is_file():
                self.assertNotIn(token.encode(),p.read_bytes())
        self.assertEqual(self.panel.api(dict(op='archive'))['rows'],[])

    def test_stale_edit_and_alias_reuse(self):
        rev=self.revision
        self.save()
        with self.assertRaises(ValueError):
            self.panel.api(dict(op='profileDelete',id='Demo',revision=rev))
        self.revision=self.panel.api(dict(op='profileDelete',id='Demo',revision=self.revision))
        with self.assertRaises(ValueError):self.save(username='different')
        with self.assertRaises(ValueError):self.save('demo')
        self.save()

    def test_inputs(self):
        for params in [dict(password=secrets.token_hex()),dict(host='-invalid'),dict(port=True),
                       dict(scheduler='auto'),dict(username='two names'),dict(id='constructor')]:
            with self.subTest(keys=list(params)),self.assertRaises(ValueError):
                self.save(**params)
        self.assertFalse(profiles.CONFIG.exists())

    def test_modes_and_guards(self):
        for s in ['pbs','files','slurm']:self.save(s,scheduler=s)
        self.start()
        self.assertEqual(set(self.panel.services.ranges.epoch),set(profiles.HOSTS))
        self.assertEqual(set(self.panel.services.dispatcher.admission),set(profiles.HOSTS))
        for alias in ['files']:
            for op in ['delete','hold','release','submit','prepareBatch','dispatchStage']:
                with self.assertRaises(ValueError):
                    self.panel.api(dict(op=op,user=alias,id='1',confirm='1'))
        self.assertEqual([r['user'] for r in timing.summarize([],{},0)['rows']],['pbs','slurm'])
        self.assertEqual(usage.summarize([],dict(user='pbs'),0)['jobs'],[])
        app.Account.call.assert_not_called()

    def test_choose_single_from_mixed_and_preserve_disabled_history(self):
        import backup
        for s in ['pbs','files','slurm']:self.save(s,scheduler=s)
        def choose(ids):
            self.revision=self.panel.api(dict(op='profileSelect',revision=self.revision,selected=json.dumps(ids)))
        for invalid in ([],['other'],['files',None]):
            with self.assertRaises(ValueError):choose(invalid)
        choose(['slurm'])
        self.save('pbs',queue='changed')
        self.start()
        self.assertEqual(list(self.panel.accounts),['slurm'])
        self.assertEqual(self.panel.api(dict(op='init'))['modes'],{'slurm':'off'})
        self.assertEqual(set(profiles.BACKUP_PROFILES),{'pbs','files','slurm'})
        with self.assertRaises(ValueError):profiles.queue_scheduler('pbs')
        db=self.panel.services.ledger
        db.save(monitorFolders={'pbs':['/demo']})
        draft=self.panel.api(dict(op='folderPreview',user='slurm',revision='0',paths='["/excluded"]'))
        self.panel.api(dict(op='folderApply',token=draft['token'],confirm='monitor'))
        self.assertEqual(db.prefs['monitorFolders']['pbs'],['/demo'])
        with db.db:
            db.db.execute('INSERT INTO points VALUES(?,?,?,?,?,?)',('pbs',1,4,8,0,0))
        saved=backup._create(db,profiles.DATA)
        self.assertEqual(backup._read(Path(saved['path']),False)[1]['points'][0][0],'pbs')
        choose(['pbs','files','slurm'])
        self.assertEqual(list(self.panel.accounts),['slurm'])
        self.assertTrue(all(p['enabled'] for p in profiles.read()[0]['profiles']))
        app.Account.call.assert_not_called()

    def test_demo_does_not_load_config(self):
        self.save()
        with patch.object(profiles,'read',side_effect=AssertionError):
            profiles.activate(True)
            panel=app.Dashboard(True)
            try:
                with self.assertRaises(ValueError):panel.api(dict(op='profilesRead'))
                for alias in profiles.HOSTS:
                    self.assertTrue(panel.api(dict(op='snapshot',user=alias))['jobs'])
                self.assertTrue(timing.handle(panel.services,{})['rows'])
                self.assertTrue(usage.handle(panel.services,'usage',{})['jobs'])
                self.assertTrue(all(p['host'].endswith('.example.org') for p in profiles.PROFILES.values()))
            finally:
                panel.close()
                panel.services.ledger.db.close()

if __name__=='__main__':unittest.main()

