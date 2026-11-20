# 技能目录 (Skills)

本项目遵循标准的 Agent Skills 目录规范，每个技能为一个独立子目录，包含 `SKILL.md` 及所需的细则库（`references/`）和脚本（`scripts/`）。

自有技能在此维护一份，克隆后直接读取所选目录的 `SKILL.md`。主会话按工作阶段选取需要的技能，派工方式见 [子会话交接](../docs/super-agent.md#派工)。第三方插件及其技能按原来源管理。

## 技能列表

| 技能名称 | 说明 | 路径 |
| :--- | :--- | :--- |
| **`git-worktree-flow`** | Git 纯 Worktree 并行开发与 fork 同步入口（路由各原子技能） | [`git-worktree-flow/`](git-worktree-flow/SKILL.md) |
| **`gwf-init`** | 一键初始化/迁移裸仓与纯 Worktree 拓扑 | [`gwf-init/`](gwf-init/SKILL.md) |
| **`gwf-new`** | 一键开新需求分支与工作树 | [`gwf-new/`](gwf-new/SKILL.md) |
| **`gwf-scan`** | 一键扫描工作树状态、落后提交与潜在冲突 | [`gwf-scan/`](gwf-scan/SKILL.md) |
| **`gwf-sync`** | 一键同步上游最新代码与智能备份/变基 | [`gwf-sync/`](gwf-sync/SKILL.md) |
| **`gwf-archive`** | 一键合入主干并安全归档工作树 | [`gwf-archive/`](gwf-archive/SKILL.md) |
| **`gwf-release`** | 一键版本策略、打包、交付与装机发布 | [`gwf-release/`](gwf-release/SKILL.md) |
| **`git-commit-reorg`** | Git 提交历史重排与整理技能（双备份+树等价验证） | [`git-commit-reorg/`](git-commit-reorg/SKILL.md) |
| **`agent-skill-workflow-dev`** | Agent / Skill / Workflow 开发规范与质量自查 | [`agent-skill-workflow-dev/`](agent-skill-workflow-dev/SKILL.md) |
| **`obscura`** | 网页加载、CDP 自动化与浏览器验收 | [`obscura/`](obscura/SKILL.md) |

在目标工作树可以直接运行仓内的 [gwf 命令](git-worktree-flow/scripts/gwf.py)，例如 `python3 /path/to/skills/git-worktree-flow/scripts/gwf.py status`。

## 规范说明

- 每个技能目录自包含完整的 `SKILL.md`，符合通用 Agent 技能规范。
- 禁止在本目录使用符号链接；所有细则与依赖均为实体文件以保障跨设备分发一致性。
- 启动时选择当前阶段所需技能。客户端自行发现的其他技能是否可见，取决于其运行时和启动方式。
