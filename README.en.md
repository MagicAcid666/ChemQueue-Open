# ChemQueue Open

**v0.1.0-beta.5 · [中文](README.md) · [MIT](LICENSE) · [Release notes](CHANGELOG.md)**

Monitor computational chemistry jobs across multiple clusters, check available nodes, transfer files and group calculations into projects on your own computer. The interface and [offline manual](docs/guide.html) are in Chinese.

![Synthetic queues and node availability](docs/screenshots/dashboard.png)

**Windows package terms** — Before using or redistributing the Windows package, read and agree to the Windows binary terms in `_internal/notices/Python.txt`. Preserve Microsoft notices, use Microsoft's distributable code only on permitted Microsoft platforms, avoid implying endorsement or using it in malicious, deceptive or unlawful software, and require equivalent protection downstream. If you do not agree, do not use or redistribute the Windows package. These terms apply to Microsoft distributable code only and do not change the MIT license of ChemQueue's own source.

## Try it offline

Extract the entire archive and run the demo command from the extracted directory. No cluster account is required. For real connections, double-click the executable or app without the demo flag.

| Platform | Archive | Demo |
| --- | --- | --- |
| Windows 10/11 x64 with Edge | `ChemQueue-Open-Windows-x64.zip`, keep `_internal` | `.\ChemQueue.exe --demo` |
| macOS 14+, Apple silicon and Intel | `ChemQueue-Open-macOS-Universal.zip` | `open "ChemQueue Open.app" --args --demo` |

Both packages include the HTML manual. The Windows build is unsigned. The cross-built Mac app has passed static checks only and has no Developer ID signature or notarization. If blocked, keep OS protections enabled and verify provenance. On Mac, the app uses the default browser, in-panel notifications and session-only passwords.

## Run from source

From the project root with Python 3.12 on macOS:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B chemqueue/app.py --browser --demo
```

On Windows create the environment with `py -3.12 -m venv .venv` and use `.\.venv\Scripts\python.exe` for the next two commands. Stop the server with Ctrl+C. Remove `--demo` to configure your own servers.

## Work through a project

In **项目与结果** (Projects), select related calculations and choose **归入项目** to assign them a name. Open that project and select **完成矩阵** to identify missing steps. Compare results, plot reaction barriers and inspect transition states. Alpha, Beta and all teaching results are synthetic. Verify scientific conclusions against the original calculations.

![Project progress, analysis tools and results table](docs/screenshots/projects.png)

## When terminal SSH works but the dashboard times out

Select **内置 SSH 密钥** in the connection dialog to try the built-in SSH client. It reuses a verified connection across polls. Save the choice in server settings and restart to make it the default. Leave the path blank for the agent and default keys, or select one local private key explicitly. Use the actual hostname, port and login name. Neither client imports SSH aliases, jumps or proxy configuration. Verify host fingerprints independently. Never upload private keys or raw terminal output. If authentication succeeded, check non-interactive Bash and Python startup, scheduler response and filesystem availability.

### Host signature negotiation

The legacy RSA host signature option is off by default. Use it for a single host only if its administrator confirms an ssh-rsa-only endpoint. Verify the RSA host fingerprint independently and save the matching host and port in known_hosts before enabling the option. Save and restart. Modern algorithms retain priority. Request a server upgrade and disable the option afterwards. An RSA user key by itself does not require this setting.

## Connect a cluster

1. Confirm SSH, remote Python availability and the host fingerprint with your administrator. Save the verified host key in `known_hosts` for the correct port. Key authentication requires local OpenSSH and bypasses SSH config aliases and proxy settings.
2. In **服务器设置**, add an alias, host, port, username, scheduler and authentication method. Configure resources, queue or partition and executable paths per server. Enable any subset of 1–32 entries and apply your selection. Restart after editing an active list. Use a new alias for a different target.
3. Passwords are entered at login. Auto-connect is opt-in. Windows can store passwords in Credential Manager. Limit monitoring to your own folders on shared accounts. Check command detection and resource units before submitting an authorized small test.
4. PBS/Torque and [Slurm](docs/slurm.md) support queue and node monitoring, job control, throttled batches and multi-step calculations. Slurm was tested with simulations. Site policies and output formats vary. Use file-only mode for transfers without a supported scheduler.

Settings, history and downloads live under `ChemQueueOpen` in local app data. Set `CHEMQUEUE_OPEN_DATA_PARENT` to an absolute parent directory outside the source tree to isolate an installation. Never share this folder, dashboard links, QR codes or raw logs. External chemistry tools and licenses are supplied by users.

[Build and test](docs/build.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Third-party notices](THIRD_PARTY_NOTICES.md)

## Optional upstream applications

ChemQueue Open is independent and has no affiliation with or endorsement from either project. Install upstream releases separately. We ship neither application, modified builds nor model weights.

- [TSFlow](https://github.com/wxyhgk/TSFlow) — Set `CHEMQUEUE_OPEN_TSFLOW` to the absolute project root. Follow the [upstream quickstart](https://github.com/wxyhgk/TSFlow/blob/main/docs/quickstart.md) to start the local backend on loopback port 8010. Reconnect in Local Computing. Completed-result import needs read access to the default local job store and artifacts. Model terms apply separately.
- [Ester Studio](https://github.com/Ahey1/Ester-Studio) — On Windows, set `CHEMQUEUE_OPEN_ESTER` to the absolute path of the [official launcher](https://github.com/Ahey1/Ester-Studio/releases). File handoff leaves ES settings under its own control. Follow the installed version's citation rules when publishing research.

Restart ChemQueue Open after changing these variables. Use trusted installations only. See [Third-party notices](THIRD_PARTY_NOTICES.md).

See [runtime notices](RUNTIME_NOTICES.txt) and [privacy guidance](SECURITY.md) before redistributing. Mobile viewing uses unencrypted HTTP on trusted networks only. Rescan the QR code after reloading. Single-use browser launch tickets expire after 60 seconds.

## Acknowledgments

魔酸 led the project design and testing. ChatGPT assisted with code and documentation. DeepSeek assisted with code review and bug detection.
