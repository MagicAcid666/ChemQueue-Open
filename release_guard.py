"""Check the reviewed source inventory before building either distribution."""
from pathlib import Path
import os
import stat
import hashlib
import re
import subprocess

# Restrict public screenshots to the reviewed, metadata-free demo renders.
REVIEWED = {
    'docs/screenshots/dashboard.png':'2a80cd5b6a8c21f99f07af4836896e207d35726749b3948e71b978ae13f5421a',
    'docs/screenshots/projects.png':'d71d9d2bb1e41840a718cbd3a0cebb70fc3b1adb396228369917d1417bafde86',
    'RUNTIME_NOTICES.txt':'d4b27b04b79a8ad65914f2430245d7dfe35c0af6716d082891f981ace77e6197',
}
SENSITIVE = re.compile(
    r'-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----'
    r'|(?:gh[pousr]_|github_pat_)[a-z0-9_]{20,}|AKIA[A-Z0-9]{16}'
    r'|(?:ssh|https?)://[^\s/@]+:[^\s/@]+@'
    r'|(?:[a-z]:[\\/]+users[\\/]+|/(?:Users|home)/)(?!demo[/\\])[^\s/\\]+'
    r'|https?://[\w.:-]+/(?:#|_labqueue/)[\w-]{20,}'
    r"""|\b(?:password|passwd|passphrase|api[_-]?key|access[_-]?token|secret)["']?\s*[:=]\s*["'][^"'\r\n]{4,}["']""",
    re.I,
)


def check_content(name, raw):
    if name in REVIEWED:
        if hashlib.sha256(raw).hexdigest()!=REVIEWED[name]:
            raise ValueError('Review changed image or notice before release: '+name)
        return
    if b'\0' in raw or SENSITIVE.search(raw.decode('utf-8-sig')):
        raise ValueError('Possible private data in '+name)


def check_index(root, files):
    """Check exactly what a first commit would contain, without writing to Git."""
    def git(*args):
        return subprocess.check_output(['git','-C',str(root),*args])
    if Path(os.fsdecode(git('rev-parse','--show-toplevel').strip())).resolve()!=root:
        raise ValueError('Use a separate repository rooted at the Open source directory')
    indexed=set()
    for record in git('ls-files','--stage','-z').split(b'\0'):
        if not record:
            continue
        fields,path=record.split(b'\t',1)
        mode,oid,stage=fields.split()
        name=path.decode('utf8')
        if mode not in (b'100644',b'100755') or stage!=b'0' or name not in files:
            raise ValueError('Unexpected staged entry')
        raw=(root/name).read_bytes()
        calculated=hashlib.new('sha1' if len(oid)==40 else 'sha256',
                               b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()
        if calculated!=oid.decode():
            raise ValueError('Staged version differs from reviewed file: '+name)
        indexed.add(name)
    if indexed!=files:
        raise ValueError('Missing files in index')


def check_tree(root):
    root = Path(root).resolve()
    found = set()
    for directory, dirs, files in os.walk(root, onerror=_fail):
        here = Path(directory)
        if here == root and '.git' in dirs:
            dirs.remove('.git')
        for item in dirs + files:
            path = here / item
            info = path.lstat()
            if (path.is_symlink() or getattr(info, 'st_file_attributes', 0) & 1024
                    or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))):
                raise ValueError('Unreviewed link or special file in source tree')
        found.update((here / item).relative_to(root).as_posix() for item in files)
    if found != APPROVED:
        raise ValueError(f'Check release inventory. Extra files {len(found - APPROVED)}, missing files {len(APPROVED - found)}')
    for name in sorted(found):
        check_content(name, (root/name).read_bytes())
    for name in ('README.md', 'README.en.md', 'THIRD_PARTY_NOTICES.md',
                 'windows/使用说明.txt', 'docs/guide.html'):
        text = (root / name).read_text('utf8')
        for repo in ('wxyhgk/TSFlow', 'Ahey1/Ester-Studio'):
            if 'https://github.com/' + repo not in text:
                raise ValueError(f'Missing upstream attribution in {name}')
    return found


def _fail(error):
    raise error


