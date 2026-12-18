"""Show system pickers in a separate macOS process, never in an HTTP thread."""
import json
from pathlib import Path
import subprocess
import threading

_lock=threading.Lock()
# All input, including filenames, is passed as one JSON argument.
_SCRIPT=r"""
function run(argv) {
  const p=JSON.parse(argv[0]), app=Application.currentApplication();
  app.includeStandardAdditions=true;
  const opts={withPrompt:p.title};
  if(p.initial) opts.defaultLocation=Path(p.initial);
  try {
    if(p.kind==="folder") return JSON.stringify([String(app.chooseFolder(opts))]);
    if(p.kind==="save"){
      opts.defaultName=p.name;
      return JSON.stringify([String(app.chooseFileName(opts))]);
    }
    if(p.kind==="files")opts.multipleSelectionsAllowed=true;
    const x=app.chooseFile(opts);
    return JSON.stringify((Array.isArray(x)?x:[x]).map(p=>String(p)));
  } catch(err) {
    if(err.errorNumber===-128) return "[]";
    throw err;
  }
}
"""

def choose(kind, *, title='ChemQueue Open', initial='', name=''):
    if kind not in ('folder','file','files','save'):
        raise ValueError('未知选择方式。')
    options=dict(kind=kind,title=title,initial=str(initial or ''),name=name)
    with _lock:
        try:
            run=subprocess.run(['/usr/bin/osascript','-l','JavaScript','-e',_SCRIPT,json.dumps(options)],
                               capture_output=True,check=True,encoding='utf-8')
            items=json.loads(run.stdout)
            if not isinstance(items,list) or not all(type(x) is str and Path(x).is_absolute() for x in items):
                raise ValueError
            if kind=='files':
                return tuple(items)
            if len(items)>1:
                raise ValueError
            return items[0] if items else ''
        except (OSError,subprocess.SubprocessError,ValueError):
            raise ValueError('无法完成 macOS 文件选择，请检查文件访问权限。') from None
