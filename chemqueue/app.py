"""ChemQueue Open, a loopback-only cluster dashboard."""
import os
import sys
if os.name == 'nt':
    _dirs = [os.path.join(sys.prefix,p) for p in ('','Library/bin','Scripts')]
    os.environ['PATH'] = os.pathsep.join(_dirs+[os.environ.get('PATH','')])
    _dlls = [os.add_dll_directory(d) for d in _dirs if os.path.isdir(d)]
import argparse
from version import VERSION
import folder_scope
import profiles
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import threading
import time
import webbrowser

from connection import Account, AccessError, RemoteError, HOSTS, ROOT, Unreachable
from demo import Demo
from batch import ACCOUNT_RESOURCES
from engine import Services,native,demo_read,validate_result_name
import transfer

ASSETS = {'/': ('index.html', 'text/html'), '/style.css': ('style.css', 'text/css'),
          '/icons.js': ('icons.js', 'text/javascript'), '/app.js': ('app.js', 'text/javascript')}
ASSETS.update({'/setup':('setup.html','text/html'),'/setup.js':('setup.js','text/javascript'),
               '/setup.css':('setup.css','text/css')})
WRITES = ('hold', 'release', 'delete', 'submit')
for script in ('qr','chem','batch','desk','localtools'):
    ASSETS['/'+script+'.js']=(script+'.js','text/javascript')
    if script!='qr':
        ASSETS['/'+script+'.css']=(script+'.css','text/css')


BUNDLES = {
    '/dashboard.css': ('text/css', b'\n', ('style', 'desk', 'chem', 'batch', 'localtools', 'layout','queueview','compare','rescue','packjobs','transfer','batches','quality','timing','transition','energy','flow_form','dispatch','waves','wavepath','matrix','review','conform_view','conform','usage','trajectory','lineage','scan','sensitivity','presets','archive_search','backup','folders','tidy')),
    '/dashboard.js': ('text/javascript', b'\n;\n', ('icons', 'qr', 'app', 'mol_surface', 'chem', 'batch', 'desk', 'localtools','queueview','compare','rescue','packjobs','range_ui','transfer','batches','quality','timing','transition','energy_graph','energy_export','energy_pairs','low_freq','energy','flow_form','dispatch','waves','wavepath','matrix','continuation','review','conform_view','conform','usage','trajectory','lineage','scan','sensitivity','presets','archive_search','backup','folders','tidy')),
}

