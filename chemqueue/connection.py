"""Local SSH transports. The remote program is sent on stdin, never saved."""
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import shlex
import subprocess
import threading
import time

from profiles import HOSTS, PROFILES

ROOT = Path(__file__).resolve().parent
# Read exactly one request. A server that keeps stdin open should not leave
# Python waiting for EOF. Never run a partial upload if the connection drops.
def remote_command(size):
    loader = ('import sys;f=getattr(sys.stdin,"buffer",sys.stdin);'
              'sys.stderr.write("CQ_PYTHON\\n");sys.stderr.flush();'
              'src=f.read(%d);len(src)==%d or sys.exit(76);'
              'exec(compile(src,"<remote>","exec"))' % (size, size))
    # Keep login startup scripts from consuming the first lines of our input.
    inner = ('if command -v python3 >/dev/null; then py=python3; else py=python; fi; '
             'exec "$py" -B -c '+shlex.quote(loader)+' <&3 3<&-')
    wrapper = 'echo CQ_SHELL >&2; exec bash -lc '+shlex.quote(inner)+' 3<&0 </dev/null'
    return 'bash -c ' + shlex.quote(wrapper)


SOURCE = '\n'.join((ROOT / f).read_text(encoding='ascii')
                    for f in ('pbs.py', 'files_remote.py', 'cluster.py', 'report_remote.py', 'policy_remote.py',
                              'dispatch_remote.py','pipeline_remote.py','resume_remote.py','batch_remote.py',
                              'transfer_remote.py', 'formchk_remote.py', 'slurm_remote.py', 'worker.py'))
PROBE_SOURCE = (ROOT / 'worker.py').read_text(encoding='ascii')
_DOWNLOAD_TIMEOUTS = {'downloadInfo': 40, 'downloadBlock': 120, 'downloadHash': 1800}
_UPLOAD_TIMEOUTS = {'uploadChunk': 90, 'uploadFinish': 900, 'uploadCheck': 900}
READS = ('probe','jobs','nodes','snapshot','tail','browse','joblog','analysis','resultPart','jobFiles',
         'queuePolicy','dispatchAbsent','pipelineStatus','resumeSource','resolveLogs') + tuple(_DOWNLOAD_TIMEOUTS)
# Explicit endpoints must not be silently redirected by a user's SSH aliases,
# connection sharing, proxy commands or options inherited from another app.
SSH_OPTIONS = ['-F', 'none', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
               '-o', 'PreferredAuthentications=publickey',
               '-o', 'UpdateHostKeys=no', '-o', 'ClearAllForwardings=yes',
               '-o', 'ForwardAgent=no', '-o', 'ForwardX11=no', '-o', 'ConnectTimeout=8',
               '-o', 'ServerAliveInterval=8', '-o', 'ServerAliveCountMax=2']


class AccessError(Exception):
    pass


class Unreachable(AccessError):
    pass


class RemoteError(Exception):
    pass


def _endpoint(alias):
    """Validate the transport boundary as well as the editable settings."""
    profile = PROFILES.get(alias)
    if not profile or profile.get('id') != alias:
        raise AccessError('没有此服务器配置，请重新选择。')
    host, port = profile.get('host'), profile.get('port')
    username, scheduler = profile.get('username'), profile.get('scheduler')
    identity = profile.get('keyFile', '')
    if (not isinstance(host, str) or not 1 <= len(host) <= 253 or '%' in host
            or HOSTS.get(alias) != host):
        raise AccessError('请核对服务器地址。')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if (re.fullmatch('[0-9.]+', host) or any(
                not re.fullmatch('[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?', label)
                for label in host.split('.'))):
            raise AccessError('请填写主机名或 IP 地址，不要附带账号、端口或命令。') from None
    if type(port) is not int or not 1 <= port <= 65535:
        raise AccessError('SSH 端口应为 1 至 65535 之间的整数。')
    if not isinstance(username, str) or not re.fullmatch('[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,63}', username):
        raise AccessError('请核对 SSH 登录名。')
    if scheduler not in ('pbs', 'slurm', 'files'):
        raise AccessError('请选择有效的调度方式。')
    if not isinstance(identity, str) or (identity and (
            re.search(r'[\x00-\x1f\x7f%$"]', identity) or identity.startswith(('\\\\','//'))
            or not Path(identity).is_absolute())):
        raise AccessError('密钥文件必须使用本机绝对路径，不允许环境变量或替换符。')
    return host.lower(), port, username, scheduler, identity


