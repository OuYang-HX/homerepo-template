---
name: home-init
description: 用户点名后，在首次克隆 Home Repo 的设备上初始化个人配置。
---

仅在用户手动选中本技能时执行。用 Git 定位 Home Repo 根目录，在根目录运行 `python3 shared/agent-config/init_git.py --check` 查看本机差异。

用户注明「仅预览」时，报告差异即可。执行初始化时，若有缺项，运行同一脚本的 `--apply`，再用 `--check` 回读。报告全局忽略规则及 rerere 设置的变更。当前引导仅处理本机 Git 用户配置。
