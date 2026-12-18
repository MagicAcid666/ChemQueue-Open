# ChemQueue Open

**v0.1.0-beta.5 · [English](README.en.md) · [MIT](LICENSE) · [更新记录](CHANGELOG.md)**

在一台电脑上查看多个集群的排队情况和空闲节点，按文件夹找到计算，再把相关结果归入同一个项目。支持 PBS / Torque、Slurm 和仅文件模式。界面与离线手册使用中文。

![离线演示中的任务状态、节点余量和任务列表](docs/screenshots/dashboard.png)

**Windows 包使用与转发条件**　使用或转发前请阅读并同意包内 `_internal/notices/Python.txt` 的 Windows 二进制分发条款。仅对其中的 Microsoft 可再分发代码，须保留权利声明，限在 Microsoft 允许的平台使用，不得暗示 Microsoft 背书或用于恶意、欺骗、违法程序。再分发时须要求下游遵守同等保护条款。不同意请勿使用或转发该 Windows 包。这些条件不改变 ChemQueue 原创源码的 MIT 许可。

## 第一次用，先试离线演示

无需服务器账号。选择适合你的压缩包，完整解压后在程序目录运行演示命令。准备接入集群时再双击启动。

| 平台 | 压缩包与启动方式 | 演示命令 |
| --- | --- | --- |
| Windows 10 / 11 x64，建议保留 Edge | `ChemQueue-Open-Windows-x64.zip`，保留 `_internal` 并双击 `ChemQueue.exe` | `.\ChemQueue.exe --demo` |
| macOS 14+，Apple 芯片或 Intel | `ChemQueue-Open-macOS-Universal.zip`，双击 `ChemQueue Open.app` | `open "ChemQueue Open.app" --args --demo` |

两个包都带离线 HTML 手册。也可以下载源码中的[图文手册](docs/guide.html)，在浏览器本地打开。手册作者为魔酸、GPT龙娘。

Windows 包未签名。Mac 包已交叉构建并进行静态核验，尚未在 Mac 实机验证，也没有 Developer ID 签名和公证。Mac 使用默认浏览器、面板内通知和会话密码。若系统安全检查阻止启动，请保持安全设置，先核对来源，或改用源码演示。

## 从源码运行

