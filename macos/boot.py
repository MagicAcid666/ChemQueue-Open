"""ChemQueue Open for macOS. Launched in isolated mode with bytecode writes disabled."""
from pathlib import Path
import json
import platform
import subprocess
import sys

root = Path(__file__).resolve().parent
arch = platform.machine()
runtime = root / arch
sys.path[:0] = [str(root/'chemqueue'), str(runtime/'lib/python3.12/site-packages')]

def self_test():
    import app, connection, profiles, sqlite3, psutil, paramiko
    from _cq_scipy._lsap import linear_sum_assignment
    from _cq_scipy._distance_pybind import cdist_euclidean as cdist
    from numpy import array
    assert sys.platform == 'darwin' and Path(sys.executable).resolve().parent==runtime/'bin'
    assert sys.version_info[:2]==(3,12) and sys.flags.isolated
    assert linear_sum_assignment(cdist(array([[1.],[0.]]),array([[0.],[1.]])))[1].tolist()==[1,0]
    assert paramiko.SSHClient and psutil.Process().pid
    compile(connection.SOURCE,'worker.py','exec')
    for route,(_,_,names) in app.BUNDLES.items():
        for name in names:
            assert (app.ROOT/(name+Path(route).suffix)).is_file()
    profiles.activate(True)
    panel=app.Dashboard(True)
    try:
        for key in profiles.HOSTS:
            assert panel.api(dict(op='snapshot',user=key))['jobs']
        data=panel.api(dict(op='cfExample'))
        assert panel.api(dict(op='cfAnalyze',data=json.dumps(dict(items=data))))['record']['simulated']
    finally:
        panel.close()
    print('ChemQueue Open macOS offline checks passed',arch)

if __name__=='__main__':
    if sys.argv[1:]==['--self-test']:
        self_test()
    else:
        try:
            import app
            sys.argv[1:]=[x for x in sys.argv[1:] if x=='--demo']
            app.main()
        except Exception as exc:
            msg='无法启动，请确认已完整解压、系统为 macOS 14 或更高版本，并检查默认浏览器与本机数据目录。'
            if isinstance(exc,(ValueError,RuntimeError)):
                msg=str(exc)[:256]
            subprocess.run(['/usr/bin/osascript','-e','on run argv','-e',
                            'display alert "ChemQueue Open" message (item 1 of argv)',
                            '-e','end run',msg],check=False)
            raise SystemExit(1)
