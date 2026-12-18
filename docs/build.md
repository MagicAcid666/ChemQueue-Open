# 构建与验证 / Build and test

在源码根目录运行命令。建议使用 Python 3.12 的独立虚拟环境。构建输出、虚拟环境和应用数据应彼此分开。以下命令假设虚拟环境已激活。

Run from the repository root in an activated Python 3.12 virtual environment. Keep build output and private data outside the repository. The app and builders read [version.py](../chemqueue/version.py).

## 离线验证 / Offline tests

```sh
python -m pip install -r requirements.txt
python -B -m unittest discover -s tests
python -B chemqueue/app.py --browser --demo
```

Stop the demo with Ctrl+C before moving on. The simulated multi-step test needs Bash (Git Bash on Windows). It skips when Bash is absent. UI tests require Node.js, Playwright and Chromium. Install these separately in your development environment. Set `CQ_TEST_CHANNEL` to `msedge` for Edge and `CQ_TEST_PYTHON` to the Python executable as needed.

```sh
node tests/setup.cjs
node tests/dashboard.cjs
```

`node tests/screenshots.cjs` 会用全新演示数据覆盖两张说明截图。每次重新生成后人工核查内容和元数据。Never use a live cluster or a browser profile containing private data to make public screenshots.

## Windows x64

Use Windows with a clean 64-bit Python installation. The output directory must not exist.

```powershell
python -m pip install PyInstaller==6.22.3 Pillow==13.0.0
python -B windows/build.py ../windows-build
$exe = (Resolve-Path ../windows-build/dist/ChemQueue/ChemQueue.exe).Path
(Start-Process -FilePath $exe -ArgumentList '--self-test' -Wait -PassThru).ExitCode
```

期望退出码为 0。将 `../windows-build/dist/ChemQueue` 整体打包，保留 `_internal`。从解压副本验证空配置、演示和退出。A portable build includes the entire application folder. Never include build caches, developer environments or local app data.

## macOS 14+ Universal

Preparation downloads public runtime archives and wheels, verifies their SHA-256 against [runtime-lock.json](../macos/runtime-lock.json) and builds two launchers with Zig. Use an empty staging directory. A retry can reuse verified inputs.

```sh
python -m pip install Pillow==13.0.0 ziglang==0.14.1
python -B macos/prepare.py ../mac-stage
python -B macos/build.py ../mac-stage ../ChemQueue-Open-macOS-Universal.zip
```

On each Mac architecture, extract the ZIP and run the following from the extraction directory if permitted by OS policy.

```sh
"ChemQueue Open.app/Contents/MacOS/ChemQueue" --self-test
open "ChemQueue Open.app" --args --demo
```

交叉编译及静态检查不能覆盖实机启动、权限弹窗和文件选择器。当前包没有 Developer ID 签名和公证。Do not weaken OS security settings to run an unverified binary.

## 发布前 / Release checks

Run `python -B release_guard.py` in a clean source checkout before making a source archive. Both desktop builders run the same allowlist check. Keep virtual environments and build outputs outside the checkout. Review changes to the file inventory explicitly. Never add external software trees, weights, patches or private data. The guard checks paths, a small set of reviewed digests and common sensitive patterns. With a separate repository and all intended files staged, also run `python -B release_guard.py --index`. Inspect contents and history manually. Never publish the working directory above this project.


Check licenses, source inventory, ignored files and staged history. Compare packaged UI files against source. Review all teaching fixtures, screenshots and manuals. Verify on a fresh extraction with an isolated data parent. Create SHA-256 checksums only after the final packages are complete. Compare each entry with `Get-FileHash -Algorithm SHA256` on Windows or `shasum -a 256` on macOS. See [Security](../SECURITY.md).

### Distribution notices

Retain `RUNTIME_NOTICES.txt`, the root notices and library licenses. On runtime or wheel changes, recheck the upstream licenses, native dependencies, source availability and corresponding full CPython builds before updating the reviewed digests. The Windows build keeps Paramiko in a separate source directory. The Mac builder takes only the two SciPy extensions required by the app and the SciPy license from each pinned wheel. Check dynamic links and run the packaged diagnostics on both architectures.
