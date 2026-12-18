"""An optional, temporary, separate read-only listener. No control or file API."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
import hmac,ipaddress,json,secrets,threading,time,re

_ALLOWED = [ipaddress.ip_network(s) for s in ('10.0.0.0/8','192.168.0.0/16','172.16.0.0/12','100.64.0.0/10')]


def choices():
    import psutil
    result=[]
    for name,addrs in psutil.net_if_addrs().items():
        for addr in addrs:
            try:
                ip=ipaddress.IPv4Address(addr.address)
            except ValueError:
                continue
            if any(ip in net for net in _ALLOWED):
                result.append(dict(name=name,ip=str(ip)))
    return result


def _job_number(job_id):
    number = str(job_id).split('.')[0]
    return number if re.fullmatch(r'[0-9]+(?:_[0-9]+|\[[0-9]*\])?', number) else '—'


class Viewer(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(6)

    def answer(self,status,content=b'',mime='text/plain'):
        self.send_response(status)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Content-Length',str(len(content)))
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        s=self.server
        if self.headers.get('Host')!=s.addr or time.time()>=s.end:
            return self.answer(403)
        if self.path=='/':
            return self.answer(200,Path(__file__).with_name('phone.html').read_bytes(),'text/html')
        if self.path!='/read' or not hmac.compare_digest(self.headers.get('X-View','').encode(),s.code.encode()):
            return self.answer(403)
        rows=[]
        for u,snap in list(s.cache().items()):
            if not snap:
                continue
            nodes=[n for n in snap['nodes'] if n['status'] not in ('down','unknown')]
            with s.label_lock:
                label = s.labels.setdefault(u, '服务器 %d' % (len(s.labels) + 1))
            rows.append(dict(account=label,observed=snap['observed'],nodesObserved=snap.get('nodesObserved') if nodes else None,
              free=sum(n['free'] or 0 for n in nodes) if nodes else None,
              max=max([n['free'] or 0 for n in nodes] or [None]),
              jobs=[dict(id=_job_number(j['id']),state=j['state'],flag=j.get('flag'),elapsed=j['elapsed'],cores=j['cores'])
                    for j in snap['jobs']]))
        if time.time()>=s.end:
            return self.answer(403)
        return self.answer(200,json.dumps(rows).encode(),'application/json')


class Pairing:
    def __init__(self,cache):
        self.cache=cache if callable(cache) else lambda:cache
        self.server=None
        self.lock=threading.RLock()

    def start(self,ip):
        if ip not in [x['ip'] for x in choices()]:
            raise ValueError('请选择本机当前可用的内网或 VPN 地址。')
        with self.lock:
            self.stop()
            srv=ThreadingHTTPServer((ip,0),Viewer)
            srv.addr='%s:%d'%(ip,srv.server_port)
            srv.end=time.time()+3600*8
            srv.cache=self.cache
            srv.labels={}
            srv.label_lock=threading.Lock()
            srv.code=secrets.token_urlsafe(25)
            self.server=srv
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            self.timer=threading.Timer(3600*8,self.stop,args=(srv,))
            self.timer.daemon=True
            self.timer.start()
            return self.info()

    def stop(self,old=None):
        with self.lock:
            if not self.server or (old and self.server!=old):
                return
            self.timer.cancel()
            self.server.end=0
            self.server.shutdown()
            self.server.server_close()
            self.server=None

    def info(self):
        with self.lock:
            s=self.server
            return dict(options=choices(),link='http://'+s.addr+'/#'+s.code if s else '',end=s.end if s else None)

