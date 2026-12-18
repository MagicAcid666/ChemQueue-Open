"""Assemble a dual-architecture macOS application from verified local inputs."""
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import plistlib
import runpy
import struct
import sys
import tarfile
import zipfile

here=Path(__file__).resolve().parent
source=here.parent/'chemqueue'
cpus={'x86_64':(0x1000007,3,'x86_64'),'arm64':(0x100000c,0,'aarch64')}

def launcher(stage):
    blobs=[]
    cursor=16384
    table=struct.pack('>II',0xcafebabe,len(cpus))
    for cpu,sub,stem in cpus.values():
        data=(stage/(stem+'.bin')).read_bytes()
        if struct.unpack_from('<IIII',data)!=(0xfeedfacf,cpu,sub,2):
            raise ValueError('Incorrect executable architecture')
        table+=struct.pack('>IIIII',cpu,sub,cursor,len(data),14)
        blobs.append((cursor,data))
        cursor=(cursor+len(data)+16383)//16384*16384
    for start,blob in blobs:
        table=table.ljust(start,b'\0')+blob
    return table

def icon():
    from PIL import Image,ImageDraw
    out=io.BytesIO()
    im=Image.new('RGBA',(1024,1024))
    draw=ImageDraw.Draw(im)
    draw.rounded_rectangle((78,78,946,946),radius=207,fill='#087B74')
    for y in (505,650):
        draw.line([(232,y),(512,y+145),(792,y)],fill='white',width=55,joint='curve')
    draw.line([(232,370),(512,225),(792,370),(512,515),(232,370)],fill='white',width=56,joint='curve')
    im.save(out,format='ICNS')
    return out.getvalue()

def make(stage,dest):
    runpy.run_path(str(here.parent/'release_guard.py'))['check_tree'](here.parent)
    version=runpy.run_path(str(source/'version.py'))['VERSION']
    deps=json.loads((here/'runtime-lock.json').read_text('utf8'))
    for rel,sha in deps.items():
        if hashlib.sha256((stage/rel).read_bytes()).hexdigest()!=sha:
            raise ValueError('Dependency checksum mismatch: '+rel)
    root='ChemQueue Open.app/Contents/'
    res=root+'Resources/'
    names=set()
    with zipfile.ZipFile(dest,'x',compression=zipfile.ZIP_DEFLATED) as out:
        def put(name,raw,executable=False):
            if '\\' in name or PurePosixPath(name).is_absolute() or '..' in name.split('/') or name.casefold() in names:
                raise ValueError(name)
            names.add(name.casefold())
            info=zipfile.ZipInfo(name)
            info.create_system=3
            info.external_attr=(0o100755 if executable else 0o100644)<<16
            out.writestr(info,raw,zipfile.ZIP_DEFLATED)
        put(root+'MacOS/ChemQueue',launcher(stage),True)
        put(root+'Info.plist',plistlib.dumps(dict(CFBundleExecutable='ChemQueue',CFBundleIconFile='ChemQueue.icns',
            CFBundleIdentifier='org.chemqueue.open',CFBundleName='ChemQueue Open',CFBundlePackageType='APPL',
            CFBundleInfoDictionaryVersion='6.0',CFBundleShortVersionString=version.split('-')[0],CFBundleVersion=version.split('.')[-1],ChemQueueVersion=version,
            LSMinimumSystemVersion='14.0',LSUIElement=True,LSArchitecturePriority=['arm64','x86_64'])))
        put(res+'ChemQueue.icns',icon())
        put(res+'boot.py',(here/'boot.py').read_bytes())
        for p in sorted(source.iterdir()):
            if p.is_file() and not p.is_symlink() and (p.suffix in ('.js','.py','.css','.html') or p.name in ('LICENSE-QR.txt','LICENSE-QR-MIT.txt','LICENSE-Lucide.txt')):
                put(res+'chemqueue/'+p.name,p.read_bytes())
        for name in ('LICENSE','THIRD_PARTY_NOTICES.md','RUNTIME_NOTICES.txt'):
            put(name,(here.parent/name).read_bytes())
        put('VERSION.txt',(version+'\n').encode())
        put('ChemQueue-Open-Manual.html',(here.parent/'docs/guide.html').read_bytes())
        for arch,(_,_,stem) in cpus.items():
            prefix=res+arch+'/'
            with tarfile.open(stage/(stem+'.tgz'),'r:gz') as runtime:
                for member in runtime:
                    if not member.isfile() or not member.name.startswith('python/'):continue
                    rel=member.name[7:]
                    if not (rel.startswith('lib/python3.12/') or rel in ('bin/python3.12','lib/libpython3.12.dylib')):continue
                    if set(rel.split('/')) & {'site-packages','__pycache__','test','idlelib','ensurepip','tkinter','turtledemo'}:continue
                    if '/_tkinter.' in rel or rel.endswith(('.pyc','.a')):continue
                    put(prefix+rel,runtime.extractfile(member).read(),rel.endswith(('.so','.dylib','bin/python3.12')))
            for path in sorted(deps):
                if not path.startswith('wheels_'+arch+'/'):continue
                with zipfile.ZipFile(stage/path) as wheel:
                    subset = Path(path).name.startswith('scipy-')
                    copied = set()
                    for f in wheel.infolist():
                        rel=f.filename
                        if f.is_dir() or set(rel.split('/')) & {'tests','__pycache__'}:continue
                        if '.data/' in rel or rel.endswith(('.pth','.pyc')):raise ValueError(rel)
                        target=rel
                        if subset:
                            if rel in ('scipy/optimize/_lsap.cpython-312-darwin.so',
                                       'scipy/spatial/_distance_pybind.cpython-312-darwin.so'):
                                target='_cq_scipy/'+Path(rel).name
                                copied.add(Path(rel).name.split('.')[0])
                            elif '.dist-info/LICENSE' not in rel:
                                continue
                            else:
                                copied.add('license')
                        put(prefix+'lib/python3.12/site-packages/'+target,wheel.read(f),rel.endswith(('.so','.dylib')))
                    if subset and copied!={'_lsap','_distance_pybind','license'}:
                        raise ValueError('Review SciPy extension inventory and license')
    print(len(names),'files',dest.stat().st_size,'bytes')

if __name__=='__main__':
    make(Path(sys.argv[1]),Path(sys.argv[2]))
