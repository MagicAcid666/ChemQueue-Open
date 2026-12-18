# 参与开发 / Contributing

欢迎用中文或英文反馈问题。请先用离线演示复现，记录版本、操作系统、调度器种类、最短步骤和预期行为。请勿附上真实地址、登录名、目录、作业号、授权链接、分子结构、原始日志或备份。安全问题请按 [SECURITY.md](SECURITY.md) 处理。

1. 在独立环境里按 [README](README.md) 运行 `--demo`。为开发环境指定独立数据目录。测试只用临时文件、虚构身份和模拟调度器。
2. 每次提交聚焦一个问题，补上离线回归测试。涉及 PBS 或 Slurm 时，覆盖失败、取消、权限不足或输出缺失等适用情形。
3. 按[构建说明](docs/build.md)运行测试，说明平台、结果和未验证项。界面变更请检查单台、多台、窄窗口以及中文文件名。
4. 提交前审阅 `git diff --cached` 和暂存的文件名、图片及元数据。确认拥有贡献内容的相应权利，并保留第三方许可证。项目原创贡献采用 [MIT](LICENSE)。

Issues and pull requests are welcome in Chinese or English. Start from the offline demo. Keep one change per pull request, add a regression test and list the platforms actually tested. Use temporary profiles and synthetic fixtures only. Never share private hosts, job identifiers, research data, original logs, backups or access links. Review staged files and image metadata. Preserve third-party notices and contribute only material you have the right to share under MIT. See [build and test](docs/build.md) and [security](SECURITY.md).
