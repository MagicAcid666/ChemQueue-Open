"""In-memory PBS demonstration. Never opens a file or a connection."""
import posixpath
import threading
import time


class Demo:
    # Job, application, state, cores, elapsed, used GiB, node
    _samples = {
        'Alpha': [
            ('Water_opt','G16','R',8,'00:15:00',2,'node02'),
            ('Ammonia_freq','G16','R',8,'00:10:00',3,'node03'),
            ('Methane_SP','ORCA','R',4,'00:05:00',1,'node04'),
            ('Demo_forward','G16','Q',8,'',None,''),
            ('Demo_reverse','G16','Q',8,'',None,''),
            ('Water_solv','ORCA','H',4,'',None,''),
            ('Water_freq','G16','S',8,'',None,''),
        ],
        'Beta': [
            ('Ethane_scan','ORCA','R',8,'01:00:00',4,'cn02'),
            ('Butane_conf','G16','R',8,'00:30:00',3,'cn03'),
            ('Oxygen_triplet','ORCA','Q',4,'',None,''),
            ('Water_ESP','G16','Q',4,'',None,''),
            ('Oxygen_singlet','ORCA','H',8,'',None,''),
            ('Ethane_NMR','G16','S',8,'',None,''),
        ],
    }

    def __init__(self):
        self._lock = threading.Lock()
        self._started = time.monotonic()
        self._now = int(time.time())
        self._ids = {'Alpha': 1001, 'Beta': 2001}
        self._jobs, self._files, self._dirs = {}, {}, {}
        for user, examples in self._samples.items():
            home = '/demo/' + user
            self._jobs[user] = []
            self._files[home + '/submit.pbs'] = ('script', 'G16', 'demo_opt')
            self._dirs[home] = ''
            for name, app, state, cores, elapsed, memory, node in examples:
                folder = home + '/' + name
                self._dirs[folder] = home
                self._files[folder + '/submit.pbs'] = ('script', app, name)
                ext = '.gjf' if app == 'G16' else '.inp'
                self._files[folder + '/' + name + ext] = ('file', app, name)
                if app == 'G16':
                    self._files[folder + '/' + name + '.chk'] = ('file', app, name)
                job = self._make_job(user, name, app, folder, cores, state, elapsed, memory, node,
                                     delay=1200)
                self._jobs[user].append(job)
                if state == 'R':
                    for key in ('stdout', 'stderr'):
                        self._files[job[key]] = ('log', app, name)

    @staticmethod
    def _state(job, code):
        # S here denotes a system hold in the sample set. Its PBS state is H.
        job.update(
            rawState='H' if code == 'S' else code,
            state={'R': 'running', 'Q': 'queued', 'H': 'held', 'S': 'held'}[code],
            holdTypes={'H': 'u', 'S': 's'}.get(code, 'n'),
            reason={'Q': '等待空闲计算节点', 'H': '用户挂起', 'S': '系统挂起，等待管理员处理'}.get(code, '')
        )

    def _make_job(self, user, name, app, folder, cores, code='Q', elapsed='', memory=None,
                  node='', delay=0):
        number = self._ids[user]
        self._ids[user] += 1
        job_id = str(number) + ('.pbs01' if user == 'Alpha' else '.pbs02')
        start = sum(int(n) * unit for n, unit in zip(elapsed.split(':'), (3600, 60, 1))) if elapsed else 0
        submitted = int(time.time()) - start - delay
        prefix = folder + '/' + name
        job = dict(
            id=job_id, name=name, user=user, queue='long' if cores >= 32 else 'normal',
            group='', index='', dependencies='', started=submitted+delay if code=='R' else None,
            submittedAt=submitted, queuedAt=submitted, eligibleAt=None,
            finishedAt=None, exitStatus=None, runCount=None,
            elapsed=elapsed, cpuTime='', cores=cores, memory=round(memory * 1024) if memory else None,
            requestedMemory=cores * 2048, node=node, workdir=folder,
            stdout=prefix + ('.log' if app == 'G16' else '.out'), stderr=prefix + '.err',
            submitted=time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(submitted))
        )
        self._state(job, code)
        return job

    @staticmethod
    def _clock(seconds):
        return '%02d:%02d:%02d' % (seconds // 3600, seconds // 60 % 60, seconds % 60)

    def _snapshot(self, job):
        result = job.copy()
        assigned = bool(job['node'])
        result['usageMeta'] = dict(v=1, single=True if assigned else None,
                                   cores=job['cores'] if assigned else None, memory='total',
                                   used=job['memory'] is not None, reason='' if assigned else '执行节点或槽位不明')
        if job['state'] == 'running':
            h, m, s = map(int, job['elapsed'].split(':'))
            seconds = 3600 * h + 60 * m + s + int(time.monotonic() - self._started)
            result['elapsed'] = self._clock(seconds)
            result['cpuTime'] = self._clock(int(seconds * job['cores'] * .94))
        return result

    @staticmethod
    def _path(user, path):
        home = '/demo/' + user
        if not path or path == '~':
            return home
        if path.startswith('~/'):
            path = path[2:]
        path = posixpath.normpath(posixpath.join(home, path))
        if path != home and not path.startswith(home + '/'):
            raise ValueError('演示模式仅可访问当前账号的模拟目录')
        return path

    def _tail(self, path):
        if path not in self._files or self._files[path][0] != 'log':
            raise ValueError('演示任务尚无输出，请选择运行中的作业')
        _, app, name = self._files[path]
        if path.endswith('.err'):
            text = ''
        elif app == 'G16':
            text = ('[演示] Gaussian 16  |  %s\n'
                    ' Step number  18 out of a maximum of  96\n'
                    ' SCF Done:  E(RB3LYP) = -824.17538125 A.U. after 11 cycles\n'
                    ' Item               Value      Threshold  Converged?\n'
                    ' Maximum Force      0.000582   0.000450      NO\n'
                    ' RMS Force          0.000232   0.000300     YES\n'
                    ' Maximum Displ.     0.002761   0.001800      NO\n'
                    ' RMS Displ.         0.001843   0.001200      NO\n'
                    ' Proceeding to the next optimization step.\n' % name)
        else:
            text = ('[演示] ORCA  |  %s\n'
                    ' ITER       Energy (Eh)         Delta-E      RMS-DP\n'
                    '    9   -1688.1697253104     -0.00003431   1.09e-05\n'
                    '   10   -1688.1697285341     -0.00000322   3.17e-06\n'
                    '   11   -1688.1697285707     -0.00000004   4.50e-07\n'
                    ' SCF CONVERGED AFTER 11 CYCLES\n'
                    ' FINAL SINGLE POINT ENERGY   -1688.1697285707\n' % name)
        return dict(path=path, text=text, size=len(text.encode()), mtime=self._now, truncated=False)

    def _browse(self, path):
        if path not in self._dirs:
            raise ValueError('未找到此演示目录')
        items = []
        for child in list(self._dirs) + list(self._files):
            if posixpath.dirname(child) != path:
                continue
            isdir = child in self._dirs
            kind = 'dir' if isdir else self._files[child][0]
            size = None if isdir else {'script': 246, 'file': 1780}.get(kind)
            if kind == 'log':
                size = self._tail(child)['size']
            size = getattr(self, '_upload_sizes', {}).get(child, size)
            items.append(dict(path=child, name=posixpath.basename(child), kind=kind,
                              dir=isdir, size=size, mtime=self._now))
        items.sort(key=lambda r: (not r['dir'], r['name'].lower()))
        return dict(path=path, parent=self._dirs[path], items=items, truncated=False)

    def nodes(self, user):
        size = 64 if user == 'Alpha' else 32
        names = 'node' if user == 'Alpha' else 'cn'
        free = [64,32,0,8,48,-1] if user == 'Alpha' else [32,8,16,0,8,32,8,-1]
        result = []
        for i, n in enumerate(free, 1):
            phase = 'down' if n < 0 else ('busy' if not n else 'idle' if n == size else 'partial')
            result.append(dict(name=names+'%02d' % i, status=phase, total=size,
                used=size-n if n>=0 else None, free=max(n, 0),
                state='down' if n < 0 else ('job-exclusive' if not n else 'free'),
                load=round((size-n)*0.97+0.13, 2) if n>=0 else None,
                memFree=1024*(100+n*2) if n>=0 else None, memTotal=294912 if n>=0 else None,
                physical=262144 if n>=0 else None))
        return result

    def call(self, user, op, payload):
        with self._lock:
            if user not in self._jobs:
                raise ValueError('未知演示账号')
            jobs = self._jobs[user]
            if op == 'nodes':
                return self.nodes(user)
            if op == 'snapshot':
                return dict(jobs=[self._snapshot(j) for j in jobs], nodes=self.nodes(user))
            if op == 'jobs':
                return [self._snapshot(j) for j in jobs]
            if op in ('browse', 'tail', 'submit'):
                path = self._path(user, payload.get('path', ''))
                if op == 'browse':
                    if payload.get('matchFile') and path in self._files:
                        parent = posixpath.dirname(path)
                        items = [f for f in self._browse(parent)['items'] if f['path'] == path]
                        return dict(path=path, parent=parent, items=items, truncated=False)
                    return self._browse(path)
                if op == 'tail':
                    return self._tail(path)
                if path not in self._files or self._files[path][0] != 'script':
                    raise ValueError('请选择演示目录中的 submit.pbs')
                _, app, name = self._files[path]
                job = self._make_job(user, name, app, posixpath.dirname(path), 16)
                jobs.append(job)
                return job['id']
            item = next((j for j in jobs if j['id'] == payload.get('id')), None)
            if not item:
                raise ValueError('该账号下未找到此演示任务')
            if op == 'delete':
                jobs.remove(item)
            elif op == 'hold' and item['state'] == 'queued':
                self._state(item, 'H')
            elif op == 'release' and item['holdTypes'] == 'u':
                self._state(item, 'Q')
            else:
                raise ValueError('当前任务状态不允许此操作，仅可释放用户挂起的任务')
            return {'delete': 'qdel', 'hold': 'qhold', 'release': 'qrls'}[op] + ' accepted: ' + item['id']
