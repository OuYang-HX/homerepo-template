# Home Repo

从这里启动 Agent，实际开发进入对应项目的工作树。

| 要做什么 | 直接入口 |
| --- | --- |
| 找项目的执行机器和目录 | `repos/README.md`，也可运行 `python3 repos/resolve.py <项目名> --route` |
| 查知识、经验和复盘 | `wiki/README.md` |
| 接续任务或随手记录 | `tasks/`；无任务归属时写 `inbox/` |
| 整理跨会话随手记、找回归档或核对旧依据 | [收件箱维护](inbox/README.md)，从 `python3 inbox/maintain.py report` 开始 |
| 提交、检查或修复代码 | [场景规则](rules/README.md)；审查改动时读[代码审查流程](workflows/code-review.md) |
| 调用技能 | `skills/<名称>/SKILL.md`，按需查看[技能说明](skills/README.md) |
| 把一种已经验证的做法交给别人 | [可单独复制的经验工作流](workflows/share-experience.md)，含接手示例、反例和采用方式 |
| 找设计依据或恢复设备配置 | [研究资料](research/README.md)、`systems/`、[首次克隆后的配置](agent-config/README.md) |

个人项目、笔记和技能直接放在相应用途的目录。只留本机的资料放在 Git 忽略的 `.local/`。新仓可从[项目表示例](repos/examples/projects.example.md)开始。

第一次试用可以只打开上表的经验工作流，里面的练习不依赖项目配置。需要接手自己的任务时再建 `tasks/`，需要知识索引时建 `wiki/README.md`。收到 ZIP 的使用者可直接解压到新目录，以后按需比较新版文件。

从 `template` 克隆的副本用 `git pull --rebase` 更新。若模板仓设为 `upstream`，用 `git pull --rebase upstream template`。旧布局中已有的个人文件见[迁移说明](docs/home-repo.md#旧布局迁移)。
