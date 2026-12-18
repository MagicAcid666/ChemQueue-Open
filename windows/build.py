"""Build a Windows folder distribution in a new, empty directory."""
import ast
import runpy
from importlib import metadata
from pathlib import Path
import os
import subprocess
import sys
from PIL import Image, ImageDraw

base=Path(__file__).resolve().parent
src=base.parent/'chemqueue'
runpy.run_path(str(base.parent/'release_guard.py'))['check_tree'](base.parent)
version=runpy.run_path(str(src/'version.py'))['VERSION']
target=Path(sys.argv[1]).resolve()
target.mkdir(exist_ok=False)
os.environ['PYINSTALLER_CONFIG_DIR']=str(target/'cache')
os.environ['PYTHONNOUSERSITE']='1'
icon=target/'LabQueue.ico'
canvas=Image.new('RGBA',(512,512))
d=ImageDraw.Draw(canvas)
d.rounded_rectangle((4,4,508,508),radius=126,fill='#087B74')
for y in (250,336):
    d.line([(100,y),(256,y+80),(412,y)],fill='white',width=31,joint='curve')
d.line([(100,182),(256,102),(412,182),(256,262),(100,182)],fill='white',width=32,joint='curve')
canvas.save(icon, sizes=[(s,s) for s in (16,24,32,48,64,128,256)])
# Include exactly the scripts sent over SSH, plus the human-readable verifier.
tree=ast.parse((src/'connection.py').read_text('utf-8'))
worker=next(n for n in tree.body if isinstance(n,ast.Assign) and getattr(n.targets[0],'id','')=='SOURCE')
files=[src/n.value for n in ast.walk(worker) if isinstance(n,ast.Constant)
       and isinstance(n.value,str) and n.value.endswith('.py')]
assert len(files)>=12 and all(p.parent==src and p.is_file() for p in files)
files.extend([src/'review_zip.py',icon])
for ext in ('*.css','*.html','*.js','LICENSE-*.txt'):
    files.extend(sorted(src.glob(ext)))
numbers=tuple(map(int,version.split('-')[0].split('.')))+(int(version.split('.')[-1]),)
meta=target/'version.txt'
meta.write_text(f'''VSVersionInfo(ffi=FixedFileInfo(filevers={numbers},prodvers={numbers},mask=63,flags=2,OS=262148,fileType=1,subtype=0,date=(0,0)),kids=[
 StringFileInfo([StringTable('040904B0',[StringStruct('ProductName','ChemQueue Open'),
 StringStruct('FileDescription','ChemQueue Open'),StringStruct('FileVersion','{version}'),
 StringStruct('ProductVersion','{version}')])]), VarFileInfo([VarStruct('Translation',[1033,1200])])])''','utf8')
# Keep Paramiko replaceable as ordinary Python source (LGPL 2.1).
hooks=target/'hooks'
hooks.mkdir()
(hooks/'hook-paramiko.py').write_text("module_collection_mode = 'py'\n",'utf8')
cmd=[sys.executable,'-B','-m','PyInstaller','--onedir','--windowed','--noupx',
     '--additional-hooks-dir',str(hooks),'--version-file',str(meta),'--name','ChemQueue','--icon',str(icon),'--paths',str(src),
     '--workpath',str(target/'obj'),'--specpath',str(target),
     '--distpath',str(target/'dist'),'--log-level','WARN',
     '--exclude-module','PIL','--exclude-module','pytest','--exclude-module','IPython',
     '--exclude-module','matplotlib','--exclude-module','pandas','--exclude-module','notebook']
for path in files:
    cmd.extend(['--add-data',str(path)+os.pathsep+'.'])
subprocess.run(cmd+[str(base/'launcher.py')],cwd=target,check=True)
dist=target/'dist'/'ChemQueue'
notes=dist/'_internal'/'notices'
notes.mkdir()
from PyInstaller.archive.readers import CArchiveReader
archive=CArchiveReader(str(dist/'ChemQueue.exe'))
pyz=next(archive.open_embedded_archive(k) for k,v in archive.toc.items() if v[-1]=='z')
if any(m=='paramiko' or m.startswith('paramiko.') for m in pyz.toc):
    raise ValueError('Paramiko must be loaded from external sources')
pkg=metadata.distribution('paramiko')
for item in pkg.files:
    if item.parts[0]=='paramiko' and item.suffix=='.py':
        original=pkg.locate_file(item)
        external=dist/'_internal'/item
        if not external.exists():
            external.parent.mkdir(parents=True,exist_ok=True)
            external.write_bytes(original.read_bytes())
        if external.read_bytes()!=original.read_bytes():
            raise ValueError('Mismatched Paramiko source')

(notes/'Python.txt').write_bytes((Path(sys.base_prefix)/'LICENSE.txt').read_bytes())
for n in ('paramiko','psutil','pywin32','numpy','scipy','bcrypt','PyNaCl','cryptography',
          'pycparser','invoke','cffi','packaging','pyinstaller','setuptools'):
    pkg=metadata.distribution(n)
    parts=[f'{n} {pkg.version}\n']
    for f in pkg.files:
        if '.dist-info/' in str(f) and any(s in str(f).lower() for s in ('license','copying','notice')):
            parts.append(str(f)+'\n'+pkg.locate_file(f).read_text('utf-8',errors='replace'))
    if len(parts)>1:
        (notes/(n+'.txt')).write_text('\n\n'.join(parts),'utf-8')
for p in (base.parent/'SECURITY.md',base.parent/'docs'/'slurm.md'):
    (notes/p.name).write_bytes(p.read_bytes())
(dist/'使用说明.txt').write_text((base/'使用说明.txt').read_text('utf-8'),'utf-8-sig')
for name in ('LICENSE','THIRD_PARTY_NOTICES.md','RUNTIME_NOTICES.txt'):
    (dist/name).write_bytes((base.parent/name).read_bytes())
(dist/'VERSION.txt').write_bytes((version+'\n').encode())
(dist/'ChemQueue-Open-Manual.html').write_bytes((base.parent/'docs/guide.html').read_bytes())
print('Build complete',sum(p.is_file() for p in dist.rglob('*')))
