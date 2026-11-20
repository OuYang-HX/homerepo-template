# 首次克隆后的手动初始化

在 Home Repo 根目录选择一个入口。日常会话从根目录启动，需要配置本机时按客户端支持进入 `shared/agent-config/`。

| 客户端 | 从仓库根启动 | 用户手动输入 |
| --- | --- | --- |
| Codex CLI | `codex -C shared/agent-config` | 在 `/skills` 中选 `home-init`，或输入 `$home-init` |
| Claude Code | `cd shared/agent-config` 后运行 `claude` | `/home-init` |

命令预览差异、应用本机 Git 用户配置并回读。只想查看时，在命令后注明「仅预览」。引导补齐全局忽略模板，保留已有规则的优先级。尚未配置的 `rerere.enabled` 和 `rerere.autoupdate` 设为 `true`，让 Git 记住冲突解法并在再次匹配时更新暂存区。已有显式设置（包括 `false`）沿用原值。

两个入口共用一份引导。以后新增 Agent 配置时，在这份手动流程里列出具体设置和作用范围。

## Git 全局忽略配置

[gitignore-global](config/gitignore-global) 是跨仓库使用的个人忽略模板，包含编辑器临时文件、GWF 台账和 `.notes/` 等规则。[Home Repo 自己的忽略规则](../../.gitignore) 随仓库生效。

换机时，用 `git config --global --path --get core.excludesFile` 查看已配置的文件。未设置时，Git 默认读取 `$XDG_CONFIG_HOME/git/ignore`（通常是 `~/.config/git/ignore`）。目标文件已有内容就按需合并缺少的规则；尚无文件时可将模板复制过去。
