"""ChemQueue desktop integration. All Windows-only imports are lazy.

The HTTP server belongs to the caller. The tray owns only the isolated Edge
instance it launches, never an existing user browser or its profile.
"""
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import queue
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time


ROOT = Path(__file__).resolve().parent
_RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
_RUN_NAME = 'ChemQueueOpen'
from profiles import PROFILES, DATA, binding
_OPEN = 0x8000 + 530
_TRAY = _OPEN + 1
_tickets = {}
_ticket_lock = threading.Lock()
_dialog_lock = threading.Lock()
_desktop = None


def _edge():
    for key in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA'):
        folder = os.environ.get(key)
        if folder:
            exe = Path(folder) / 'Microsoft' / 'Edge' / 'Application' / 'msedge.exe'
            if exe.is_file():
                return str(exe)
    return ''


def available():
    if sys.platform != 'win32' or not _edge():
        return False
    try:
        import win32api, win32gui, win32con, win32process, win32cred
        return True
    except (ImportError, OSError):
        return False


def vault_available():
    try:
        import win32cred
        return True
    except (ImportError,OSError):
        return False


def _credential_key(user):
    return 'ChemQueueOpen/SSH/'+binding(PROFILES[user])


def get_password(user):
    target = _credential_key(user)
    try:
        import win32cred
        obj = win32cred.CredRead(target, win32cred.CRED_TYPE_GENERIC, 0)
        if obj.get('UserName') != PROFILES[user]['username']:
            return ''
        value = obj.get('CredentialBlob') or ''
        return value if isinstance(value, str) else bytes(value).decode('utf-16-le')
    except Exception:
        # Absence, a locked vault or an unsupported platform requires a new login.
        return ''


def save_password(user, password):
    target = _credential_key(user)
    if not isinstance(password, str) or not password or '\0' in password:
        raise ValueError('密码为空或格式错误。')
    try:
        import win32cred
        # Let pywin32 encode Unicode for CredWrite. The installed binding
        # rejects bytes on write, although CredRead may return UTF-16 bytes.
        win32cred.CredWrite(dict(Type=win32cred.CRED_TYPE_GENERIC, TargetName=target,
                                 UserName=PROFILES[user]['username'], Comment='ChemQueue Open SSH',
                                 CredentialBlob=password,
                                 Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE), 0)
    except Exception:
        raise ValueError('未能将此账号保存到 Windows 凭据管理器。') from None
    return True


def forget_password(user):
    target = _credential_key(user)
    try:
        import win32cred
        win32cred.CredDelete(target, win32cred.CRED_TYPE_GENERIC, 0)
    except Exception as exc:
        if getattr(exc, 'winerror', None) != 1168:
            raise ValueError('未能删除此账号的 Windows 凭据。') from None
    return True


def _startup_command():
    if getattr(sys, 'frozen', False):
        return subprocess.list2cmdline([sys.executable, '--tray'])
    exe = Path(sys.executable).with_name('pythonw.exe')
    if not exe.is_file():
        exe = Path(sys.executable)
    return subprocess.list2cmdline([str(exe), '-B', '-X', 'utf8',
                                    str(ROOT / 'app.py'), '--tray'])


def startup_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            command, _ = winreg.QueryValueEx(key, _RUN_NAME)
            return command == _startup_command()
    except (ImportError, OSError):
        return False


def set_startup(enabled):
    if type(enabled) is not bool:
        raise ValueError('无效的开机启动参数。')
    try:
        import winreg
        mode = winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, mode) as key:
            try:
                previous = winreg.QueryValueEx(key, _RUN_NAME)[0]
            except FileNotFoundError:
                previous = None
            if previous is not None and previous != _startup_command():
                raise ValueError('已有同名的其他启动项，请在 Windows 中核对。')
            if enabled:
                winreg.SetValueEx(key, _RUN_NAME, 0, winreg.REG_SZ, _startup_command())
            elif previous is not None:
                winreg.DeleteValue(key, _RUN_NAME)
    except (ImportError, OSError):
        raise ValueError('无法修改当前 Windows 账号的开机启动项。') from None
    return True


def _initial_folder(value):
    if value:
        p = Path(str(value))
        if p.is_absolute() and not str(p).startswith(('\\\\', '//')) and p.is_dir():
            return str(p)
    for name in ('Downloads', 'Documents', ''):
        candidate = Path.home() / name
        if candidate.is_dir():
            return str(candidate)


