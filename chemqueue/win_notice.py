"""Windows notification attribution for the local desktop instance only."""
from pathlib import Path
import ctypes
import json
import os
import re
import secrets
import subprocess
import sys
import threading
from xml.etree import ElementTree as ET

APP_ID = 'ChemQueueOpen.Desktop.Panel'
NAME = 'ChemQueue Open'


def bind():
    import pythoncom
    from win32com.shell import shell, shellcon
    from win32com.propsys import propsys, pscon
    root = Path(__file__).resolve().parent
    exe = Path(sys.executable).with_name('pythonw.exe')
    folder = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAMS, None, 0))
    path = folder / (NAME + '.lnk')
    args = f'-B -X utf8 "{root / "app.py"}"'
    if not exe.is_file():
        return False
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                      shell.IID_IShellLink)
    file = link.QueryInterface(pythoncom.IID_IPersistFile)
    key = pscon.PKEY_AppUserModel_ID
    if path.exists():
        file.Load(str(path))
        store = link.QueryInterface(propsys.IID_IPropertyStore)
        if (store.GetValue(key).GetValue() != APP_ID or link.GetArguments() != args or
                Path(link.GetPath(0)[0]) != exe or Path(link.GetWorkingDirectory()) != root):
            return False
    else:
        link.SetPath(str(exe))
        link.SetArguments(args)
        link.SetWorkingDirectory(str(root))
        link.SetIconLocation(str(exe), 0)
        link.SetDescription(NAME)
        store = link.QueryInterface(propsys.IID_IPropertyStore)
        store.SetValue(key, propsys.PROPVARIANTType(APP_ID, pythoncom.VT_LPWSTR))
        store.Commit()
        file.Save(str(path), 0)
    return ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID) == 0


# Only constant code is passed on the command line. A job name cannot become
# PowerShell, XML markup or an activation command. Windows PowerShell has WinRT
# built in, so no new packages or globally registered protocol are needed.
_SHOW = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$data = [Console]::In.ReadToEnd() | ConvertFrom-Json
$manager = [Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]
$xml = [Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom.XmlDocument,ContentType=WindowsRuntime]::new()
$xml.LoadXml($data.xml)
$toast = [Windows.UI.Notifications.ToastNotification,Windows.UI.Notifications,ContentType=WindowsRuntime]::new($xml)
$toast.Tag = $data.tag
$toast.Group = 'ChemQueueOpen'
$sender = $manager::CreateToastNotifier($data.id)
try {
    Register-ObjectEvent -InputObject $toast -EventName Activated -SourceIdentifier open | Out-Null
    Register-ObjectEvent -InputObject $toast -EventName Dismissed -SourceIdentifier done | Out-Null
} catch {}
$sender.Show($toast)
if (Get-EventSubscriber -SourceIdentifier open -ErrorAction SilentlyContinue) {
    $click = Wait-Event -Timeout 10
    if ($click.SourceIdentifier -eq 'open') { [Console]::WriteLine('open') }
}
"""


def payload(title, message):
    root = ET.fromstring('<toast><visual><binding template="ToastGeneric"/></visual></toast>')
    for text in (title, message):
        ET.SubElement(root[0][0], 'text').text = re.sub(r'[\x00-\x1f\ufffe\uffff]', ' ', text)
    return json.dumps(dict(id=APP_ID, tag=secrets.token_hex(7),
                           xml=ET.tostring(root, encoding='unicode'))).encode('ascii')


def deliver(data):
    exe = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    result = subprocess.run([str(exe), '-NoLogo', '-NoProfile', '-NonInteractive',
                             '-WindowStyle', 'Hidden', '-Command', _SHOW],
                            input=data, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                            timeout=22, check=True)
    return result.stdout.strip() == b'open'


def send(title, message, opened, fallback):
    def run():
        try:
            clicked = deliver(payload(title, message))
        except subprocess.TimeoutExpired:
            return  # A timeout after Show must not display a duplicate.
        except Exception:
            fallback()
            return
        if clicked:
            opened()
    threading.Thread(target=run, name='ChemQueueNotice', daemon=True).start()

