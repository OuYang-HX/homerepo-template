# Home Repo

从仓库根目录启动 Agent。模板维护通用方法，每个人在自己的仓库积累项目资料和经验。

| 目录 | 放什么 |
| --- | --- |
| [shared/](shared/) | 通用[规则](shared/rules/README.md)、[技能](shared/skills/README.md)、[工作流](shared/workflows/code-review.md)和[研究依据](shared/research/README.md)，随模板更新。 |
| `personal/` | 自己的项目表、技能、Wiki、任务、随手记和环境说明。按需建目录，可提交到自己的仓库。 |
| `.local/` | 仅留在本机的路径覆盖、凭据和私密记录，Git 忽略。 |

首次使用可按[项目索引示例](shared/repos/README.md)登记工作目录。需要配置 Git 时使用[手动初始化](shared/agent-config/README.md)。

从 `template` 分支克隆的副本用 `git pull --rebase` 更新。若已将模板仓设为 `upstream`，用 `git pull --rebase upstream template`。旧版曾直接改过模板文件的，可在新目录克隆，将自己的内容复制到 `personal/`，核对完成前保留旧目录。
