"""Fetch and verify the exact runtime inputs, then compile both launchers."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import json
import os
import time
from urllib.error import URLError
import subprocess
import sys
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent

def fetch(stage, item):
    for attempt in range(3):
        try:
            return fetch_once(stage, item)
        except (URLError, TimeoutError, ConnectionError):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)

def fetch_once(stage, item):
    rel, digest = item
    target = (stage / rel).resolve()
    if stage not in target.parents:
        raise ValueError(rel)
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
        return
    if rel in ('aarch64.tgz', 'x86_64.tgz'):
        url = ('https://github.com/astral-sh/python-build-standalone/releases/download/'
               f'20261215/cpython-3.12.16%2B20261215-{target.stem}-apple-darwin-install_only_stripped.tar.gz')
    else:
        name, version = target.name.split('-')[:2]
        with urlopen(f'https://pypi.org/pypi/{name}/{version}/json', timeout=90) as response:
            url = next(x['url'] for x in json.load(response)['urls']
                       if x['filename'] == target.name and x['digests']['sha256'] == digest)
        if not url.startswith('https://files.pythonhosted.org/'):
            raise ValueError(rel)
    with urlopen(url, timeout=180) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('Checksum mismatch for ' + rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    print('Verified', rel, flush=True)

if __name__ == '__main__':
    stage = Path(sys.argv[1]).resolve()
    stage.mkdir(exist_ok=True, parents=True)
    inputs = json.loads((HERE / 'runtime-lock.json').read_text('utf8'))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda item: fetch(stage, item), inputs.items()))
    env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=str(stage / 'zigcache'),
               ZIG_LOCAL_CACHE_DIR=str(stage / 'ziglocal'))
    for cpu in ('aarch64', 'x86_64'):
        subprocess.run([sys.executable, '-m', 'ziglang', 'cc', '-target', cpu+'-macos.14.0',
                        '-Os', '-s', str(HERE / 'launch.c'), '-o', str(stage / (cpu+'.bin'))],
                       env=env, check=True)