def _remote_request(alias, username, scheduler, op, data):
    # A job's local profile ID never determines the POSIX user. The worker
    # checks its actual uid against this profile's configured login name.
    def bind(record):
        if not isinstance(record,dict) or ('user' in record and record['user'] != alias):
            raise AccessError('作业与所选服务器配置不一致，请刷新后重试。')
        return dict(record, user=username) if 'user' in record else record
    payload = dict(bind(data), op=op, user=username, scheduler=scheduler)
    if 'old' in payload:
        if not isinstance(payload['old'],list):
            raise AccessError('作业列表格式无效。')
        payload['old'] = [bind(item) for item in payload['old']]
    if isinstance(payload.get('continuation'), dict):
        payload['continuation'] = bind(payload['continuation'])
    return json.dumps(payload, ensure_ascii=True)


def _local_result(alias, username, scheduler, op, result):
    # Only translate structured identifiers. File contents, user paths and
    # free-form strings must survive a round trip without string replacement.
    def bind(row):
        if not isinstance(row, dict) or row.get('user') != username:
            raise RemoteError('服务器返回的作业所属账号与登录名不一致，请核对连接。')
        return dict(row, user=alias)
    if op == 'jobs':
        return [bind(row) for row in result]
    if op == 'snapshot':
        return dict(result, jobs=[bind(row) for row in result['jobs']])
    if op == 'probe' and (not isinstance(result, dict) or result.get('scheduler') != scheduler):
        raise RemoteError('读取服务器连接信息失败，请检查调度方式。')
    if op in ('probe', 'uploadSubmit'):
        return bind(result)
    return result


def load_paramiko():
    try:
        import paramiko
        return paramiko
    except ImportError:
        raise AccessError('内置 SSH 需要安装 paramiko。')


def _check_identity(identity):
    if identity and not Path(identity).is_file():
        raise AccessError('找不到指定的私钥文件，请检查绝对路径。')
    if identity.lower().endswith('.pub'):
        raise AccessError('请选择私钥文件，不能使用 .pub 公钥文件。')
    if identity.lower().endswith('.ppk'):
        raise AccessError('请选择 OpenSSH 格式的私钥。PuTTY 的 .ppk 需要先在本机转换。')


def _compat_transport(pm, known_rsa):
    """Scope host signature compatibility to a previously verified public key.

    No changes to library globals, client authentication, or other sessions.
    Delegate signature checks to Paramiko's RSA verifier. Only the legacy
    host-key entry accepts SHA-1 and only for the exact known public key.
    """
    if known_rsa is None or known_rsa.get_name() != 'ssh-rsa':
        raise AccessError('兼容模式需要本机已核验的 RSA 主机公钥。请联系管理员核对指纹。')
    from cryptography.hazmat.primitives import hashes
    expected = known_rsa.asbytes()

    class PinnedHostKey(pm.RSAKey):
        HASHES = {'ssh-rsa': hashes.SHA1}

        def verify_ssh_sig(self, data, msg):
            return self.asbytes() == expected and super().verify_ssh_sig(data, msg)

    class PinnedTransport(pm.Transport):
        _key_info = dict(pm.Transport._key_info, **{'ssh-rsa': PinnedHostKey})
        _preferred_keys = tuple(name for name in pm.Transport._preferred_keys
                                if name != 'ssh-rsa') + ('ssh-rsa',)

        @property
        def preferred_keys(self):
            return tuple(name for name in super().preferred_keys
                         if name != 'ssh-rsa-cert-v01@openssh.com')

    return PinnedTransport


def _legacy_enabled(user):
    return PROFILES[user].get('legacyHostRSA') is True


def _host_algorithm_error(user):
    if _legacy_enabled(user):
        return AccessError('无法协商服务器主机签名算法。请联系管理员检查 SSH 配置。')
    return AccessError('无法协商主机签名算法。若管理员确认仅支持 ssh-rsa，请先核对 RSA 主机指纹，再在服务器设置中启用旧式 RSA 兼容并重启。')


