# Third-party notices

The root MIT license covers original ChemQueue Open code and documentation. Third-party components retain their own copyright and license terms.

- Lucide icons — see `chemqueue/LICENSE-Lucide.txt`.
- QRCode for JavaScript by Kazuhiko Arase — the embedded module declares MIT. See `chemqueue/LICENSE-QR-MIT.txt`. The accompanying Apache 2.0 text is retained in `chemqueue/LICENSE-QR.txt`.
- Windows bundles keep the UI notices under `_internal` and runtime notices under `_internal/notices`.
- macOS bundles keep UI notices in `ChemQueue Open.app/Contents/Resources/chemqueue`. Each architecture has its own CPython runtime and Python package license files under `lib/python3.12` and `site-packages`. The runtime is from Astral's python-build-standalone.
- External chemistry packages and cluster scheduler tools are supplied separately by their respective users or sites. They are not distributed with this project.

## 独立安装的可选软件 / Optional integrations

ChemQueue Open 是独立项目。以下名称仅用于标明兼容对象。本项目不代表上游项目，也不宣称获得其官方背书。请自行从原项目获取软件并核对所用版本的许可。ChemQueue 的 MIT 授权只覆盖本项目原创部分。

- [TSFlow](https://github.com/wxyhgk/TSFlow) · Copyright (c) 2026 TSFlow contributors · [MIT](https://github.com/wxyhgk/TSFlow/blob/main/LICENSE)。通过本机 API 连接，可只读导入默认任务库和附件。模型有独立使用条件，例如 [UMA 许可](https://huggingface.co/facebook/UMA/blob/main/LICENSE)。发表使用模型的结果前请核对相应的致谢和引用要求。
- [Ester Studio](https://github.com/Ahey1/Ester-Studio) · Zixuan Zhang · [2.1.1 许可协议](https://github.com/Ahey1/Ester-Studio/blob/v2.1.1/LICENSE.txt)。第六条允许独立软件调用。仅通过原版启动器打开程序或文件。若研究使用 ES，发表时请在正文说明用途，按第八条和首次正式投稿时的软件论文发表情况引用相应论文或官方项目页。请以实际安装版本的协议为准。

The adapters target independent upstream installations only. Names identify compatibility, without implying affiliation or endorsement. No TSFlow or Ester Studio distribution, custom build, patch, model weights or local results are included. Their licenses and any model-specific restrictions or publication requirements remain separate from the ChemQueue MIT license.

## 分子显示 / Molecular display

`mol_surface.js` uses approximate display radii in ångströms. For comparison of main-group values see Mantina et al., [Consistent van der Waals Radii for the Whole Main Group](https://doi.org/10.1021/jp8111556), Table 12. Some settings differ, including hydrogen. Unlisted elements use a display fallback of 1.85 Å. These settings are for visualization only. Some numerical values also occur in [3Dmol.js](https://github.com/3dmol/3Dmol.js) ([BSD-3-Clause](https://github.com/3dmol/3Dmol.js/blob/master/LICENSE)). ChemQueue Open does not bundle that library.

## 桌面运行库与源码 / Desktop runtime and source notices

本项目的 MIT 许可不替代第三方条款。转发完整免安装包时，请保留本文件、LICENSE、RUNTIME_NOTICES.txt 和程序目录中的所有许可、版权声明和随附源码。

- **Paramiko 5.1.0** ([project and source](https://github.com/paramiko/paramiko), [source release](https://pypi.org/project/paramiko/5.1.0/#files)) provides SSH under LGPL 2.1. Both packages load unmodified, readable Python modules. On Windows they are in `_internal/paramiko` and the license is in `_internal/notices/paramiko.txt`. On macOS open the app contents and look in `Contents/Resources/<arch>/lib/python3.12/site-packages/paramiko` and the adjacent `paramiko-5.1.0.dist-info/licenses/LICENSE`, for each of `arm64` and `x86_64`. The copyright notices are in the source files.
- You may inspect and modify these library files, and reverse engineer for debugging such modifications. To use a compatible modification, exit the app, make a private test copy and replace the relevant package directory in that copy. Run the launcher's `--self-test` before using it. Keep the library source and LGPL terms with redistributions. System signing policies may require a new build or signature.
- Windows uses the [PyInstaller bootloader exception](https://pyinstaller.org/en/stable/license.html). Runtime notices in `_internal/notices` include CPython, pywin32, NumPy, SciPy, OpenBLAS and the GCC runtime exception, psutil, bcrypt, cryptography, cffi, pycparser, PyNaCl and libsodium, Invoke and build tool licenses. Tcl/Tk terms accompany the runtime.
- The macOS package includes the two unmodified SciPy 1.18.1 extension modules used for Euclidean distances and linear assignment under `site-packages/_cq_scipy`. See `scipy-1.18.1.dist-info/LICENSE.txt`. The source distribution uses the normal SciPy package. See [SciPy](https://github.com/scipy/scipy) and [NumPy](https://github.com/numpy/numpy) for project information.
- See `RUNTIME_NOTICES.txt` for additional Python dependency notices, including OpenSSL, libffi, bzip2, Expat, libedit, XZ, mpdecimal, ncurses, SQLite, Tcl/Tk and zlib. This file uses the license texts identified by both matching [CPython standalone full builds](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215). The selected Mac wheels are recorded with SHA-256 in `macos/runtime-lock.json` in the source release.
- Icon sources include [Lucide](https://github.com/lucide-icons/lucide) (ISC) and Feather-derived icons (MIT). The QR generator is adapted for local browser use. Its embedded copyright and MIT notices are retained. No reliance on external icon or QR services is required.

## Microsoft distributable code in the Windows package

**Windows 包使用与转发条件**　使用或转发前请阅读并同意包内 `_internal/notices/Python.txt` 的 Windows 二进制分发条款。仅对其中的 Microsoft 可再分发代码，须保留权利声明，限在 Microsoft 允许的平台使用，不得暗示 Microsoft 背书或用于恶意、欺骗、违法程序。再分发时须要求下游遵守同等保护条款。不同意请勿使用或转发该 Windows 包。这些条件不改变 ChemQueue 原创源码的 MIT 许可。 See [Microsoft redistribution guidance](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files?view=msvc-170).

**Windows package terms** — Before using or redistributing the Windows package, read and agree to the Windows binary terms in `_internal/notices/Python.txt`. Preserve Microsoft notices, use Microsoft's distributable code only on permitted Microsoft platforms, avoid implying endorsement or using it in malicious, deceptive or unlawful software, and require equivalent protection downstream. If you do not agree, do not use or redistribute the Windows package. These terms apply to Microsoft distributable code only and do not change the MIT license of ChemQueue's own source.
