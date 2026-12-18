# ChemQueue Open

[中文](README.md) · [Windows R1](https://github.com/MagicAcid666/ChemQueue-Open/releases/tag/v0.1.0-beta.5-r1) · [Original release and macOS](https://github.com/MagicAcid666/ChemQueue-Open/releases/tag/v0.1.0-beta.5) · [Changelog](CHANGELOG.md) · [MIT](LICENSE) · [Privacy and security](SECURITY.md)

Manage computational chemistry jobs from your desktop. Check available nodes across clusters, submit and track jobs, transfer files, and group Gaussian logs into projects to compare energies and plot reaction profiles.

Choose **PBS / Torque**, **Slurm** or **file-only** mode. The interface and manual are in Chinese. The offline demo works without a cluster account.

## Download and launch

| Application | Requirements | After extracting the entire ZIP |
| --- | --- | --- |
| [Windows x64 R1 · ZIP](https://github.com/MagicAcid666/ChemQueue-Open/releases/download/v0.1.0-beta.5-r1/ChemQueue-Open-Windows-x64-r1.zip) | Windows 10 / 11, Edge recommended | Keep the `_internal` folder and double-click `ChemQueue.exe` |
| [macOS Universal · ZIP](https://github.com/MagicAcid666/ChemQueue-Open/releases/download/v0.1.0-beta.5/ChemQueue-Open-macOS-Universal.zip) | macOS 14+, Apple silicon or Intel | Double-click `ChemQueue Open.app` |

**Windows R1** keeps connection edits and server selections intact when saving the other pane. Save each pane separately. Finish pending transfers and local batches, quit the old app and extract R1 into a new folder. The app still shows `v0.1.0-beta.5`. Check the `-r1.zip` filename and checksum. The macOS build is unchanged.

Both packages include Python and the Chinese manual. **Code → Download ZIP** provides source code. Install [Ester Studio and TSFlow](#optional-upstream-applications) separately if needed.

**Beta limitations** — The Windows package is unsigned. Review the terms below before use. Both Mac architectures passed static checks only. The app has yet to be tested on a Mac and has no Developer ID signature or notarization. If blocked, keep OS protections enabled and verify the source.

<details>
<summary>Verify the SHA-256 checksum</summary>

Choose the matching checksum file for [Windows R1](https://github.com/MagicAcid666/ChemQueue-Open/releases/download/v0.1.0-beta.5-r1/SHA256SUMS.txt) or [macOS](https://github.com/MagicAcid666/ChemQueue-Open/releases/download/v0.1.0-beta.5/SHA256SUMS.txt). Run the command for your platform in the download folder and compare the full hash with the entry for your ZIP, ignoring letter case. If they differ, do not run the app.

Windows PowerShell

```powershell
Get-FileHash .\ChemQueue-Open-Windows-x64-r1.zip -Algorithm SHA256
```

macOS Terminal

```sh
shasum -a 256 ChemQueue-Open-macOS-Universal.zip
```

</details>

**Windows package terms** — Before using or redistributing the Windows package, read and agree to the Windows binary terms in `_internal/notices/Python.txt`. Preserve Microsoft notices, use Microsoft's distributable code only on permitted Microsoft platforms, avoid implying endorsement or using it in malicious, deceptive or unlawful software, and require equivalent protection downstream. If you do not agree, do not use or redistribute the Windows package. These terms apply to Microsoft distributable code only and do not change the MIT license of ChemQueue's own source.

## Try it offline

Open PowerShell or Terminal in the extracted app folder and run the corresponding command. Double-clicking starts normal mode.

- Windows — `.\ChemQueue.exe --demo`
- macOS — `open "ChemQueue Open.app" --args --demo`

1. Find **Alpha** and **Beta** on the dashboard. Star `Water_opt`, select **星标** (Starred) and open **分析** (Analysis) to inspect the energy and convergence curves.
2. Under **项目与结果** (Projects), open **示例反应路径** (Sample reaction path) and select **完成矩阵** (Completion matrix). **The matrix starts empty.** Choose **教学示例** (Tutorial) for an 11-step example. Look for the missing reverse IRC step for TS.
3. To build rows from project jobs, choose **退出示例** (Exit tutorial) and **从作业建行** (Build rows from jobs). Check the grouping and skipped jobs, then select **保存新行** (Save new rows). This does not submit jobs.
4. Close the matrix and select **反应路径与能垒 → 教学示例** for two competing pathways. To quit, use the power button and **退出程序**. Closing the window on Windows may leave the app running in the tray.

![Synthetic queues and node availability](docs/screenshots/dashboard.png)

[Download the updated Chinese manual (PDF)](https://github.com/MagicAcid666/ChemQueue-Open/releases/download/v0.1.0-beta.5-r1/ChemQueue-Open-Manual-zh-CN-r1.pdf), open `ChemQueue-Open-Manual.html` in the extracted folder, or select **Download raw file** on the [manual page](docs/guide.html) and open the saved file locally.

[Connect a cluster](#connect-a-cluster) · [SSH troubleshooting](#ssh-troubleshooting) · [Run from source](#run-from-source) · [Report a problem](#support)

## Work through a project

In **项目与结果** (Projects), select related calculations and choose **归入项目** to assign them a name. Open that project and select **完成矩阵** to identify missing steps. Compare results, plot reaction barriers and inspect transition states. Alpha, Beta and all teaching results are synthetic. Verify scientific conclusions against the original calculations.

![Project progress, analysis tools and results table](docs/screenshots/projects.png)

## Connect a cluster

1. Confirm SSH, remote Python availability and the host fingerprint with your administrator. Save the verified host key in `known_hosts` for the correct port. Choose **本机 SSH 密钥** to use system OpenSSH or **内置 SSH 密钥** to use the bundled SSH client. Neither reads SSH config aliases or jump hosts.
2. Launch without `--demo`. In **服务器设置**, add an alias, host, port, username, scheduler and authentication method. Configure resources, queue or partition and executable paths per server. Start the alias with an English letter and use up to 24 letters, digits, underscores or hyphens. Choose **保存连接** (Save connection) before changing the selection. New entries are enabled by default. **应用选择** (Apply selection) stays disabled until you change which of the 1–32 servers are enabled. Open the dashboard and click **连接服务器** (Connect). Restart after editing an active list. Use a new alias for a different target.
3. Passwords are entered at login. Auto-connect is opt-in. Windows can store passwords in Credential Manager. Limit monitoring to your own folders on shared accounts. Check command detection and resource units before submitting an authorized small test.
4. PBS/Torque and [Slurm](docs/slurm.md) support queue and node monitoring, job control, throttled batches and multi-step calculations. Slurm was tested with simulations. Site policies and output formats vary. Use file-only mode for transfers without a supported scheduler.

Settings, history and downloads are stored in `%LOCALAPPDATA%\ChemQueueOpen` on Windows or `~/Library/Application Support/ChemQueueOpen` on macOS by default. On Mac, the app uses the default browser, in-panel notifications and session-only passwords. Set `CHEMQUEUE_OPEN_DATA_PARENT` to an absolute parent directory outside the source tree to isolate an installation. Never share this folder, dashboard links, QR codes or raw logs. External chemistry tools and licenses are supplied by users.

## SSH troubleshooting

### The terminal connects but the dashboard times out

Select **内置 SSH 密钥** in the connection dialog to try the built-in SSH client. It reuses a verified connection across polls. Save the choice in server settings and restart to make it the default. Leave the path blank for the agent and default keys, or select one local private key explicitly. Use the actual hostname, port and login name. Neither client imports SSH aliases, jumps or proxy configuration. Verify host fingerprints independently. Never upload private keys or raw terminal output. If authentication succeeded, check non-interactive Bash and Python startup, scheduler response and filesystem availability.

### Host signature negotiation

The legacy RSA host signature option is off by default. Use it for a single host only if its administrator confirms an ssh-rsa-only endpoint. Verify the RSA host fingerprint independently and save the matching host and port in known_hosts before enabling the option. Save and restart. Modern algorithms retain priority. Request a server upgrade and disable the option afterwards. An RSA user key by itself does not require this setting.

## Optional upstream applications

ChemQueue Open is independent and has no affiliation with or endorsement from either project. Install upstream releases separately. We ship neither application, modified builds nor model weights.

- [TSFlow](https://github.com/wxyhgk/TSFlow) — Set `CHEMQUEUE_OPEN_TSFLOW` to the absolute project root. Follow the [upstream quickstart](https://github.com/wxyhgk/TSFlow/blob/main/docs/quickstart.md) to start the local backend on loopback port 8010. Reconnect in Local Computing. Completed-result import needs read access to the default local job store and artifacts. Model terms apply separately.
- [Ester Studio](https://github.com/Ahey1/Ester-Studio) — On Windows, set `CHEMQUEUE_OPEN_ESTER` to the absolute path of the [official launcher](https://github.com/Ahey1/Ester-Studio/releases). File handoff leaves ES settings under its own control. Follow the installed version's citation rules when publishing research.

Restart ChemQueue Open after changing these variables. Use trusted installations only. See [Third-party notices](THIRD_PARTY_NOTICES.md).

See [runtime notices](RUNTIME_NOTICES.txt) and [privacy guidance](SECURITY.md) before redistributing. Mobile viewing uses unencrypted HTTP on trusted networks only. Rescan the QR code after reloading. Single-use browser launch tickets expire after 60 seconds.

## Run from source

From the project root with Python 3.12 on macOS:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B chemqueue/app.py --browser --demo
```

On Windows create the environment with `py -3.12 -m venv .venv` and use `.\.venv\Scripts\python.exe` for the next two commands. Stop the server with Ctrl+C. Remove `--demo` to configure your own servers.

## Support

For a [bug report or feature request](https://github.com/MagicAcid666/ChemQueue-Open/issues/new/choose), include the version, platform and steps using synthetic data. Public issues are visible to everyone. Never attach real logs, hostnames, file paths, dashboard URLs, QR codes or unpublished structures. Follow the [security policy](SECURITY.md) for sensitive reports.

[Build and test](docs/build.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Third-party notices](THIRD_PARTY_NOTICES.md)

## Acknowledgments

魔酸 led the project design and testing. ChatGPT assisted with code and documentation. DeepSeek assisted with code review and bug detection.
