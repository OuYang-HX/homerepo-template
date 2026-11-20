# Home Repo 说明

这个仓库沿用 Matt Pocock 的 Home Repo 做法。共同使用的技能和约定随 Git 维护，各项目保留源码、构建命令和专属规则。结构取舍、实验数据及来源见[设计调研](../research/2026-11-21-home-repo.md)。日常入口在[仓库首页](../README.md)，会话与迁移见 [Super Agent 工作目录](super-agent.md)。

## 资料放在哪里

根 AGENTS.md 保存每次工作都要知道的原则。某种操作必须遵守的约束写入 [rules/](../rules/README.md)。反复使用的多步做法放在 workflows/，按阶段引用规则和技能。自有技能及脚本在 [skills/](../skills/README.md) 维护。某次工作才有的输入、进展和现场记录归入[任务](../tasks/README.md)。[Wiki](../wiki/README.md) 保存提炼后的知识，research/ 保存带出处和日期的研究依据。搭建另一套 Home Repo 可参考[初始化提示词](setup-home-repo.md)。

## 本机资料与 Git 忽略

| 内容 | 保存位置 |
| --- | --- |
| 本机私有路径覆盖 | `.local/project-paths.json`；共享的设备简称和主目录相对路径见[项目索引](../repos/README.md) |
| 私密现场记录、部署清单和待归档材料 | `.local/`，无归属的私密记录按会话写到 `.local/inbox/sessions/` |
| 本机历史知识档案 | `.local/wiki/archive/` |
| Agent 运行状态和生成目录 | 按工具原生位置忽略，例如 `.notes/`、`.workbuddy/memory/`、`.agents/skills/` |
| 可以跨机共享的配置 | 按文件跟踪，如 [agent-config/](../agent-config/README.md) 的 Git 忽略模板 |

忽略规则见 [.gitignore](../.gitignore)。克隆会带走共享内容。本机资料、安全备份和凭据由各自的恢复方式提供，私密内容不交给自动整理模型。

新机需要在其他项目忽略本机草稿和工具产物时，可沿用[全局 Git 忽略模板](../agent-config/README.md)。
