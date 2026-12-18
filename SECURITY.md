# 数据保护与发布检查

- 管理面板只监听本机回环地址。启动链接带有临时授权信息，请勿分享链接、完整地址栏截图或浏览器网络记录。可选手机查看会额外开启只读监听，仅在可信网络短时使用，用完关闭。
- 密码登录要求匹配已信任的主机密钥。连接目标发生变化时，先向管理员核实。请勿通过关闭指纹校验解决连接问题。
- 服务器地址、登录名、密钥路径、本机设置和作业数据库均属于用户私有数据。不要在共享机器上开启自动连接。文件夹筛选控制本地监控范围，服务器权限仍由远端账户决定。
- 演示和测试要用合成数据。新增示例请逐项检查分子、坐标、能量、文件名、任务编号、目录、注释及导出元数据。复核包即使隐藏身份，化学结构也可能包含未公开的研究信息。
- 发布前使用干净的源码目录逐项核对文件清单、Git 历史和最终压缩包。排除本机配置、环境文件、凭据、数据库、备份、计算输入和结果、真实截图、缓存及依赖目录。忽略规则无法撤销历史提交。
- 先核对作者授权、第三方声明和项目许可证，再公开仓库。提交问题时只附可复现的虚构输入、系统版本和经过检查的报错摘要。


## 安全问题与私密报告 / Private reporting

如果仓库启用了私密漏洞报告，请从 Security 页面私下报告。否则仅公开请求私下联系，请勿把漏洞细节、可用凭据、真实计算或访问链接贴进 Issue。若凭据已泄露，请立即撤销或更换。

Use private vulnerability reporting under Security if available. Otherwise request a private channel without disclosing details. Revoke exposed credentials promptly. Never post local dashboard URLs, mobile QR codes, server identities, research data or raw logs. Verify SSH fingerprints with your administrator. Folder filters only affect local monitoring. Enable mobile access only briefly on a trusted network.

## 使用时的数据边界

- 浏览器启动票据只可使用一次，60 秒后失效。访问后浏览器标签页持有本次会话权限，退出时请关闭页面。终端输出在有效期内仍需保密。不要转发页面链接。
- 手机查看默认关闭。开启后，选定网络接口通过未加密 HTTP 提供只读数据，最长 8 小时。服务器使用临时编号，仍会传输任务数字编号、状态、时间与资源统计。请在可信网络或 VPN 使用，结束时在设置中关闭共享。手机刷新后需重新扫码。
- 未加密的记录备份、导出文件、操作记录和显示通知可能包含标识信息。共享设备请关闭通知或隐藏锁屏预览。不要把工作目录、数据目录或演示以外的截图放进仓库。
- 用户主动连接集群、外部程序或手机服务时，数据会经所选通道处理。独立安装的软件受其自身数据策略约束。不要用真实研究资料测试第三方工具的分享功能。

## 首次提交

在独立的源码根目录先运行 `python -B release_guard.py`。暂存后运行 `python -B release_guard.py --index` 并人工检查全部暂存差异、提交署名和邮箱。检查器比对当前文件与暂存对象，无法审查已有历史、文件内的全部隐私或第三方权属。误提交访问凭据时请先撤销或轮换，再按 [GitHub 指南](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository) 处理历史记录。
