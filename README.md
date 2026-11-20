# Home Repo

从仓库根启动 Agent，按问题直接打开相应入口。

| 要做什么 | 去哪里 |
| --- | --- |
| 查经验、写知识笔记、看复盘 | `wiki/README.md`，按问题索引到 `wiki/` 内的原文 |
| 找项目在哪台机器、哪个目录 | `repos/README.md`；首次登记可用[项目表示例](shared/tools/projects/projects.example.md) |
| 随手记下没有任务归属的问题 | `inbox/`，每个会话单独一份 |
| 使用通用方法 | [规则](shared/rules/README.md)、[技能](shared/skills/README.md)、[设计依据](shared/research/README.md) |
| 使用个人配置或接续工作 | `personal/` 下的技能、任务、环境说明和个人约定 |

模板更新 `shared/` 和根入口文件。其余工作资料由使用者维护，本机私密资料放在被 Git 忽略的 `.local/`。首次配置 Git 可使用[手动引导](shared/agent-config/README.md)。

从 `template` 克隆的副本用 `git pull --rebase` 更新。若模板仓设为 `upstream`，用 `git pull --rebase upstream template`。从旧布局升级且已有个人资料时，按[一次性迁移说明](shared/docs/home-repo.md#旧布局迁移)整理。