class Dashboard:
    def __init__(self, demo=False):
        self.demo = Demo() if demo else None
        self.accounts = {u: Account(u) for u in HOSTS}
        self.audit = []
        self.lock = threading.Lock()
        self.key = secrets.token_urlsafe(32)
        self.services=Services(self)
        self.stopped=self.services.stopped
        self.browser = None
        self.ready=bool(HOSTS)

    def entry(self, user, op, target, result, ok):
        with self.lock:
            self.audit.insert(0, dict(user=user, op=op, target=target, result=result,
                                      time=time.time(), ok=ok))
            del self.audit[200:]
            self.services.ledger.record(self.audit[0])

    def api(self, body):
        if not isinstance(body, dict) or not all(isinstance(v, str) for v in body.values()):
            raise ValueError('请求格式错误。')
        op = body.get('op')
        if not op:
            raise ValueError('请输入操作名称。')
        if op == 'presence':
            if not self.browser:
                raise ValueError('当前会话不使用浏览器保活。')
            self.browser.update(body.get('tab',''), body.get('state',''))
            return True
        if op in ('profilesRead','profileSave','profileDelete','profileSelect','profilesStart'):
            profiles.require(not self.demo,'演示模式不访问本机配置。')
            with profiles.LOCK:
                config,rev=profiles.read()
                if op=='profilesRead':
                    return dict(version=VERSION,items=config['profiles'],revision=rev,active=self.ready,browserManaged=self.browser is not None)
                profiles.require(body.get('revision')==rev,'配置已变化，请刷新后再试。')
                if op=='profilesStart':
                    if self.ready:return True
                    profiles.require(any(p['enabled'] for p in config['profiles']),'请先添加并启用至少一台服务器。')
                    profiles.activate()
                    self.accounts={u:Account(u) for u in HOSTS}
                    # Downloads and the dispatcher allocate per-alias state
                    # at construction, just like the polling service.
                    old=self.services
                    self.services=Services(self)
                    self.services.stopped=self.stopped
                    old.ledger.db.close()
                    self.services.start(old.desktop)
                    self.ready=True
                    return True
                if op=='profileDelete':
                    u=body.get('id')
                    if u in self.accounts:
                        profiles.require(self.accounts[u].auth=='off','请先在控制台断开此连接。')
                        profiles.require(u not in self.services.remembered,'请先在连接窗口删除保存的密码。')
                return profiles.save(op,body)
        profiles.require(self.ready,'请先配置服务器。')
        if op == 'init':
            return dict(version=VERSION, demo=bool(self.demo), browserManaged=self.browser is not None,
                        hosts=HOSTS, profiles={u:{k:v for k,v in p.items() if k!='keyFile'} for u,p in profiles.PROFILES.items()}, resources=ACCOUNT_RESOURCES, prefs=self.services.settings(),
                        modes={u: 'demo' if self.demo else a.auth for u, a in self.accounts.items()})
        if op == 'history':
            return self.services.ledger.history()
        if op not in ('jobs','nodes','browse','tail','joblog')+WRITES:
            return self.services.handle(op,body)
        user = body.get('user')
        if user not in HOSTS:
            raise ValueError('请选择服务器。')
        if op in WRITES:profiles.queue_scheduler(user)
        a = self.accounts[user]
        if op=='nodes':
            # Serialize standalone reads with full queue snapshots and sign-out.
            with self.services.fetch[user]:
                try:
                    nodes=self.demo.call(user,op,{}) if self.demo else a.call(op,{})
                except Exception:
                    self.services.observe_nodes(user,[])
                    raise
                self.services.observe_nodes(user,nodes)
                return nodes
        data = {k: body[k] for k in ('id', 'path') if k in body}
        if op == 'browse' and body.get('matchFile') == '1':
            data['matchFile'] = True
        target = data.get('path' if op == 'submit' else 'id')
        if op in WRITES and (not target or target != body.get('confirm')):
            raise ValueError('所选任务或文件与确认信息不一致。')
        if op in ('delete', 'hold', 'release', 'joblog') and not data.get('id'):
            raise ValueError('缺少作业 ID。')
        if op in ('submit', 'tail') and not data.get('path'):
            raise ValueError('请选择文件。')
        origin=None
        if op in ('tail','joblog') and body.get('jobId') and not self.demo:
            origin=self.services.job_record(dict(body,id=body['jobId']))
            if op=='tail' and data['path'] not in (
                    origin['report'].get('path'),origin.get('batchLog'),origin.get('stdout'),origin.get('stderr')):
                raise ValueError('作业与日志路径不匹配，请刷新后重试。')
            if op=='joblog' and (target!=origin['id'] or not origin['active']):
                raise ValueError('作业已变化，请刷新队列后重新选择。')
        if op in ('delete','hold','release','joblog'):
            with self.services.ledger.lock:
                if op!='joblog' and profiles.PROFILES[user]['scheduler']=='slurm':
                    current=next((j for j in self.services.cache.get(user,{}).get('jobs',[]) if j['id']==target),None)
                    if (not current or folder_scope.hidden(self.services.ledger,current)
                            or not current.get('runKey') or current['runKey']!=body.get('runKey')):
                        raise ValueError('作业已变化，请刷新后再确认。')
                    data.update({k:current[k] for k in ('submitted','name','workdir','rawState','holdTypes')})
                if folder_scope.roots(self.services.ledger,user):
                    cached=self.services.cache.get(user,{}).get('jobs',[])
                    if not any(j['id']==target and not folder_scope.hidden(self.services.ledger,j) for j in cached):
                        raise ValueError('作业不在当前监控范围，请刷新后重新选择。')
                    if not self.demo:
                        data.update(folder_scope.policy(self.services.ledger,user))
        try:
            if self.demo:
                if op=='tail' and user=='Alpha' and data.get('path') in (
                        '/demo/Alpha/TS_sample.log','/demo/Alpha/Reactant_opt.log','/demo/Alpha/Failed_SCF.log'):
                    return dict(demo_read(data['path']),truncated=False)
                if op == 'joblog':
                    job = next((j for j in self.demo.call(user, 'jobs', {}) if j['id'] == data['id']), None)
                    if not job:
                        raise ValueError('未找到此任务。')
                    op, data = 'tail', {'path': job['stdout']}
                try:
                    response = self.demo.call(user, op, data)
                except ValueError as exc:
                    exc.not_sent = True
                    raise
            else:
                response = a.call(op, data)
        except Exception as exc:
            if op in WRITES:
                msg = str(exc) if isinstance(exc, (AccessError, RemoteError, ValueError)) else '返回结果不明'
                self.entry(user, op, target, msg, False)
            raise
        if origin:
            r=origin['report']
            if op=='tail' and response.get('path')!=data['path'] and not (
                    data['path']==r.get('scopePath') and response.get('path')==r.get('path')):
                raise ValueError('输出路径已变化，请到远程文件核实。')
            self.services.verify_output(origin,response)
        if op=='jobs':
            return [j for j in response if not folder_scope.hidden(self.services.ledger,j)]
        if op=='browse':
            for item in response['items']:
                if not item['dir']:
                    try:
                        item['downloadName']=validate_result_name(item['name'])
                    except ValueError:
                        pass
        if op in WRITES:
            self.entry(user, op, target, response, True)
            if op=='submit':
                self.services.ledger.register(dict(user=user,id=response,name=target.rsplit('/',1)[-1],
                                                   workdir=target.rsplit('/',1)[0]))
        return response

    def close(self):
        self.stopped.set()
        self.services.review.close()
        self.services.ranges.close()
        self.services.dispatcher.close()
        self.services.wave.close()
        if self.services.starlogs:
            self.services.starlogs.stop()
        transfer.close(self.services)
        self.services.pair.stop()
        for a in self.accounts.values():
            a.close()