def _filename(value):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_',
                  PureWindowsPath(str(value)).name).strip(' .')[:180].rstrip(' .')
    if not name or PureWindowsPath(name).is_reserved():
        return 'ChemQueue.txt'
    return name


def _dialog(initial, name=None):
    if sys.platform == 'darwin':
        import mac_dialogs
        return mac_dialogs.choose('folder' if name is None else 'save',
                                  initial=_initial_folder(initial), name=name or '')
    # A new Tcl interpreter belongs to the calling thread only. Serializing
    # dialogs also prevents overlapping confirmations on parallel HTTP calls.
    with _dialog_lock:
        try:
            import tkinter
            from tkinter import filedialog
            window = tkinter.Tk()
            try:
                window.withdraw()
                window.attributes('-topmost', True)
                options = dict(parent=window, initialdir=_initial_folder(initial))
                if name is None:
                    return filedialog.askdirectory(title='ChemQueue · 选择下载目录',
                                                   mustexist=True, **options) or ''
                return filedialog.asksaveasfilename(
                    title='ChemQueue · 另存为', initialfile=name,
                    confirmoverwrite=True, defaultextension=Path(name).suffix, **options) or ''
            finally:
                window.destroy()
        except Exception:
            raise ValueError('无法打开系统文件对话框。请检查本机桌面环境。') from None


def choose_folder(initial=''):
    return _dialog(initial)


def show_folder(folder):
    if sys.platform == 'darwin':
        subprocess.run(['/usr/bin/open', str(Path(folder).resolve(strict=True))], check=True)
    elif os.name=='nt':
        os.startfile(str(folder))
    else:
        raise ValueError('请从文件管理器打开结果目录。')


def save_as(name, bytes_data):
    if not isinstance(bytes_data, (bytes, bytearray)):
        raise ValueError('无效的导出文件。')
    selected = _dialog('', _filename(name))
    if not selected:
        return ''
    target = Path(selected)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=str(target.parent), delete=False) as output:
            tmp = Path(output.name)
            output.write(bytes_data)
        os.replace(str(tmp), str(target))
    except OSError:
        raise ValueError('无法保存文件。请检查目标位置是否可写。') from None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return str(target)


def _launch_url(server, url):
    # Never expose the session key in the Edge command line. The disposable
    # ticket becomes invalid on the first GET or after 60 seconds.
    address = server.address
    if not re.fullmatch(r'127\.0\.0\.1:[0-9]{1,5}', address):
        raise ValueError('仅支持本机面板。')
    origin = 'http://' + address
    if not url.startswith(origin + '/#') or not re.fullmatch(
            r'[a-zA-Z0-9_-]{20,128}', url[len(origin) + 2:]):
        raise ValueError('无效的本机面板地址。')
    path = '/_labqueue/' + secrets.token_urlsafe(32)
    with _ticket_lock:
        _tickets[id(server)] = (path, url[len(origin):], time.monotonic() + 60)
    return origin + path


def handle_launch(handler):
    if not handler.path.startswith('/_labqueue/'):
        return False
    if handler.headers.get('Host') != handler.server.address:
        return False
    with _ticket_lock:
        entry = _tickets.get(id(handler.server))
        if not entry or entry[0] != handler.path:
            return False
        del _tickets[id(handler.server)]
    if time.monotonic() >= entry[2]:
        return False
    handler.send_response(302)
    handler.send_header('Location', entry[1])
    handler.send_header('Cache-Control', 'no-store')
    handler.send_header('Referrer-Policy', 'no-referrer')
    handler.send_header('Content-Length', '0')
    handler.end_headers()
    return True


def _class_name(demo):
    identity = str(DATA).lower() + '\0' + str(Path.home()).lower()
    return 'ChemQueueOpen.Tray.' + hashlib.sha256(identity.encode()).hexdigest()[:20] + (
        '.Demo' if demo else '.Live')


def reopen(demo=False):
    try:
        import win32gui as gui
        hwnd = gui.FindWindow(_class_name(demo), None)
        if hwnd:
            gui.PostMessage(hwnd, _OPEN, 0, 0)
            return True
    except Exception:
        pass
    return False


