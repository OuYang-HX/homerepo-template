# 首次克隆后的手动初始化

从仓库根目录选择客户端入口：

| 客户端 | 启动方式 | 手动操作 |
| --- | --- | --- |
| Codex CLI | `codex -C agent-config` | 在 `/skills` 中选择 `home-init`，或输入 `$home-init` |
| Claude Code | `cd agent-config` 后运行 `claude` | 输入 `/home-init` |

两个入口共用[手动初始化流程](.agents/skills/home-init/SKILL.md)。默认只预览；用户选择应用后，脚本才会修改用户级 Git 配置和全局忽略文件。已有忽略规则会保留；已设置的 rerere 值也会保留。

`config/gitignore-global` 是可选的全局忽略规则起始模板。先查看 `git config --global --path --get core.excludesFile`；未配置时通常使用 `$XDG_CONFIG_HOME/git/ignore` 或 `~/.config/git/ignore`。按需合并模板中缺少的规则。
