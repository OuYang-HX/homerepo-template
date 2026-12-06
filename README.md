# Home Repo

从这里启动 Agent，实际开发进入对应项目的工作树。

| 要做什么 | 直接入口 |
| --- | --- |
| 找项目的执行机器和目录 | 首次按[项目表说明](repos/examples/README.md)登记，以后用 `python3 repos/resolve.py <项目 ID> --route` |
| 查知识、经验和复盘 | [研究索引](research/README.md)，已有个人知识时也查 `wiki/README.md` |
| 接续任务或随手记录 | [跨会话任务索引](tasks/README.md)，无任务归属时写 `inbox/` |
| 整理跨会话随手记、找回归档或核对旧依据 | [收件箱维护](inbox/README.md)，从 `python3 inbox/maintain.py report` 开始 |
| 提交、检查或修复代码 | [场景规则](rules/README.md)；审查改动时读[代码审查流程](workflows/code-review.md) |
| 调用技能 | `skills/<名称>/SKILL.md`，按需查看[技能说明](skills/README.md) |
| 把一种已经验证的做法交给别人 | [可单独复制的经验工作流](workflows/share-experience.md)，含接手示例、反例和采用方式。维护者见[模板发布与回验](docs/publish-template.md) |
| 找设计依据或恢复设备配置 | [研究资料](research/README.md)、[首次克隆后的配置](agent-config/README.md)，个人设备说明可建在 `systems/` |

个人项目、笔记和技能直接放在相应用途的目录。只留本机的资料放在 Git 忽略的 `.local/`。要由 Agent 按范围盘点项目，可使用[初始化提示词](docs/setup-home-repo.md)。

第一次试用可以只打开上表的经验工作流，里面的练习不依赖项目配置。需要接手自己的任务时在任务索引登记原工作项，第一次写个人笔记时建 `wiki/README.md`。收到 ZIP 后可以解压到新目录直接试读。准备使用 `home-init` 或开始记录 Git 版本时，先在解压后的仓根运行 `git init`，用 `git rev-parse --show-toplevel` 核对输出为该目录。

从 `template` 克隆后，首次推送个人资料前按[个人副本说明](docs/home-repo.md#将个人副本同步到自己的仓库)设置目的仓。升级时按[升级个人副本](docs/home-repo.md#升级个人副本)选择合入整版或逐项采用。用过旧目录布局的副本，按[迁移说明](docs/home-repo.md#旧布局迁移)从新入口找回一条自己原来用过的记录。