def _short(value, units):
    clean = ' '.join(str(value).replace('\0', '').split())
    return clean.encode('utf-16-le', 'replace')[:units * 2].decode('utf-16-le', 'ignore')


def notify(title, message):
    shell = _desktop
    if shell is None:
        return False
    try:
        shell.pending.put_nowait((_short(title, 63), _short(message, 255)))
        return True
    except queue.Full:
        return False


class _RelaunchedEdge:
    """An Edge instance started by its launcher, isolated by this session's profile."""
    def __init__(self, process):
        self.process = process
        self.pid = process.pid

    def poll(self):
        return None if self.process.is_running() else 0

    def wait(self, timeout):
        import psutil
        try:
            return self.process.wait(timeout=timeout)
        except psutil.NoSuchProcess:
            return 0
        except psutil.TimeoutExpired:
            raise subprocess.TimeoutExpired('ChemQueue Edge', timeout) from None

    def terminate(self):
        # Only request close through the owned window. Never kill an adopted PID.
        pass


def _profile_process(profile):
    try:
        import psutil
    except ImportError:
        return None
    expected = '--user-data-dir=' + str(profile)
    for process in psutil.process_iter(['name']):
        try:
            if (process.info['name'] or '').lower() != 'msedge.exe':
                continue
            args = process.cmdline()
            if (expected in args and not any(a.startswith('--type=') for a in args)
                    and any(a.startswith('--app=http://127.0.0.1:') for a in args)
                    and os.path.normcase(process.exe()) == os.path.normcase(_edge())):
                return _RelaunchedEdge(process)
        except (psutil.Error, OSError):
            continue
    return None


