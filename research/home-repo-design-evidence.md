---
tags:
  - 跨仓协作
  - 项目导航
aliases:
  - Super Agent 工作目录设计
---

# Home Repo 与 Super Agent 的设计依据

## 谁的做法，解决了什么问题

Home Repo 的目录设计借鉴了 Matt Pocock 的跨仓工作方式，派工和任务接续参考 DeepSeek 的公开原型。[Pocock 原文](https://www.aihero.dev/the-home-repo-pattern) · [DeepSeek 原型](https://github.com/deepseek-ai/dsh-superagent-prototype)

| Pocock 实际怎么做 | 对本仓有什么用 |
| --- | --- |
| 在 Home Repo 启动会话。指针写项目用途、通常位置、缺失时从哪克隆，必要时提示先读项目指引。他举了自己的 skills 仓和 Sandcastle 仓。仓库多时按业务领域分导航页。 | 保留已有领域导航。人的入口写“什么问题去哪里”，工作会话从项目 ID 和目标工作树解析绝对路径。换机时只覆盖位置有差异的项目。[原文的导航示例](https://www.aihero.dev/the-home-repo-pattern#navigation-pointers) · [本仓项目索引](../repos/examples/README.md) |
| 迁移前分辨共享、重复、项目专属和外部已安装资料。共享技能保留一份完整源码，项目代码、构建命令和 issue 继续归项目。不同客户端可用一行指向主指引。 | 自有技能以仓内版本为准，客户端配置按具体入口保留。清理安装工具前逐项区分“分发副本”和“仍有调用者的工具”。公开范式没有要求每个客户端都安装全量技能。[原文的迁移步骤与 FAQ](https://www.aihero.dev/the-home-repo-pattern) |
| 在公开技能库中，`ask-matt` 帮人选择路线。`implement` 在约定的环节调用 `tdd`，完成后调用 `code-review`。编写指引时，一条链接还应说明在什么情况下打开它。 | 复用“阶段 → 触发条件 → 下一份资料”。先把一个高频流程写清，再决定是否值得单设 `workflows/`。只写“详见技能库”仍把选路留给了每个执行者。[路线入口](https://github.com/mattpocock/skills/blob/abeeaf95660ba9e8b7c753eb38f441ca707a8823/skills/engineering/ask-matt/SKILL.md) · [实现流程](https://github.com/mattpocock/skills/blob/abeeaf95660ba9e8b7c753eb38f441ca707a8823/skills/engineering/implement/SKILL.md) · [指针写法](https://github.com/mattpocock/skills/blob/abeeaf95660ba9e8b7c753eb38f441ca707a8823/skills/productivity/writing-for-agents/SKILL.md) |
| `research` 要求回到一手材料、逐项引用并在仓库留一份 Markdown。`retro` 由用户触发，回看会话证据，寻找导航、工具、检查或规则可以改进之处。 | 调研和复盘各有产物。若执行者总进错工作树，先查项目入口或解析器；若用户纠正只适用于一个项目，回写项目指引。两者都可避免全局规则持续膨胀。[调研技能](https://github.com/mattpocock/skills/blob/abeeaf95660ba9e8b7c753eb38f441ca707a8823/skills/engineering/research/SKILL.md) · [复盘技能](https://github.com/mattpocock/skills/blob/abeeaf95660ba9e8b7c753eb38f441ca707a8823/skills/engineering/retro/SKILL.md) |

## 哪些判断有独立证据

**1. 根指引应当帮 Agent 找到下一步。** OpenAI 团队在自己的代码库中把根指引缩成地图，把细节放到可单独维护的资料中。两组实验给出了值得保留的分歧。Gloaguen 等人比较生成或手写上下文与无上下文条件，整体未见任务成功率普遍提升，平均推理成本增加超过 20%。Lulla 等人在 10 个仓库、124 个 PR 上比较有无 AGENTS.md，观察到有文件时运行时间中位数低 28.64%。前者关注解决率和成本，后者关注用时，任务与指引也不同。因此本仓宜保留项目特有且难以推断的信息，按实际漏读和绕路调整入口。研究无法给出一个最佳行数。[OpenAI 工程实践](https://openai.com/index/harness-engineering/) · [Gloaguen 等，v3](https://arxiv.org/abs/2602.11988v3) · [Lulla 等，v2](https://arxiv.org/abs/2601.20404v2)

**2. 技能太多确实会影响选择，但在本仓值得过滤多少，要看任务。** Liu 等人固定 82 个任务、相关技能和验收器，向三个模型的可见清单添加无关技能。下表是论文附录 D 的聚合结果。召回率衡量执行者实际加载了多少应使用的技能，Pass@3 衡量三次尝试中至少成功一次。[实验与附录 D](https://arxiv.org/html/2610.18522v1)

| 新增无关技能 | 实际加载的相关技能召回率 | Pass@3 |
| ---: | ---: | ---: |
| 0 | 73.6% | 51.6% |
| 10 | 68.2% | 54.3% |
| 100 | 53.3% | 49.4% |
| 1,000 | 27.4% | 38.6% |

同一批任务、同样 1,000 个干扰项，先用模型替执行者选出少量候选，Pass@3 回到 51.6%，相关技能召回率回到 62.0%。该规模下单独预选的中位开销为 19 秒。对我们的启发是把选路时间也计入交付耗时，短任务可以直接点名已知技能或使用空清单。[预选结果与延迟，附录 D、J](https://arxiv.org/html/2610.18522v1)

在 1,000 个干扰项的十任务诊断子集中，保留目录项数量与近似文本长度，用占位内容遮蔽干扰项的元数据，相关技能召回率从 18.6% 恢复到 63.9%。目录里写了什么会影响执行者的选择。另一组 Databricks 实验包含 2,545 条执行轨迹，预选了 38 个已知能从技能获益的任务与模型组合。与仅提供已知有效技能相比，202 个技能的目录使通过率低了 21 个百分点（95% 区间为 15 至 27），其中归于技能选择的估计为 14 个百分点（6 至 26）。两项研究都用到 SkillsBench，未覆盖本仓任务分布。上表中加 10 个技能后 Pass@3 还有上升，给每个任务预设固定上限缺少依据。[干扰项遮蔽实验，表 7](https://arxiv.org/html/2610.18522v1) · [Databricks 实验，§4](https://arxiv.org/html/2605.24050v2#S4)

**3. 任务可以指定技能，实际可见目录要在启动端核对。** Agent Skills 规范把名称与描述、技能正文、附属资源分阶段加载。Pocock 还区分用户发起的流程和模型可自行发现的技能。这些是不同的控制。把两个文件名写入任务书，只说明希望子 Agent 使用它们。要验证筛选生效，应查看子会话启动时呈现的技能清单，并区分父会话已带入的描述、执行中实际读取的技能和文件系统权限。[Agent Skills 规范](https://agentskills.io/specification#progressive-disclosure) · [Pocock 的技能调用约定](https://github.com/mattpocock/skills/blob/abeeaf95660ba9e8b7c753eb38f441ca707a8823/skills/productivity/writing-for-agents/SKILL-MECHANICS.md)

**4. 委派的自然单位是有结果可验的工作。** DeepSeek 的公开原型面向单个 GitHub 仓，工作项有独立会话和目录，主会话负责路由，执行者有明确回报状态。Anthropic 的多 Agent 研究系统也发现，含糊的分工会造成重复检索；他们在派工时写清目标、范围、工具来源和输出。他们观察到收益集中在可以独立并行探索的任务。本仓可借用这种交接方式，让主会话在 Home Repo 定位项目，执行者在目标工作树完成任务并返回证据。跨仓路径解析属于我们的扩展，独立会话的调度收益仍取决于交接成本。[DeepSeek 原型及适用范围](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/8c32a9dc5d72c033816c6a8110b37f40cf94fba4/README.md) · [执行模型](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/8c32a9dc5d72c033816c6a8110b37f40cf94fba4/docs/003-execution.md) · [Anthropic 工程报告](https://www.anthropic.com/engineering/built-multi-agent-research-system)

**5. 当场记录和事后归纳值得分开。** GTD 把捕获放在澄清与组织之前。Google SRE 在事件处理中维护持续更新的现场文档，事后另写影响、原因与改进行动。两者支持降低记录门槛。借用到本仓，已有任务就即时追加一句事实，没有归属就写入 inbox，日期放在条目里。任务笔记可以跨天、跨目录，私密内容进本机忽略区。任务归档是否优于按天归档，是结合用户使用方式提出的设计选择，仍需从真实记录的漏记和可找回性判断。[GTD 五步法](https://gettingthingsdone.com/what-is-gtd/) · [Google SRE 现场记录](https://sre.google/sre-book/managing-incidents/) · [Google SRE 事后复盘](https://sre.google/sre-book/postmortem-culture/)
