# Home Repo

从这里启动 Agent，实际开发进入对应项目的工作树。

| 要做什么 | 直接入口 |
| --- | --- |
| 找项目的执行机器和目录 | `repos/README.md`，也可运行 `python3 repos/resolve.py <项目名> --route` |
| 查知识、经验和复盘 | `wiki/README.md` |
| 接续任务或随手记录 | `tasks/`；无任务归属时写 `inbox/` |
| 提交、检查或修复代码 | [场景规则](rules/README.md)；审查改动时读[代码审查流程](workflows/code-review.md) |
| 调用技能 | `skills/<名称>/SKILL.md`，按需查看[技能说明](skills/README.md) |
| 找设计依据或恢复设备配置 | [研究资料](research/README.md)、`systems/`、[首次克隆后的配置](agent-config/README.md) |

个人项目、笔记和技能直接放在相应用途的目录。只留本机的资料放在 Git 忽略的 `.local/`。新仓可从[项目表示例](repos/examples/projects.example.md)开始。

从 `template` 克隆的副本用 `git pull --rebase` 更新。若模板仓设为 `upstream`，用 `git pull --rebase upstream template`。旧布局中已有的个人文件见[迁移说明](docs/home-repo.md#旧布局迁移)。
