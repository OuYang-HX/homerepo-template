# 首次克隆后的手动初始化

在 Home Repo 根目录选择一个入口。日常会话从根目录启动，需要配置本机时按客户端支持进入 `agent-config/`。

| 客户端 | 从仓库根启动 | 用户手动输入 |
| --- | --- | --- |
| Codex CLI | `codex -C agent-config` | 在 `/skills` 中选 `home-init`，或输入 `$home-init` |
| Claude Code | `cd agent-config` 后运行 `claude` | `/home-init` |

命令预览差异、应用本机 Git 用户配置并回读。只想查看时，在命令后注明「仅预览」。引导补齐全局忽略模板，保留已有规则的优先级。尚未配置的 `rerere.enabled` 和 `rerere.autoupdate` 设为 `true`，让 Git 记住冲突解法并在再次匹配时更新暂存区。已有显式设置（包括 `false`）沿用原值。

两个入口共用一份引导。以后新增 Agent 配置时，在这份手动流程里列出具体设置和作用范围。

## Git 全局忽略配置

[gitignore-global](config/gitignore-global) 是跨仓库使用的个人忽略模板，包含编辑器临时文件、GWF 台账和 `.notes/` 等规则。[Home Repo 自己的忽略规则](../.gitignore) 随仓库生效。

换机时，用 `git config --global --path --get core.excludesFile` 查看已配置的文件。未设置时，Git 默认读取 `$XDG_CONFIG_HOME/git/ignore`（通常是 `~/.config/git/ignore`）。目标文件已有内容就按需合并缺少的规则；尚无文件时可将模板复制过去。

## inbox 记录自动整理调度（macOS）

一个通过 Git 汇合的收件箱，选一台设备定时写月包。macOS 可用本仓的用户级 launchd 入口，每天本地时间 09:15 在登录会话运行 `python3 inbox/maintain.py run`。它按当前仓库和 Python 的绝对路径生成 plist。调度状态和最近退出码由 `status` 回读，顶层笔记用 `report` 查看，待核原因留在本机 `.local/inbox-maintenance/next.md`。

在 Home Repo 根目录执行：

```sh
python3 agent-config/inbox_schedule.py install
python3 agent-config/inbox_schedule.py status
python3 inbox/maintain.py report
```

卸载：

```sh
python3 agent-config/inbox_schedule.py uninstall
```

`install` 可重复执行。遇到其他配置的同名任务会停止安装。`print-plist` 可在安装前检查参数。换维护机时先卸载旧端调度并同步仓库，再在新端安装；其他设备可运行 `report` 或检索原件。使用其他调度器时，在选定设备调用同一个 `run` 命令即可。

查已封存月包是否可读，在仓根运行 `python3 inbox/compact.py --verify-all`。它报告实际检查的历史 ZIP 数量。坏包、Git 索引仍跟踪的缺包，或有既往审计证据的缺包会列为错误。初次使用还没有月包时为零。要证明某条记录可恢复，再从完好副本中恢复并按原文词检索。[共享收件箱](../inbox/README.md)