APPROVED = frozenset('''
.gitattributes
.github/ISSUE_TEMPLATE/bug_report.md
.github/ISSUE_TEMPLATE/feature_request.md
.github/pull_request_template.md
.gitignore
CHANGELOG.md
CONTRIBUTING.md
LICENSE
README.en.md
README.md
RUNTIME_NOTICES.txt
SECURITY.md
THIRD_PARTY_NOTICES.md
chemqueue/LICENSE-Lucide.txt
chemqueue/LICENSE-QR-MIT.txt
chemqueue/LICENSE-QR.txt
chemqueue/app.js
chemqueue/app.py
chemqueue/archive_search.css
chemqueue/archive_search.js
chemqueue/backup.css
chemqueue/backup.js
chemqueue/backup.py
chemqueue/backup_records.py
chemqueue/backup_store.py
chemqueue/batch.css
chemqueue/batch.js
chemqueue/batch.py
chemqueue/batch_remote.py
chemqueue/batches.css
chemqueue/batches.js
chemqueue/batches.py
chemqueue/checkpoint.py
chemqueue/chem.css
chemqueue/chem.js
chemqueue/chem.py
chemqueue/cluster.py
chemqueue/compare.css
chemqueue/compare.js
chemqueue/competition.py
chemqueue/conform.css
chemqueue/conform.js
chemqueue/conform.py
chemqueue/conform_fit.py
chemqueue/conform_input.py
chemqueue/conform_view.css
chemqueue/conform_view.js
chemqueue/connection.py
chemqueue/continuation.js
chemqueue/continuation.py
chemqueue/demo.py
chemqueue/desk.css
chemqueue/desk.js
chemqueue/dispatch.css
chemqueue/dispatch.js
chemqueue/dispatch.py
chemqueue/dispatch_remote.py
chemqueue/energy.css
chemqueue/energy.js
chemqueue/energy.py
chemqueue/energy_export.js
chemqueue/energy_graph.js
chemqueue/energy_math.py
chemqueue/energy_pair.py
chemqueue/energy_pairs.js
chemqueue/energy_sources.py
chemqueue/engine.py
chemqueue/ester_local.py
chemqueue/files_remote.py
chemqueue/flow_form.css
chemqueue/flow_form.js
chemqueue/folder_scope.py
chemqueue/folders.css
chemqueue/folders.js
chemqueue/formchk_remote.py
chemqueue/icons.js
chemqueue/index.html
chemqueue/irc_reader.py
chemqueue/layout.css
chemqueue/lineage.css
chemqueue/lineage.js
chemqueue/lineage.py
chemqueue/lineage_model.py
chemqueue/localtools.css
chemqueue/localtools.js
chemqueue/logmatch.py
chemqueue/low_freq.js
chemqueue/low_freq.py
chemqueue/mac_dialogs.py
chemqueue/matrix.css
chemqueue/matrix.js
chemqueue/matrix.py
chemqueue/matrix_evidence.py
chemqueue/matrix_jobs.py
chemqueue/mobile.py
chemqueue/mol_surface.js
chemqueue/native.py
chemqueue/packjobs.css
chemqueue/packjobs.js
chemqueue/packjobs.py
chemqueue/pair_import.py
chemqueue/pair_remote.py
chemqueue/pathcalc.py
chemqueue/pathmap.py
chemqueue/pathview.py
chemqueue/pbs.py
chemqueue/phone.html
chemqueue/pipeline.py
chemqueue/pipeline_remote.py
chemqueue/policy_remote.py
chemqueue/presets.css
chemqueue/presets.js
chemqueue/presets.py
chemqueue/presets_space.py
chemqueue/profiles.py
chemqueue/qr.js
chemqueue/quality.css
chemqueue/quality.js
chemqueue/quality.py
chemqueue/queueview.css
chemqueue/queueview.js
chemqueue/range_store.py
chemqueue/range_ui.js
chemqueue/ranged.py
chemqueue/report_remote.py
chemqueue/rescue.css
chemqueue/rescue.js
chemqueue/rescue.py
chemqueue/resume_remote.py
chemqueue/retry.py
chemqueue/review.css
chemqueue/review.js
chemqueue/review.py
chemqueue/review_energy.py
chemqueue/review_reader.py
chemqueue/review_wave.py
chemqueue/review_zip.py
chemqueue/sample_data.py
chemqueue/scan.css
chemqueue/scan.js
chemqueue/scan.py
chemqueue/sensitivity.css
chemqueue/sensitivity.js
chemqueue/sensitivity.py
chemqueue/setup.css
chemqueue/setup.html
chemqueue/setup.js
chemqueue/slurm_remote.py
chemqueue/starlogs.py
chemqueue/state.py
chemqueue/style.css
chemqueue/tidy.css
chemqueue/tidy.js
chemqueue/tidy.py
chemqueue/timing.css
chemqueue/timing.js
chemqueue/timing.py
chemqueue/trajectory.css
chemqueue/trajectory.js
chemqueue/trajectory.py
chemqueue/transfer.css
chemqueue/transfer.js
chemqueue/transfer.py
chemqueue/transfer_remote.py
chemqueue/transition.css
chemqueue/transition.js
chemqueue/transition.py
chemqueue/ts_bridge.py
chemqueue/ts_eval.py
chemqueue/tsflow_local.py
chemqueue/usage.css
chemqueue/usage.js
chemqueue/usage.py
chemqueue/usage_batch.py
chemqueue/version.py
chemqueue/vibration.py
chemqueue/wavecalc.py
chemqueue/wavepath.css
chemqueue/wavepath.js
chemqueue/wavepath.py
chemqueue/waves.css
chemqueue/waves.js
chemqueue/waves.py
chemqueue/waveview.py
chemqueue/win_notice.py
chemqueue/worker.py
docs/build.md
docs/guide.html
docs/screenshots/dashboard.png
docs/screenshots/projects.png
docs/slurm.md
macos/boot.py
macos/build.py
macos/launch.c
macos/prepare.py
macos/runtime-lock.json
release_guard.py
requirements.txt
tests/dashboard.cjs
tests/screenshots.cjs
tests/setup.cjs
tests/test_connection.py
tests/test_distribution.py
tests/test_macos.py
tests/test_profiles.py
tests/test_sample_data.py
tests/test_slurm.py
tests/test_slurm_actions.py
windows/build.py
windows/launcher.py
windows/使用说明.txt
'''.strip().splitlines())


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--index',action='store_true',help='also verify all staged Git blobs')
    args=parser.parse_args()
    root=Path(__file__).resolve().parent
    files=check_tree(root)
    if args.index:
        check_index(root,files)
    print('Checked', len(files), 'source files', 'and index' if args.index else '')
