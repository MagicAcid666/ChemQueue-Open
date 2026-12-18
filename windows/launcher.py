"""Windowed entry point. The offline diagnostics never load live profiles."""
import multiprocessing
import sys
from pathlib import Path

def check(app):
    import json
    import connection, profiles, native, review_zip
    import tkinter, win32api, win32gui, win32cred, psutil
    from scipy.optimize import linear_sum_assignment
    from scipy.spatial.distance import cdist
    from numpy import array
    def require(ok):
        if not ok:
            raise RuntimeError('离线自检未通过')
    ssh = connection.load_paramiko()
    require(ssh.SSHClient and psutil.Process().pid)
    if getattr(sys, 'frozen', False):
        require(Path(ssh.__file__).resolve() == Path(sys._MEIPASS)/'paramiko'/'__init__.py')
    require(native.vault_available() and '--tray' in native._startup_command())
    require(linear_sum_assignment(cdist(array([[2],[1]]),array([[1],[2]])))[1].tolist()==[1,0])
    tk=tkinter.Tk()
    tk.withdraw()
    tk.destroy()
    compile(connection.SOURCE,'worker.py','exec')
    compile(Path(review_zip.__file__).with_suffix('.py').read_bytes(),'verify.py','exec')
    for filename,_ in app.ASSETS.values():
        require((app.ROOT/filename).stat().st_size)
    for route,(_,_,names) in app.BUNDLES.items():
        for name in names:
            require((app.ROOT/(name+Path(route).suffix)).stat().st_size)
    profiles.activate(True)
    panel=app.Dashboard(True)
    try:
        for alias in profiles.HOSTS:
            require(panel.api(dict(op='snapshot',user=alias))['jobs'])
        rows=panel.api(dict(op='cfExample'))
        require(len(rows)==6)
        result=panel.api(dict(op='cfAnalyze',data=json.dumps(dict(items=rows))))
        require(result['record']['simulated'] and not result['issue'])
    finally:
        panel.close()

if __name__=='__main__':
    multiprocessing.freeze_support()
    diagnostic=sys.argv[1:]==['--self-test']
    try:
        import app
        if diagnostic:
            check(app)
        else:
            app.main()
    except Exception as exc:
        if not diagnostic:
            import ctypes
            message='请完整解压后再运行，保留 _internal 文件夹，并检查本机数据目录与浏览器。'
            if isinstance(exc,(ValueError,RuntimeError)):
                message=str(exc)[:240]
            ctypes.windll.user32.MessageBoxW(None, message, 'ChemQueue Open · 启动失败', 16)
        # Exit codes make silent diagnostics useful without disclosing paths.
        tb=exc.__traceback__
        while tb.tb_next and Path(tb.tb_next.tb_frame.f_code.co_filename).name=='launcher.py':
            tb=tb.tb_next
        sys.exit(tb.tb_lineno if diagnostic else 1)
