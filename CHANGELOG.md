# 更新记录 / Changelog

## v0.1.0-beta.5-r1 · Windows

- 「保存连接」和「应用选择」分别保存连接参数与服务器勾选，保留另一侧尚未保存的改动。离开未保存的连接编辑时增加确认提示。
- 补充别名规则、手动启用服务器、完成矩阵入门和离线演示说明。主程序仍显示 v0.1.0-beta.5，原预发布与 macOS 包保持不变。

Windows R1 preserves pending changes in the other pane when saving server settings. It adds a discard prompt and updates the setup and demo instructions. The executable retains the base version.

## v0.1.0-beta.5

- 手机只读页隐藏账号别名，改用每次共享的临时服务器编号。刷新手机页面后请重新扫码。浏览器和终端启动入口改用一次性链接。
- 补充运行库许可，Windows 以可替换源码加载 Paramiko。Mac 保留用于距离和最优匹配的两个 SciPy 扩展及许可。
- 新增发布内容与 Git 暂存区检查，扩展私有文件排除规则。

Adds per-session mobile labels, single-use launch links, dependency notices, replaceable Paramiko sources and a staged-file check.

## v0.1.0-beta.4

- 本地计算只适配独立安装的原版 Ester Studio 和 TSFlow。请先按上游文档启动 TSFlow 后端，再点「重新连接」。演示使用虚构数据。
- 新增原项目链接、第三方许可及科研引用提示。构建时检查项目文件清单，排除外部应用、权重和本地数据。

The optional adapters target separately installed upstream releases. Start TSFlow with its own tools before reconnecting. This release adds attribution and packaging checks.

## v0.1.0-beta.3

- 修复仅提供旧式 RSA 主机签名的服务器在密码认证前握手失败的问题。服务器设置新增独立兼容开关，默认关闭，保留主机公钥校验。
- 区分主机签名算法协商失败、主机指纹变化与账号认证失败。

Adds per-host legacy RSA host signature compatibility for verified hosts, disabled by default. Host-key negotiation errors are now distinguished from login failures.

## v0.1.0-beta.2

- 新增可选「内置 SSH 密钥」登录。指定私钥时只使用该文件，留空可用代理和默认密钥。保留主机指纹核验。
- 缩小登录检查请求，隔离 Bash 登录脚本输入，远端收到完整请求后即可开始处理。队列查询独立计时，区分 SSH 连接、远端启动与队列读取超时。
- 系统 OpenSSH 仍为原配置的默认方式。使用内置客户端时可在服务器设置保存偏好。

Adds optional persistent SSH key sessions, smaller probes, length-checked requests and stage-specific timeout messages. Existing OpenSSH settings are retained.

## v0.1.0-beta.1

首个本地候选版本。首次使用从空配置开始，可先体验离线演示。

- 自定义服务器列表，支持 PBS / Torque、Slurm 和仅文件连接。任务名称优先采用工作文件夹名。
- 监控范围、星标日志、断点续传、批次限流、多步计算、项目归档和分析工具。
- 修正 Windows 包与源码界面不一致的问题，补齐 Mac 构建依赖清单、下载校验与重试。
- 提供中英文说明、虚构演示截图、离线中文手册及 MIT 许可证。

First beta candidate. Includes configurable SSH connections, job monitoring, resumable transfers, batch control and project analysis. The Windows bundle now reflects current UI sources. The universal macOS build includes locked input preparation. Slurm is simulation-tested. macOS is cross-built and statically checked only. Neither desktop package has a publisher signature.

### 分发文件 / Assets

- `ChemQueue-Open.zip` — 源码 / source
- `ChemQueue-Open-Windows-x64.zip` — Windows portable
- `ChemQueue-Open-macOS-Universal.zip` — macOS 14+, Apple silicon and Intel
- `ChemQueue-Open-使用手册.pdf`, `ChemQueue-Open-使用手册.html` — Chinese manual
- `ChemQueue-Open-SHA256SUMS.txt` — SHA-256 checksums