class BrowserWatch:
    """Limit the lifetime of browser-only sessions without affecting the tray."""
    def __init__(self):
        self.lock = threading.Lock()
        self.tabs = {}
        self.closed = {}
        self.deadline = time.monotonic() + 120

    def update(self, tab, state):
        if not re.fullmatch(r'[0-9a-f]{32}', tab) or state not in ('alive', 'left', 'frozen', 'resumed'):
            raise ValueError('无效的浏览器会话。')
        with self.lock:
            now = time.monotonic()
            self.closed = {k:v for k,v in self.closed.items() if v>now}
            if tab in self.closed:
                return
            if state=='left':
                self.closed[tab]=now+180
                self.tabs.pop(tab,None)
                if not self.tabs:
                    self.deadline=now+12
            elif state=='frozen':
                self.tabs[tab]=now+3600
            elif state=='resumed' or self.tabs.get(tab,0)<=now+180:
                self.tabs[tab]=now+180

    def expired(self):
        with self.lock:
            now = time.monotonic()
            if self.tabs:
                self.tabs = {k:v for k,v in self.tabs.items() if v > now}
                if not self.tabs:
                    self.deadline = now + 12
            return not self.tabs and now >= self.deadline


class LocalHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def send(self, data, mime='application/json', status=200):
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy',
                         "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
                         "base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get('Host') != self.server.address:
            return self.send(b'', status=404)
        if native and native.handle_launch(self):
            return
        if self.path in BUNDLES:
            mime, sep, names = BUNDLES[self.path]
            ext = self.path[self.path.rfind('.'):]
            prefix = b"'use strict';\n" if ext == '.js' else b''
            return self.send(prefix + sep.join((ROOT/(name+ext)).read_bytes() for name in names), mime)
        if self.path not in ASSETS:
            return self.send(b'', status=404)
        filename, mime = ASSETS['/setup' if self.path=='/' and not self.server.app.ready else self.path]
        self.send((ROOT / filename).read_bytes(), mime)

    def do_POST(self):
        app = self.server.app
        if (self.headers.get('Host') != self.server.address or self.path != '/api'
                or self.headers.get('Origin') != 'http://' + self.server.address
                or self.headers.get_content_type() != 'application/json'
                or not hmac.compare_digest(self.headers.get('X-Lab-Key', '').encode('utf8'),
                                           app.key.encode('ascii'))):
            return self.send(b'', status=403)
        try:
            length = int(self.headers['Content-Length'] or '0')
            if not 0 < length <= 3*1024*1024:
                raise ValueError('无效请求。')
            body = json.loads(self.rfile.read(length))
            if isinstance(body, dict) and body.get('op') == 'quit':
                response = {'data': True}
                app.stopped.set()
            else:
                response = {'data': app.api(body)}
        except Unreachable as exc:
            response = {'error':str(exc)}
        except AccessError as exc:
            response = {'error': str(exc), 'login': True, 'notSent': True}
        except (ValueError, RemoteError) as exc:
            response = {'error': str(exc), 'notSent': getattr(exc, 'not_sent', False)}
        except Exception:
            response = {'error': '请求失败。请刷新队列，确认任务状态后再操作。'}
        try:
            self.send(json.dumps(response,allow_nan=False).encode('utf8'))
        except (BrokenPipeError,ConnectionResetError):
            pass
        except ValueError:
            self.send(b'{"error":"Invalid numeric result"}')


