# 个人 Home Repo 模板

用一个 Git 仓库保存你跨项目共用的规约、项目位置和知识。从这里启动 Agent，实际开发在各项目自己的工作树里进行。

## 第一次使用

1. 将模板 ZIP 解压到你选的目录，在目录内运行 `git init -b main`。如果拿到的是 Git 分支，用 `git clone --single-branch --no-tags --branch template <模板仓库地址> my-home-repo`，然后进入 `my-home-repo`。要独立维护这份克隆，可运行 `git remote remove origin` 和 `git branch -m main`，再添加自己的远端。
2. 打开[项目索引](repos/README.md)，把示例换成你自己的第一个项目，填好设备简称和相对该设备用户主目录的工作树路径。以后按这一行直接定位。
3. 打开 [AGENTS.md](AGENTS.md)，把常驻约定改成你的习惯。从仓库根目录启动日常会话即可。如果想沿用模板的 Git 用户配置，可以单独运行[首次配置引导](agent-config/README.md)。
4. 将定制后的文件一起提交到自己的仓库。只想先试某个方法时，也可以直接取用该目录。

## 目录

| 位置 | 什么时候使用 |
| --- | --- |
| [repos/](repos/README.md) | 找项目所在设备、目录和工作树 |
| [rules/](rules/README.md) · [workflows/](workflows/README.md) | 按操作查规则或可重复的步骤 |
| [skills/](skills/README.md) · [agent-config/](agent-config/README.md) | 维护通用技能、手动初始化用户配置 |
| [tasks/](tasks/README.md) · [inbox/](inbox/README.md) | 跨会话接续任务、随手记下问题和纠正 |
| [wiki/](wiki/README.md) · [研究记录](research/README.md) | 找可复用的经验、案例和设计依据 |
| [docs/](docs/README.md) · [systems/](systems/README.md) | 理解协作方式，保存可公开的环境恢复模板 |
| `.local/` | 需要时在本机创建，保存私有路径覆盖、部署记录和原始日志。换机时单独恢复。 |

可以自由删减目录和规约。增加资料时，先放到已有主题；只有常用入口才需要加到首页。
