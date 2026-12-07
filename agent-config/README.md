# 首次克隆后的手动初始化

在 Home Repo 根目录选择一个入口。日常会话从根目录启动，需要配置本机时按客户端支持进入 `agent-config/`。

若收到的是 ZIP，在准备采用 Git 配置时先进入解压后的仓根，运行 `git init`，核对 `git rev-parse --show-toplevel` 指向这里。解压在另一个 Git 仓内时，这一步可让本副本使用自己的仓库上下文。

| 客户端 | 从仓库根启动 | 用户手动输入 |
| --- | --- | --- |
| Codex CLI | `codex -C agent-config` | 在 `/skills` 中选 `home-init`，或输入 `$home-init` |
| Claude Code | `cd agent-config` 后运行 `claude` | `/home-init` |

命令预览差异、应用本机 Git 用户配置并回读。只想查看时，在命令后注明「仅预览」。引导补齐全局忽略模板，保留已有规则的优先级。尚未配置的 `rerere.enabled` 和 `rerere.autoupdate` 设为 `true`，让 Git 记住冲突解法并在再次匹配时更新暂存区。已有显式设置（包括 `false`）沿用原值。

两个入口共用一份引导。以后新增 Agent 配置时，在这份手动流程里列出具体设置和作用范围。

## 开发派工查询

先按[开发协作](../rules/development.md)判断角色与派工需要。需要读取当前入口的偏好时，从仓根运行 `python3 agent-config/development_dispatch.py --agent <当前 Agent ID>`。命令只读，输出 JSON：`role` 标识当前职责（`router` 或 `worker`），`channel`、`executor`、`model` 和 `effort` 用于选择执行端的启动参数。

随模板分发的[入口配置](config/development-dispatch.json)为空（`{}`），直开查询结果为 `role: router` 和 `channel: direct`（由当前会话直接处理）。有明确派工时加 `--dispatched`，结果为 `role: worker` 和 `channel: assigned`（直接按原派工执行，沿用已有通道和参数）。查询只输出决定，启动与释放会话由所用通道负责。

在自己的副本中可写入以下合成绑定，再用 `--agent example-router` 查看结果。请换成执行环境实际支持的入口、通道和执行者；静态绑定可按需设 `model` 和 `effort`。

```json
{
  "example-router": {"channel": "orca", "executor": "example-worker"}
}
```

已安装 `development-executor` 的使用者可将 `codex` 条目设为 `{"source": "development-executor"}`。查询会调用本机技能目录下的 `preference.py show`：偏好停用时输出 `channel: direct`；启用 Codex 执行者时沿用返回的模型和 effort，默认走满足要求的原生子 Agent 通道，需要 Orca 能力或用户要求 Orca 时加 `--require-orca`；其他启用的执行者走 Orca，沿用其运行时参数。读取已配置的偏好失败时检查命令返回的错误。

## 客户端项目标识（可选）

如果使用的客户端依赖仓根 `.agents/project.json` 识别同一个项目，建议在自己的个人分支另行保存 `agent-config/project.json`（不要写入公共模板）。换机并需要沿用项目标识时，在仓库根执行 `mkdir -p .agents && cp -n agent-config/project.json .agents/project.json`，已有本机配置会保留。

## Git 全局忽略配置

[gitignore-global](config/gitignore-global) 是跨仓库使用的个人忽略模板，包含编辑器临时文件、GWF 台账和 `.notes/` 等规则。[Home Repo 自己的忽略规则](../.gitignore) 随仓库生效。

换机时，用 `git config --includes --show-scope --show-origin --path --get-all core.excludesFile` 查看各层已配置的文件。初始化采用最后一条 `global` 值，包含 XDG 用户配置、`~/.gitconfig` 及其包含文件。未设置时，Git 默认读取 `$XDG_CONFIG_HOME/git/ignore`（通常是 `~/.config/git/ignore`）。目标文件已有内容就按需合并缺少的规则，尚无文件时可将模板复制过去。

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

`install` 可重复执行。`print-plist` 可在安装前检查参数。同一台 Mac 上移动仓库或更换 Python 后，从新仓根运行 `status`。若回显的旧路径属于这次迁移，在新仓根执行它给出的 `uninstall --previous-paths` 完整命令，再用 `install` 安装当前路径。遇到同名任务不匹配或 launchd 查询失败时，先核对状态。换维护机时先在旧机卸载调度并同步仓库，再在新机安装。其他设备可运行 `report` 或检索原件。使用其他调度器时，在选定设备调用同一个 `run` 命令即可。

查已封存月包是否可读，在仓根运行 `python3 inbox/compact.py --verify-all`。它报告实际检查的历史 ZIP 数量。坏包、Git 索引仍跟踪的缺包，或有既往审计证据的缺包会列为错误。初次使用还没有月包时为零。要证明某条记录可恢复，再从完好副本中恢复并按原文词检索。[共享收件箱](../inbox/README.md)
