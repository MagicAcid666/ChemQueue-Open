"""Explicit, same-directory conversion. Neither the executable nor the folder is configurable."""
import math
import posixpath
from connection import RemoteError,AccessError,Unreachable
from formchk_remote import _chk_names

_MESSAGES = {
    'Invalid checkpoint name':'请选择 .chk 文件，输出文件名仅可包含同目录的 .fchk 文件名。',
    'Invalid checkpoint file':'请选择本账号已有的普通、非空 .chk 文件。',
    'Checkpoint destination exists':'同名文件已存在。请另取文件名，原文件未被覆盖。',
    'Checkpoint changed':'检查点文件已变化，请等作业停止写入后刷新目录。',
    'Missing formchk':'此账号的 PATH 中没有可用的 formchk，请检查安装或权限。',
    'Checkpoint conversion failed':'转换失败或输出不完整。请检查 .chk 的版本、完整性和可用磁盘空间。',
    'Cannot access checkpoint or destination':'请检查检查点文件、目录写入权限和可用空间，再刷新目录核对输出。',
    'Checkpoint timeout':'转换超过 150 秒，已停止。请检查文件大小和服务器负载。',
}


def convert(services,b):
    from engine import validate_result_name
    app=services.app
    user=b['user']
    fields={k:b.get(k,'') for k in ('path','name','size','mtime')}
    target=posixpath.join(posixpath.dirname(fields['path']),fields['name'])
    try:
        _chk_names(fields)
        if validate_result_name(fields['name'])!=fields['name']:
            raise ValueError('Invalid checkpoint name')
        if (b.get('confirm')!=target or not fields['size'].isdecimal() or int(fields['size'])<1
                or not math.isfinite(float(fields['mtime']))):
            raise ValueError('请重新选择文件并确认目标路径。')
        if app.demo:
            demo=app.demo
            with demo._lock:
                src=demo._path(user,fields['path'])
                if src not in demo._files or src!=fields['path']:
                    raise ValueError('Invalid checkpoint file')
                if target in demo._dirs or target in demo._files:
                    raise ValueError('Checkpoint destination exists')
                demo._files[target]=('file','','')
                result=dict(path=target,size=1780,demo=True)
        else:
            result=app.accounts[user].call('formchk',fields)
        if result.get('path')!=target or not result.get('size'):
            raise ValueError('无法确认转换结果，请刷新目录核对。')
    except Unreachable as exc:
        message='连接中断，转换结果待核实。请重连后刷新原目录，避免重复转换。'
        app.entry(user,'formchk',fields['path'],message,False)
        raise Unreachable(message) from exc
    except AccessError as exc:
        app.entry(user,'formchk',fields['path'],str(exc),False)
        raise
    except (ValueError,RemoteError) as exc:
        message=_MESSAGES.get(str(exc),str(exc))
        app.entry(user,'formchk',fields['path'],message,False)
        raise ValueError(message) from exc
    app.entry(user,'formchk',fields['path'],target,True)
    return result