def connect(user, password, *, builtin_key=False):
    host, port, username, _, identity = _endpoint(user)
    if builtin_key:
        _check_identity(identity)
    elif not isinstance(password, str) or not password or '\0' in password:
        raise AccessError('请输入有效的登录密码。')
    pm = load_paramiko()
    client = pm.SSHClient()
    try:
        known = os.path.expanduser('~/.ssh/known_hosts')
        # Match OpenSSH and Paramiko's exact, port-qualified host key.
        lookup = host if port == 22 else '[%s]:%d' % (host, port)
        try:
            trusted = pm.HostKeys(known).lookup(lookup)
        except (OSError, ValueError):
            raise AccessError('无法读取本机 known_hosts。请先在终端核对 SSH 指纹。') from None
        if not trusted:
            raise AccessError('未找到本机已信任的主机密钥，请先核对 SSH 指纹。')
        for kind in trusted.keys():
            client.get_host_keys().add(lookup, kind, trusted[kind])
        client.set_missing_host_key_policy(pm.RejectPolicy())
        if builtin_key:
            # Never try other keys or a password when a file was selected.
            auth = dict(key_filename=identity or None, allow_agent=not identity,
                        look_for_keys=not identity)
        else:
            auth = dict(password=password, allow_agent=False, look_for_keys=False)
        if _legacy_enabled(user):
            auth['transport_factory'] = _compat_transport(pm, trusted.get('ssh-rsa'))
        else:
            auth['disabled_algorithms'] = {'keys': ['ssh-rsa', 'ssh-rsa-cert-v01@openssh.com']}
        client.connect(host, port=port, username=username, timeout=12,
                       banner_timeout=15, auth_timeout=15, **auth)
        client.get_transport().set_keepalive(35)
        return client
    except Exception as exc:
        client.close()
        if isinstance(exc, AccessError):
            raise
        if 'no acceptable host key' in str(exc).lower():
            raise _host_algorithm_error(user) from None
        if builtin_key and isinstance(exc, pm.PasswordRequiredException):
            raise AccessError('私钥需要口令，请先在终端加载到 ssh-agent，再用本机 SSH 密钥登录。') from None
        if builtin_key and isinstance(exc, pm.AuthenticationException):
            raise AccessError('服务器未接受内置 SSH 的密钥。请核对登录名及对应私钥。') from None
        if isinstance(exc, pm.AuthenticationException):
            raise AccessError('登录失败，请核对该账号的密码。') from None
        if isinstance(exc, pm.BadHostKeyException):
            raise AccessError('服务器主机密钥已变更。请联系管理员核对。') from None
        if isinstance(exc, (OSError, socket.timeout)):
            raise Unreachable('网络连接失败，请检查网络或 VPN 及本机 known_hosts。') from None
        if builtin_key:
            raise AccessError('内置 SSH 未能连接，请核对私钥格式、口令、主机指纹及服务器允许的算法。') from None
        raise AccessError('未能建立可信的 SSH 连接，请检查主机密钥和网络。') from None


def _timeout_error(op, stderr=b''):
    if op in _DOWNLOAD_TIMEOUTS:
        return Unreachable('下载连接超时，请稍后续传。')
    if op in _UPLOAD_TIMEOUTS:
        return RemoteError('上传请求超时，请检查远程文件后再续传。')
    if op == 'formchk':
        return RemoteError('转换请求超时，请刷新目录核对 .fchk 是否已经生成。')
    if op in READS:
        if b'CQ_PYTHON' in stderr:
            if op == 'probe':
                return RemoteError('SSH 认证已通过，远端环境检测超时。请检查登录节点的 Python 和命令搜索路径。')
            if op in ('snapshot', 'nodes', 'jobs'):
                return RemoteError('SSH 已连接，读取队列或文件系统超时。请稍后刷新，或检查调度器命令是否响应。')
            return RemoteError('SSH 已连接，远端读取超时，请稍后重试。')
        if b'CQ_SHELL' in stderr:
            return RemoteError('SSH 认证已通过，远端启动超时。请检查 Bash 登录脚本及 Python 环境。')
        return RemoteError('SSH 连接或远端启动超时。可切换到「内置 SSH 密钥」，并核对实际主机、端口和跳板要求。')
    return RemoteError('SSH 操作超时。请先核对远端状态，不会自动重复操作。')