class _Desktop:
    def __init__(self, server, url, demo):
        import win32api, win32gui, win32con, win32process
        self.gui, self.con = win32gui, win32con
        self.pid_for_window = win32process.GetWindowThreadProcessId
        self.server, self.url = server, url
        self.stop = server.app.stopped
        self.demo = demo
        self.title = 'ChemQueue Open' + (' · 离线演示' if demo else ' · 计算任务')
        self.class_name = _class_name(demo)
        self.instance = win32api.GetModuleHandle(None)
        self.tray = self.icon = self.hwnd = None
        self.shared_icon = False
        self.browser = self.profile = None
        self.pending = queue.Queue(maxsize=100)
        self.next_notice = self.started = 0
        self.explorer = self.gui.RegisterWindowMessage('TaskbarCreated')
        self.hint_shown = False
        self.named_notices = False
        self.registered = False

    def _add_tray(self):
        g = self.gui
        g.Shell_NotifyIcon(g.NIM_ADD, (self.tray, 1, g.NIF_ICON | g.NIF_TIP | g.NIF_MESSAGE,
                                       _TRAY, self.icon, self.title))

    def create(self):
        g, c = self.gui, self.con
        # Portable builds use the tray for desktop alerts. Do not register
        # a persistent Start menu shortcut to a movable application.
        if not self.demo and not getattr(sys, 'frozen', False):
            try:
                import win_notice
                self.named_notices = win_notice.bind()
            except Exception:
                pass
        cls = g.WNDCLASS()
        cls.lpszClassName, cls.hInstance = self.class_name, self.instance
        cls.lpfnWndProc = {self.explorer: self._dispatch, _OPEN: self._dispatch,
                           c.WM_COMMAND: self._dispatch,
                           _TRAY: self._dispatch, c.WM_CLOSE: self._dispatch,
                           c.WM_ENDSESSION: self._dispatch}
        g.RegisterClass(cls)
        self.registered = True
        self.tray = g.CreateWindow(self.class_name, self.title, 0, 0, 0, 0, 0,
                                   0, 0, self.instance, None)
        try:
            self.icon = g.LoadImage(0, str(ROOT / 'LabQueue.ico'), c.IMAGE_ICON,
                                    0, 0, c.LR_LOADFROMFILE | c.LR_DEFAULTSIZE)
        except Exception:
            self.icon = g.LoadIcon(0, c.IDI_APPLICATION)
            self.shared_icon = True
        self._add_tray()

    def _dispatch(self, hwnd, msg, w, l):
        c = self.con
        try:
            if msg == self.explorer:
                self._add_tray()
            elif msg == c.WM_CLOSE or (msg == c.WM_ENDSESSION and w):
                self.stop.set()
            elif msg == _OPEN or (msg == _TRAY and l in (c.WM_LBUTTONUP, c.WM_LBUTTONDBLCLK, 0x405)):
                self.open()
            elif msg == _TRAY and l == c.WM_RBUTTONUP:
                self.menu()
            elif msg == c.WM_COMMAND:
                command = w & 0xffff
                if command == 1:
                    self.open()
                elif command == 2:
                    self._hide()
                elif command == 3:
                    self.stop.set()
        except Exception:
            notify('ChemQueue', '无法恢复窗口，请从托盘退出并重新启动。')
        return 0

    def menu(self):
        g, c = self.gui, self.con
        menu = g.CreatePopupMenu()
        try:
            g.AppendMenu(menu, c.MF_STRING, 1, '打开 ' + self.title)
            g.AppendMenu(menu, c.MF_STRING, 2, '最小化到托盘')
            g.AppendMenu(menu, c.MF_SEPARATOR, 0, '')
            g.AppendMenu(menu, c.MF_STRING, 3, '退出 ChemQueue Open')
            x, y = g.GetCursorPos()
            try:
                g.SetForegroundWindow(self.tray)
            except Exception:
                pass
            g.TrackPopupMenu(menu, c.TPM_LEFTALIGN | c.TPM_RIGHTBUTTON,
                             x, y, 0, self.tray, None)
            g.PostMessage(self.tray, c.WM_NULL, 0, 0)
        finally:
            g.DestroyMenu(menu)

    def _own(self, hwnd):
        if not hwnd or not self.browser or self.browser.poll() is not None:
            return False
        try:
            return self.pid_for_window(hwnd)[1] == self.browser.pid
        except Exception:
            return False

    def _window(self):
        if self._own(self.hwnd):
            return self.hwnd
        self.hwnd = None
        if self.browser and self.browser.poll() is None:
            g = self.gui

            def check(hwnd, unused):
                try:
                    if (self.hwnd is None and self._own(hwnd) and g.IsWindowVisible(hwnd)
                            and g.GetClassName(hwnd) == 'Chrome_WidgetWin_1'
                            and not g.GetWindow(hwnd, self.con.GW_OWNER)):
                        self.hwnd = hwnd
                except Exception:
                    pass
                return True
            g.EnumWindows(check, None)
        return self.hwnd

    def open(self):
        hwnd = self._window()
        if hwnd:
            g, c = self.gui, self.con
            g.ShowWindow(hwnd, c.SW_RESTORE if g.IsIconic(hwnd) else c.SW_SHOW)
            try:
                g.SetForegroundWindow(hwnd)
            except Exception:
                pass
            return
        if self.browser:
            if self.browser.poll() is None and time.monotonic() - self.started < 10:
                return
            self._close_browser()
        target = _launch_url(self.server, self.url)
        self.profile_root = (Path(tempfile.gettempdir()) if self.demo else DATA/'local'/'webview')
        self.profile_root.mkdir(exist_ok=True,parents=True)
        self.profile_root = self.profile_root.resolve()
        self.profile = Path(tempfile.mkdtemp(prefix='ChemQueueOpen-',dir=str(self.profile_root))).resolve()
        self.profile_id = os.stat(self.profile).st_ino
        default = self.profile / 'Default'
        default.mkdir()
        preferences = {'credentials_enable_service': False,
                       'profile': {'password_manager_enabled': False},
                       'autofill': {'profile_enabled': False, 'credit_card_enabled': False}}
        if not self.demo:
            preferences['download']={'default_directory':str(DATA/'downloads'),'prompt_for_download':False}
        (default / 'Preferences').write_text(json.dumps(preferences), encoding='utf-8')
        self.started = time.monotonic()
        self.next_probe = 0
        self.browser = subprocess.Popen([
            _edge(), '--user-data-dir=' + str(self.profile), '--inprivate',
            '--no-first-run', '--no-default-browser-check', '--disable-sync',
            '--disable-background-mode', '--disable-extensions', '--app=' + target],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _hint(self):
        if not self.hint_shown:
            self.hint_shown = True
            notify(self.title, '面板仍在后台运行。点击托盘图标恢复，右键菜单可退出。')

    def _hide(self):
        hwnd = self._window()
        if hwnd:
            self.gui.ShowWindow(hwnd, self.con.SW_HIDE)
            self._hint()

    def _close_browser(self):
        try:
            hwnd = self._window()
            if hwnd:
                self.gui.PostMessage(hwnd, self.con.WM_CLOSE, 0, 0)
            if self.browser:
                try:
                    self.browser.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    # The only process ever stopped is this instance's app.
                    self.browser.terminate()
                    self.browser.wait(timeout=2)
        except Exception:
            pass
        still_running = self.browser is not None and self.browser.poll() is None
        self.browser = self.hwnd = None
        if still_running:
            # An isolated Edge instance may take longer to release its files.
            self.profile = None
        if self.profile is not None:
            folder, self.profile = self.profile, None
            for _ in range(5):
                try:
                    if (folder.parent == self.profile_root
                            and folder.name.startswith('ChemQueueOpen-') and folder.resolve() == folder
                            and folder.stat().st_ino == self.profile_id):
                        shutil.rmtree(str(folder))
                    break
                except FileNotFoundError:
                    break
                except OSError:
                    time.sleep(.12)

    def _flush(self):
        if time.monotonic() < self.next_notice:
            return
        try:
            item = self.pending.get_nowait()
        except queue.Empty:
            return
        title, message = item[:2]
        g = self.gui
        if self.named_notices and len(item) == 2:
            import win_notice
            def opened():
                if not self.stop.is_set():
                    g.PostMessage(self.tray, _OPEN, 0, 0)
            def fallback():
                try:
                    self.pending.put_nowait((title, message, 'legacy'))
                except queue.Full:
                    pass
            win_notice.send(title, message, opened, fallback)
            self.next_notice = time.monotonic() + 5
            return
        try:
            g.Shell_NotifyIcon(g.NIM_MODIFY, (self.tray, 1, g.NIF_INFO, 0, self.icon, '',
                                               message, 7500, title, g.NIIF_INFO))
            self.next_notice = time.monotonic() + 5
        except Exception:
            pass

    def loop(self):
        while not self.stop.is_set():
            if self.gui.PumpWaitingMessages():
                self.stop.set()
                break
            if self.browser:
                if self.browser.poll() is not None:
                    with _ticket_lock:
                        unopened = id(self.server) in _tickets
                    # The Windows Edge launcher can exit before the actual
                    # browser for this new profile has created a window.
                    now = time.monotonic()
                    if now - self.started < 15 and not self.hwnd and not isinstance(self.browser, _RelaunchedEdge):
                        if now >= self.next_probe:
                            self.next_probe = now + .6
                            child = _profile_process(self.profile)
                            if child is not None:
                                self.browser = child
                        if unopened or isinstance(self.browser, _RelaunchedEdge):
                            self.stop.wait(.15)
                            continue
                    self._close_browser()
                    if unopened:
                        raise RuntimeError('Edge 未能启动。')
                    self._hint()
                else:
                    if time.monotonic() - self.started > 30:
                        with _ticket_lock:
                            if id(self.server) in _tickets:
                                raise RuntimeError('Edge 未能加载本机面板。')
                    hwnd = self._window()
                    if hwnd:
                        try:
                            if self.gui.IsIconic(hwnd) and self.gui.IsWindowVisible(hwnd):
                                self._hide()
                        except Exception:
                            pass
            self._flush()
            self.stop.wait(.15)

    def close(self):
        self._close_browser()
        with _ticket_lock:
            _tickets.pop(id(self.server), None)
        g = self.gui
        if self.tray:
            try:
                g.Shell_NotifyIcon(g.NIM_DELETE, (self.tray, 1))
            except Exception:
                pass
            g.DestroyWindow(self.tray)
        if self.icon and not self.shared_icon:
            g.DestroyIcon(self.icon)
        if self.registered:
            g.UnregisterClass(self.class_name, self.instance)


def run(server, url, demo=False, start_hidden=False):
    """Run on the main thread. The caller shuts down the HTTP service."""
    global _desktop
    if not available():
        raise RuntimeError('本机未找到 Edge 或 Windows 桌面组件。')
    if reopen(demo):
        server.app.stopped.set()
        return
    shell = _Desktop(server, url, demo)
    try:
        shell.create()
        _desktop = shell
        if not start_hidden:
            shell.open()
        shell.loop()
    finally:
        _desktop = None
        shell.close()
