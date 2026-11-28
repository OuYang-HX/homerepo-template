---
name: home-init
description: 用户点名后，在首次克隆 Home Repo 的设备上初始化个人配置。
---

仅在用户手动选中本技能时执行。从本技能在当前副本中的实际路径定位其所属的 `agent-config/`，在该目录运行 `python3 init_git.py --check` 查看本机差异。在 ZIP 副本使用初始化前，核对 `git rev-parse --show-toplevel` 的结果确为该 `agent-config/` 的父目录。若缺少仓库或结果指向其上层，按[首次配置说明](../../../README.md)定位并初始化这份副本。

用户注明「仅预览」时，报告差异即可。执行初始化时，若有缺项，运行同一脚本的 `--apply`，再用 `--check` 回读。报告全局忽略规则及 rerere 设置的变更。当前引导仅处理本机 Git 用户配置。