准备 Python 3.12，在项目根目录创建虚拟环境。以下命令适用于 Windows PowerShell。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B chemqueue/app.py --browser --demo
```

macOS 可用 `python3.12 -m venv .venv`，将后两行的解释器换为 `.venv/bin/python`。要连接自己的服务器，去掉 `--demo`。在浏览器模式下关闭最后一个面板标签页后服务会自动退出，也可在终端按 Ctrl+C 停止。

## 从一个项目开始

演示中的 Alpha 和 Beta 是虚构服务器。点击「项目与结果」，选中相关任务，用「归入项目」命名，再从左栏打开项目查看「完成矩阵」。还可以试用结果对比、反应路径与能垒图、构象叠合和过渡态验证。示例仅供练习，真实计算结论需结合原始日志和结构复核。

![离线项目列表、分析工具与结果表格](docs/screenshots/projects.png)

## 终端能登录，程序提示超时怎么办？

1. 在「连接服务器」中选择「内置 SSH 密钥」再连接。它复用同一条 SSH 连接，避免轮询时反复启动系统 SSH。验证可用后，在「服务器设置」里选择该方式并保存，退出重开即可沿用。
2. 使用实际主机名、端口、登录用户名。私钥路径留空时内置客户端会尝试代理和默认密钥，指定时仅尝试该私钥。口令保护的密钥可以先在本机加载至 SSH 代理，再将路径留空。程序不会要求上传私钥。
3. 两种方式都需要可信主机记录，均不解析 SSH 配置中的别名、代理或跳板。若终端依赖这些设置，请向管理员确认可直连的入口。请勿关闭指纹检查。
4. 若已提示认证通过，请按提示检查远端非交互 Bash、Python、调度器与文件系统响应。反馈时只提供程序版本、连接方式和脱敏后的提示，不发送凭据或原始终端输出。

### 提示无法协商主机签名算法

如管理员确认主机只提供旧式 `ssh-rsa` 签名，请先通过可信渠道核验该主机和端口的 RSA 主机公钥并保存到 `known_hosts`，然后在「服务器设置」中单独勾选「兼容旧式 RSA 主机签名」，保存并完整重启。该选项默认关闭，优先使用现代算法。旧式签名依赖 SHA-1，建议管理员升级服务端，升级后请关闭该选项。仅仅使用 RSA 私钥无需勾选。

## 接入自己的服务器

1. 确认登录节点允许 SSH 与 Python，并在终端通过管理员提供的可信渠道核对主机指纹，保存到当前用户的 `known_hosts`。非标准端口需核对对应端口的主机记录。密钥模式调用本机 OpenSSH，忽略 SSH 配置文件中的主机别名、转发和跳板配置。需要代理的站点应先确认网络可达。
2. 运行 `python -B chemqueue/app.py --browser`。首次启动显示服务器设置。填写别名、主机、端口、登录名、调度系统和登录方式。PBS 用户可填写队列，Slurm 用户可填写分区。两者都能分别保存默认资源和 g16 路径。
3. 可保存 1–32 台服务器。勾选要启用的连接，修改勾选后点「应用选择」，再点「进入控制台」。密码只在登录窗口输入。默认不自动登录。需要自动登录时单独开启自动连接，密码方式还要在 Windows 登录窗口选择保存凭据。
4. 连接后先在卡片设置里检测命令，再和集群终端对照任务、节点与目录。共用账号建议配置「只监控指定文件夹」。如果需要提交任务，先用获准的小算例确认队列、资源单位、命令和输出路径。
5. 已运行的面板修改服务器列表后需完整退出并重开。别名与登录目标及调度器绑定，换目标时新建别名。移除连接前先删除保存的密码并断开连接。移除连接会保留历史。

| 模式 | 可用范围 | 限制 |
|---|---|---|
| PBS / Torque | 队列、节点、提交与作业控制、批次及多步计算 | 依赖站点的命令、输出格式和队列策略 |
| [Slurm](docs/slurm.md) | 队列、节点、分区、提交、挂起、释放、取消、限流批次、多步计算、续算和记账 | 已通过模拟测试，真实集群仍需按站点验收 |
| 仅文件 | 远程目录、上传与下载 | 不要求调度器，不提供队列操作 |

**切换服务器数量**　从控制台的「服务器设置」调整勾选，点击「应用选择」。取消勾选会保留配置和本地历史。先处理待投递的本地批次与传输，再完整退出并重开。停用的服务器不会自动登录或轮询。单台服务器独占一行，多台随窗口宽度分栏，超过四台时卡片区可独立滚动。仅文件连接不参与计算资源选择。其他调度器可先使用仅文件模式。

**任务名称**　优先显示工作目录的最后一级文件夹名。悬停可查看完整目录、原作业名和编号。目录无法识别时显示原作业名。搜索原作业名、目录或编号都可以找到任务。显示名不改变远程文件名、调度器作业名或日志匹配关系。

## 数据和本机工具

- 数据根目录是系统本地应用数据目录下的 `ChemQueueOpen`。Windows 默认为 `%LOCALAPPDATA%\ChemQueueOpen`。可在启动前设置绝对路径 `CHEMQUEUE_OPEN_DATA_PARENT`，软件会在该目录下建立同名子目录。请将其放在代码仓库之外。
- `connections.json` 存储连接信息和身份绑定，`local` 保存本机历史与偏好，`downloads` 是默认下载位置。连接信息和归档包含隐私，详见[发布前检查](SECURITY.md)。
- 可选的 `CHEMQUEUE_OPEN_ESTER`、`CHEMQUEUE_OPEN_MULTIWFN`、`CHEMQUEUE_OPEN_VMD` 指向相应的可信可执行文件，`CHEMQUEUE_OPEN_TSFLOW` 指向本机 TSFlow 安装目录。服务器转换 chk 文件时需要能在登录环境中找到 formchk。


## 可选的原版软件

ChemQueue Open 是独立项目，与下列上游项目没有隶属或官方背书关系。请从原项目自行获取适合本机的版本。源码包和免安装包均不含这两个软件、修改版或模型权重。

- [TSFlow 原项目](https://github.com/wxyhgk/TSFlow) · [安装与启动](https://github.com/wxyhgk/TSFlow/blob/main/docs/quickstart.md)。将 `CHEMQUEUE_OPEN_TSFLOW` 设为原版项目根目录的绝对路径。按上游说明启动本机后端，打开「本地计算 → 重新连接」。仅连接回环地址的 8010 端口，接口文档位于 `/docs`。导入已完成结果需要能只读访问该目录下原版默认的任务库及附件。模型须另行获得授权。
- [Ester Studio 原项目](https://github.com/Ahey1/Ester-Studio) · [官方下载](https://github.com/Ahey1/Ester-Studio/releases)。Windows 下将 `CHEMQUEUE_OPEN_ESTER` 设为原版 `Ester-Studio.exe` 的绝对路径。ChemQueue 仅请求启动或交接文件，计算预设由 ES 自己管理。发表研究时请按所用版本的许可说明用途并引用。

修改环境变量后完全退出并重新打开 ChemQueue Open。请只连接可信的原版服务和程序。未安装时仍可使用远程队列等功能。详见[第三方声明](THIRD_PARTY_NOTICES.md)。

## 开发与反馈

- [构建、自检与离线测试](docs/build.md) · [贡献指南](CONTRIBUTING.md) · [隐私与安全](SECURITY.md)
- 项目原创部分使用 [MIT 许可证](LICENSE)。[第三方声明](THIRD_PARTY_NOTICES.md)列出随附组件。外部计算软件、授权和集群账户由用户自行准备。

发布前请检查[运行库声明](RUNTIME_NOTICES.txt)、[隐私与发布检查](SECURITY.md)及第三方授权。手机只读连接使用未加密 HTTP，仅限可信网络，刷新后请重新扫码。启动时显示的一次性面板链接请在 60 秒内使用。

## 致谢

魔酸负责项目设计与测试。ChatGPT 协助编写代码和文档，DeepSeek 协助审查代码、排查缺陷。
