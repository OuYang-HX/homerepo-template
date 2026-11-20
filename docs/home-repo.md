# Home Repo 说明

在仓库根启动 Agent，按[首页](../README.md)上的用途进入对应目录。新笔记写到 `wiki/`，项目位置写到 `repos/README.md`，自己的技能以独立名称放在 `skills/<名称>/SKILL.md`。模板分支维护通用文件。个人约定可写入 `rules/preferences.md`，私密资料留在 Git 忽略的 `.local/`。

## 旧布局迁移

模板拉取会把已分发的文件移到新位置。上一版已经写在 `wiki/`、`repos/`、`inbox/` 的资料原位使用。若自己还在 `personal/` 写过文件，升级后交给 Agent 一次性整理：

> 将我原来在 personal 下的技能、任务、研究和系统说明移到根目录同名用途目录。把 personal/AGENTS.md 中的个人约定放进 rules/preferences.md。保留本机忽略状态，修正受影响的链接与命令。遇到同名文件先比较，保留双方内容，验证后再提交。

旧版 `shared/` 中若有自己改写的通用文件，拉取时保留自己的提交，按对应的新路径合并。