class LocalServer(ThreadingHTTPServer):
    request_queue_size = 48


def make_server(app, port=0):
    server = LocalServer(('127.0.0.1', port), LocalHandler)
    server.app = app
    server.address = '127.0.0.1:%d' % server.server_port
    return server


def _instance_lock(folder):
    """OS-owned lock for all processes using this installation's live ledger."""
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    handle=(folder/'panel.lock').open('a+b')
    try:
        handle.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def main():
    p = argparse.ArgumentParser(description='ChemQueue')
    p.add_argument('--demo', action='store_true')
    p.add_argument('--no-browser', action='store_true')
    p.add_argument('--browser', action='store_true')
    p.add_argument('--tray', action='store_true')
    args = p.parse_args()
    profiles.activate(args.demo)
    desktop=bool(not args.no_browser and not args.browser and native and native.available())
    if desktop and native.reopen(args.demo):
        return
    guard=None if args.demo else _instance_lock(profiles.DATA/'local')
    if not args.demo and guard is None:
        if native and native.reopen(False):
            return
        message='本机记录库正在使用或无法锁定。请回到已打开的 ChemQueue 窗口或浏览器标签页。'
        if sys.platform=='darwin':
            raise RuntimeError(message)
        if os.name=='nt' and not sys.stdout and not args.tray:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,message,'ChemQueue',64)
        else:
            print(message)
        return
    try:
        _run(args,desktop)
    finally:
        if guard:
            guard.close()


def _run(args,desktop):
    app = Dashboard(args.demo)
    with make_server(app) as server:
        url = 'http://' + server.address + '/#' + app.key
        app.services.start(desktop)
        print('ChemQueue' + ('  ·  离线演示' if args.demo else '  ·  本机面板'))
        print('请保留此窗口。关闭窗口或按 Ctrl+C 结束本次连接。')
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            if desktop:
                try:
                    native.run(server,url,demo=args.demo,start_hidden=args.tray)
                    return
                except Exception:
                    app.services.desktop=False
            if not args.no_browser:
                app.browser = BrowserWatch()
            if native is None:
                raise RuntimeError('缺少本地启动组件，请检查程序文件。')
            if sys.platform=='darwin' and not args.no_browser:
                import subprocess
                subprocess.run(['/usr/bin/open',native._launch_url(server,url)],check=True)
            elif args.no_browser or not webbrowser.open(native._launch_url(server, url)):
                if getattr(sys, 'frozen', False) and not args.no_browser:
                    raise RuntimeError('无法打开浏览器。请确认 Edge 或系统默认浏览器可用。')
                print('请在 60 秒内用本机浏览器打开一次性链接，请勿分享。超时请重新启动面板。\n'
                      + native._launch_url(server, url), flush=True)
            while not app.stopped.wait(0.5):
                if app.browser and app.browser.expired():
                    app.stopped.set()
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            app.close()


if __name__ == '__main__':
    main()

