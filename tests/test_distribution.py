"""Offline checks on the files that must survive a clean source export."""
import json
from pathlib import Path
import re
import runpy
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class ReleaseFiles(unittest.TestCase):
    def test_version_license_and_docs(self):
        version = runpy.run_path(str(ROOT / 'chemqueue/version.py'))['VERSION']
        self.assertIn('MIT License', (ROOT / 'LICENSE').read_text('utf8'))
        for file in ('README.md', 'README.en.md', 'CHANGELOG.md'):
            self.assertIn('v'+version, (ROOT/file).read_text('utf8'))
        for doc in [*ROOT.glob('*.md'), *ROOT.joinpath('docs').glob('*.md'), *ROOT.joinpath('.github').rglob('*.md')]:
            if any(s.startswith('.') and s != '.github' for s in doc.relative_to(ROOT).parts):
                continue
            for ref in re.findall(r'\]\(([^)]+)\)', doc.read_text('utf8')):
                if '://' not in ref and not ref.startswith('#'):
                    target = (doc.parent/ref.split('#')[0]).resolve()
                    self.assertTrue(ROOT in target.parents and target.is_file(), ref)

    def test_synthetic_screenshots_have_no_metadata(self):
        for name in ('dashboard', 'projects'):
            data = (ROOT/'docs/screenshots'/(name+'.png')).read_bytes()
            self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
            offset = 8
            while offset < len(data):
                chunk = data[offset+4:offset+8]
                self.assertIn(chunk, (b'IHDR', b'IDAT', b'IEND'))
                offset += 12 + int.from_bytes(data[offset:offset+4], 'big')
                if chunk == b'IEND':
                    break
            self.assertEqual(offset, len(data))
            self.assertEqual(data[-8:-4], b'IEND')

    def test_distribution_boundaries(self):
        import tempfile
        import shutil
        guard = runpy.run_path(str(ROOT / 'release_guard.py'))
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            for name in guard['APPROVED']:
                (stage/name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT/name, stage/name)
            guard['check_tree'](stage)
            for name in ('TSFlow/backend.py', 'Ester-Studio/app.js', 'model.pt',
                         'chemqueue/extra.py', 'local/history.sqlite3', 'connections.json'):
                with self.subTest(name=name):
                    extra = stage/name
                    extra.parent.mkdir(exist_ok=True)
                    extra.write_text('example', 'utf8')
                    with self.assertRaises(ValueError):
                        guard['check_tree'](stage)
                    extra.unlink()

    def test_sensitive_content(self):
        check = runpy.run_path(str(ROOT / 'release_guard.py'))['check_content']
        for candidate in ['gh'+'p_'+'a'*35, '-----BEGIN '+'PRIVATE KEY-----',
                          'pass'+'word=' + repr('dummy'), '/Us'+'ers/'+'example/secret',
                          'http://'+'localhost/#'+'a'*32]:
            with self.assertRaises(ValueError):
                check('README.md',candidate.encode())
        with self.assertRaises(ValueError):
            check('docs/screenshots/projects.png',b'changed')

    def test_temporary_phone_labels(self):
        import http.client
        import sys
        with patch.object(sys,'path',[str(ROOT/'chemqueue'), *sys.path]):
            import mobile
        snap = dict(observed=1, nodes=[], jobs=[
            dict(id='123.cluster',state='running',elapsed='00:12',cores=2,
                 name='sample-confidential', workdir='not-for-phone'),
            dict(id='unexpected-text', state='queued',elapsed='00:00',cores=1)])
        cache = {'sample-alias':snap}
        pairing = mobile.Pairing(cache)
        with patch.object(mobile, 'choices', return_value=[dict(ip='127.0.0.1')]):
            try:
                pairing.start('127.0.0.1')
                def request():
                    svc=pairing.server
                    conn=http.client.HTTPConnection('127.0.0.1',svc.server_port,timeout=3)
                    try:
                        conn.request('GET','/read',headers={'X-View':svc.code})
                        response=conn.getresponse()
                        self.assertEqual(response.status,200)
                        self.assertEqual(response.getheader('Cache-Control'),'no-store')
                        body=response.read()
                        for text in (b'cluster', b'sample-', b'unexpected', b'not-for-phone'):
                            self.assertNotIn(text,body)
                        return json.loads(body)
                    finally:
                        conn.close()
                rows=request()
                self.assertEqual(rows[0]['account'],'服务器 1')
                self.assertEqual(rows[0]['jobs'][0]['id'],'123')
                cache.clear()
                cache.update({'sample-alt':snap,'sample-alias':snap})
                self.assertEqual([r['account'] for r in request()],['服务器 2','服务器 1'])
            finally:
                pairing.stop()

    def test_disposable_browser_launch(self):
        import http.client
        import sys
        import threading
        from types import SimpleNamespace
        with patch.object(sys,'path',[str(ROOT/'chemqueue'), *sys.path]):
            import app, native
        with app.make_server(SimpleNamespace()) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                key='k'*32
                url=native._launch_url(server, 'http://'+server.address+'/#'+key)
                self.assertNotIn(key,url)
                for status in (302,404):
                    conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=3)
                    try:
                        conn.request('GET',url.split(server.address)[1])
                        response=conn.getresponse()
                        self.assertEqual(response.status,status)
                        self.assertEqual(response.getheader('Location'),'/#'+key if status==302 else None)
                        self.assertEqual(response.getheader('Cache-Control'),'no-store')
                        response.read()
                    finally:
                        conn.close()
            finally:
                server.shutdown()
                thread.join(5)

    def test_upstream_adapters(self):
        import os
        import sys
        import tempfile
        with patch.object(sys, 'path', [str(ROOT/'chemqueue'), *sys.path]):
            import tsflow_local as flow
            import ester_local as es
            import ts_bridge
        with patch.dict(os.environ, CHEMQUEUE_OPEN_TSFLOW='', CHEMQUEUE_OPEN_ESTER=''):
            with patch.object(flow.http.client, 'HTTPConnection') as request:
                self.assertFalse(flow.handle('tsStatus', {})['online'])
                self.assertEqual([], ts_bridge.list_available())
                self.assertFalse(es.handle('esStatus', {})['installed'])
                with self.assertRaises(ValueError):
                    es.handle('esOpen', {})
                request.assert_not_called()
        health = dict(status='ok', worker_enabled=True, calculators_available=1,
                      checkpoints_available=1)
        model = dict(engine='uma', name='uma-s-1p2p1', supported_tasks=['omol'],
                     available=True, capabilities=['single_point'])
        params = dict(calculation='single_point', model=model['name'], xyz=flow._WATER,
                      spin='1', charge='0')
        with patch.object(flow, '_http', side_effect=[health, dict(items=[model])]):
            preview = flow.handle('tsPrepare', params)
            self.assertEqual(preview['atoms'], 3)
        with patch.object(flow, '_http', side_effect=[health, dict(items=[model])]), \
                patch.object(flow.webbrowser, 'open', return_value=True) as browser:
            flow.handle('tsOpen', {})
            browser.assert_called_once_with('http://127.0.0.1:8010/docs')
        with patch.object(flow, '_http', return_value=dict(items=[dict(model, engine='unknown')])):
            with self.assertRaises(ValueError):
                flow._catalog()
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'Ester-Studio.exe'
            exe.touch()
            source = Path(tmp)/'water molecule.xyz'
            source.write_text(flow._WATER, 'utf8')
            with patch.object(es, 'EXE', exe), patch.dict(os.environ, CHEMQUEUE_OPEN_ESTER=str(exe)), \
                    patch.object(es.subprocess, 'Popen') as launch:
                es.open_result(source)
                self.assertEqual(launch.call_args.args[0], [str(exe), str(source)])
                self.assertFalse(launch.call_args.kwargs['shell'])
                self.assertEqual(source.read_text('utf8'), flow._WATER)

    def test_mac_inputs(self):
        lock = json.loads((ROOT/'macos/runtime-lock.json').read_text('utf8'))
        for key in ('aarch64.tgz', 'x86_64.tgz'):
            self.assertIn(key, lock)
        for arch in ('arm64', 'x86_64'):
            for name in ('numpy', 'scipy', 'psutil', 'paramiko'):
                self.assertTrue(any(k.startswith(f'wheels_{arch}/{name}-') for k in lock))
        for key, value in lock.items():
            self.assertRegex(value, r'^[0-9a-f]{64}$')
            self.assertNotIn('..', Path(key).parts)
            self.assertFalse(Path(key).is_absolute())

    def test_mac_retry_and_reject_corrupt_inputs(self):
        import tempfile
        fetch = runpy.run_path(str(ROOT/'macos/prepare.py'))['fetch']
        with tempfile.TemporaryDirectory() as tmp, patch('time.sleep'):
            with patch.dict(fetch.__globals__, {'urlopen': unittest.mock.Mock(side_effect=TimeoutError)}) as scope:
                with self.assertRaises(TimeoutError):
                    fetch(Path(tmp).resolve(), ('aarch64.tgz', '0'*64))
                self.assertEqual(scope['urlopen'].call_count, 3)
            request = unittest.mock.MagicMock()
            request.return_value.__enter__.return_value.read.return_value = b'incomplete'
            with patch.dict(fetch.__globals__, {'urlopen': request}):
                with self.assertRaisesRegex(ValueError, 'Checksum'):
                    fetch(Path(tmp).resolve(), ('aarch64.tgz', '0'*64))
            self.assertFalse(list(Path(tmp).iterdir()))