def _exec_openssh(user, program, timeout=32, op=None):
    host, port, username, _, identity = _endpoint(user)
    cmd = ['ssh'] + SSH_OPTIONS
    if _legacy_enabled(user):
        cmd += ['-o', 'HostKeyAlgorithms=+ssh-rsa']
    if identity:
        _check_identity(identity)
        cmd += ['-o', 'IdentitiesOnly=yes', '-i', identity]
    cmd += ['-p', str(port), '-l', username, host, remote_command(len(program))]
    try:
        p = subprocess.run(cmd, input=program, capture_output=True, timeout=timeout,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired as exc:
        raise _timeout_error(op, exc.stderr or b'') from None
    except FileNotFoundError:
        raise AccessError('未找到 OpenSSH 客户端。')
    if p.returncode == 255:
        msg = p.stderr.decode('utf8', 'replace').lower()
        if 'no matching host key type' in msg or 'no matching host key algorithm' in msg:
            raise _host_algorithm_error(user)
        if 'host key' in msg or 'host identification' in msg:
            raise AccessError('主机密钥核验失败，请联系管理员核对指纹。')
        if 'bad permissions' in msg or 'unprotected private key' in msg:
            raise AccessError('OpenSSH 拒绝了权限过宽的私钥。请检查本机私钥的文件访问权限。')
        if 'invalid format' in msg or 'error in libcrypto' in msg:
            raise AccessError('私钥格式无法识别，请检查 OpenSSH 私钥文件。')
        if 'permission denied' in msg or 'too many authentication failures' in msg:
            raise AccessError('密钥认证失败。请核对登录名、私钥及 ssh-agent。程序不读取 SSH 配置里的别名和跳板。')
        if 'timed out' in msg or 'timeout' in msg:
            raise Unreachable('未能及时建立 SSH 连接。请核对实际主机、端口、网络和跳板要求。')
        raise Unreachable('无法连接服务器，请检查网络或 VPN 后重试。')
    return p.stdout, p.stderr


def _exec_channel(client, program, timeout=25, op=None):
    channel = client.get_transport().open_session(timeout=10)
    buf = io.BytesIO()
    try:
        channel.settimeout(timeout)
        channel.set_combine_stderr(True)
        channel.exec_command(remote_command(len(program)))
        channel.sendall(program)
        channel.shutdown_write()
        deadline = time.monotonic() + timeout + 5
        while True:
            data = channel.recv(65536)
            if not data:
                break
            buf.write(data)
            if buf.tell() > 16 * 1024 * 1024:
                raise RemoteError('服务器返回数据过长，请缩小读取范围。')
            if time.monotonic() > deadline:
                raise socket.timeout()
        return buf.getvalue(), b''
    except socket.timeout:
        raise _timeout_error(op, buf.getvalue() or b'CQ_SHELL') from None
    finally:
        channel.close()


class Account:
    def __init__(self, user):
        self.user = user
        self.client = None
        self._resume = None
        self.auth = 'off'
        self.probe = None
        self._target = None
        self.lock = threading.RLock()
        self._session = 0

    def _check_target(self):
        target = _endpoint(self.user)
        fingerprint = (target, _legacy_enabled(self.user))
        if self._target is not None and self._target != fingerprint:
            self.close()
            raise AccessError('服务器配置已变化，请重新连接。')
        self._target = fingerprint
        return target

    def close(self):
        with self.lock:
            self._session += 1
            client, self.client = self.client, None
            self.auth = 'off'
            self._resume = None
            self.probe = None
            self._target = None
            if client is not None:
                client.close()

    def login(self, mode, password):
        with self.lock:
            if mode not in ('key', 'keyBuiltin', 'password'):
                raise AccessError('请选择登录方式。')
            if mode == 'password' and not password:
                raise AccessError('请输入密码。')
            self.close()
            try:
                self._check_target()
                if mode == 'password':
                    self.client = connect(self.user, password)
                    self._resume = password
                elif mode == 'keyBuiltin':
                    self.client = connect(self.user, None, builtin_key=True)
                self.auth = mode
                self.probe = self.call('probe', {})
                return self.probe
            except Exception:
                self.close()
                raise

    def restore(self, password):
        with self.lock:
            if password:
                self.close()
                self._check_target()
                self.auth = 'password'
                self._resume = password

    def _connect_read(self):
        try:
            if self.auth == 'keyBuiltin':
                self.client = connect(self.user, None, builtin_key=True)
            else:
                self.client = connect(self.user, self._resume)
        except Unreachable:
            raise
        except AccessError:
            self.close()
            raise

    def _download_request(self, op, program):
        # Each read has a separate OpenSSH process or Paramiko channel. A long
        # full-file digest must not block login, queue refresh or PBS actions.
        timeout = _DOWNLOAD_TIMEOUTS[op]
        with self.lock:
            session = self._session
        for attempt in range(2):
            with self.lock:
                if self.auth == 'off' or session != self._session:
                    raise AccessError('服务器连接已变化，请重新连接原账号后续传。')
                if self.auth in ('password', 'keyBuiltin') and not self.client:
                    self._connect_read()
                client = self.client if self.auth in ('password', 'keyBuiltin') else None
            try:
                if client is None:
                    output = _exec_openssh(self.user, program, timeout=timeout, op=op)
                else:
                    output = _exec_channel(client, program, timeout=timeout, op=op)
            except RemoteError:
                raise
            except Exception as exc:
                if client is None and not isinstance(exc, Unreachable):
                    raise
                # Do not tear down a shared transport on a single channel timeout.
                with self.lock:
                    if client is not None and client is self.client:
                        transport = client.get_transport()
                        if not transport or not transport.is_active():
                            self.client = None
                            client.close()
                if attempt or op == 'downloadHash':
                    raise Unreachable('下载连接中断或超时，请重新连接原账号后续传。') from None
                time.sleep(0.7)
            else:
                with self.lock:
                    if session != self._session or self.auth == 'off':
                        raise AccessError('服务器连接已变化，请重新连接原账号后续传。')
                return output

    def _upload_request(self,op,program):
        # Never retry a write. A slow fsync or digest must not occupy the
        # account lock used by queue polling and the other SSH channels.
        with self.lock:
            if self.auth=='off':
                raise AccessError('请先连接服务器。')
            if self.auth in ('password','keyBuiltin') and not self.client:
                if op!='uploadCheck':
                    raise AccessError('请先刷新队列以重连，再操作。')
                self._connect_read()
            client=self.client if self.auth in ('password','keyBuiltin') else None
        try:
            if client is None:
                return _exec_openssh(self.user,program,timeout=_UPLOAD_TIMEOUTS[op],op=op)
            return _exec_channel(client,program,timeout=_UPLOAD_TIMEOUTS[op],op=op)
        except (AccessError,RemoteError):
            raise
        except Exception:
            raise Unreachable('上传连接中断，请核对远程文件。') from None

    def call(self, op, data):
        with self.lock:
            if self.auth not in ('key', 'keyBuiltin', 'password'):
                raise AccessError('请先连接服务器。')
            _, _, username, scheduler, _ = self._check_target()
        extra = {'timeout':180} if op=='formchk' else {}
        if op=='resumeSource' or op=='uploadSubmit' and data.get('continuation'):
            extra={'timeout':600}
        if op in ('jobs','nodes','snapshot'):
            extra['timeout']=65
        extra['op']=op
        payload = _remote_request(self.user, username, scheduler, op, data)
        program = ('import json\nREQUEST = json.loads(%r)\n' % payload + (PROBE_SOURCE if op=='probe' else SOURCE) + '\n').encode('ascii')
        if op in _DOWNLOAD_TIMEOUTS:
            stdout, stderr = self._download_request(op, program)
        elif op in _UPLOAD_TIMEOUTS:
            stdout, stderr = self._upload_request(op, program)
        else:
            stdout, stderr = self._request(op, program, extra)
        for line in reversed(stdout.splitlines()):
            if line.startswith(b'__LABQUEUE__'):
                response = json.loads(line[len(b'__LABQUEUE__'):])
                if 'error' in response:
                    exc = RemoteError(response['error'])
                    exc.not_sent = response.get('notSent') is True
                    raise exc
                return _local_result(self.user, username, scheduler, op, response['data'])
        # SSH banners, login scripts and traceback text can contain private
        # paths or data. Never forward arbitrary process output to the UI.
        raise RemoteError('服务器未返回有效结果。请确认远端支持 Bash 和 Python。')

    def _request(self, op, program, extra):
        with self.lock:
            if self.auth == 'off':
                raise AccessError('请先连接服务器。')
            if self.auth == 'key':
                try:
                    stdout, stderr = _exec_openssh(self.user, program, **extra)
                except Unreachable:
                    if op not in READS:
                        raise
                    time.sleep(0.7)
                    stdout, stderr = _exec_openssh(self.user, program, **extra)
            else:
                for attempt in range(2):
                    if not self.client:
                        if op not in READS:
                            raise AccessError('请先刷新队列以重连，再操作。')
                        self._connect_read()
                    try:
                        stdout, stderr = _exec_channel(self.client, program, **extra)
                        break
                    except RemoteError:
                        raise
                    except Exception:
                        self.client.close()
                        self.client = None
                        if attempt or op not in READS:
                            raise Unreachable('SSH 会话中断。请先刷新并核对队列，不会重发变更请求。')
        return stdout, stderr

