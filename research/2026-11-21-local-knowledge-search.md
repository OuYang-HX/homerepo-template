---
tags:
  - 知识检索
aliases:
  - 本地笔记搜索选型
---

# 约 1 GB 常驻预算下，如何检索中文 Home Repo

2026-11-21。目标是让已有 Agent 用一句话找到值得读的 Markdown 段落，减少反复换词和大段工具输出。约束为本地检索、无需另购云模型、允许约 1 GB 常驻内存。本仓当前用 Wiki 索引、标签、链接和文本搜索。以下是候选工具调研，QMD 尚未接入；数据取自上游文档和模型清单。

## 首选 QMD，以 CLI 调用

QMD v2.9.0 可把指定 Markdown 目录建成集合。已知项目名、错误码、规则名时用词法检索；只有现象、记不清原文用词时，用中文向量查询。QMD 作者推荐中文语料使用 Qwen3-Embedding-0.6B，可通过 `QMD_EMBED_MODEL` 选择。模型与索引在本机，生成答案的工作仍由当前 Agent 完成。[QMD 版本及用法](https://github.com/tobi/qmd/blob/v2.9.0/README.md) · [Qwen 模型](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/tree/main)

内存要区分三件事。按需运行 CLI、退出后无需保留检索进程，代价是下一次向量查询有冷启动。多语种 Q8 权重文件为 639,150,592 字节，约 610 MiB；推理缓冲、运行库和索引页另占空间。上游未给出这套中文配置完整进程的 RSS，约 1 GB 是常驻预算，不能据此承诺工作峰值。默认完整查询还可加载约 1.1 GB 的查询扩展权重和约 640 MB 的重排权重。如果选择轻量用法，明确传入结构化查询并带 `--no-rerank`；普通自由文本 `query` 和 `vsearch` 仍可能调用查询扩展。[QMD 模型与检索模式](https://github.com/tobi/qmd/blob/v2.9.0/README.md#models)

以下示例假定已建好名为 `knowledge` 的集合并生成本地向量。Agent 按当前问题选择其中一条即可：

```sh
qmd search '工作树' -c knowledge --json -n 3
qmd query 'vec: 以前为什么让子任务少看一些可选流程？' --no-rerank -c knowledge --json -n 3
```

若要接入，优先纳入已审阅的 Wiki 和 research 资料。按明确的目录或文件清单建索引，排除 `.local/`、凭据、原始任务记录和客户端运行状态。查询先回三条路径、分数与短片段，Agent 再打开最相关的小节。当前规则仍按根指引直接读取。Git 拉取、改名或删除文档后，按变更更新词法与向量索引；索引可在新电脑上从原文重建。[QMD 集合与索引维护](https://github.com/tobi/qmd/blob/v2.9.0/README.md)

本仓笔记只维护一份顶层 `tags`。QMD v2.9.0 的精确过滤读取 `qmd.metadata`；需要过滤时可先按标签列候选，或在建索引时映射字段。Obsidian 的反向链接用于导航，不能据此推断 QMD 会按引用数提高排名。[Obsidian 标签](https://help.obsidian.md/tags) · [QMD 元数据过滤](https://github.com/tobi/qmd/blob/v2.9.0/README.md#metadata-filtering)

## 其他可选工具

| 工具 | 有哪些实据 | 对本仓的取舍 |
| --- | --- | --- |
| Recoll | 基于 Xapian，默认以 n-gram 索引中文，可定期增量建索引，用命令行查询片段。无需模型或常驻查询服务。[特性](https://recoll.org/pages/features.html) · [使用手册](https://recoll.org/usermanual/usermanual.html) | 文件名、产品名、错误信息很多时合适。不同表述没有共同词时，仍可能漏掉。 |
| sqmd | 支持 CLI、REST、MCP，可返回路径、标题层级、行号和短片段。作者对默认模型报告约 400 MB 空闲占用；换多语模型还涉及向量维度和重建索引。[源码与性能说明](https://github.com/itkoren/sqmd/blob/c2b56983d2c85916f0330539e17cd18f9997d23c/README.md#performance) | 如果多台机器一定要共享常开服务，可列为备选。400 MB 属于作者的默认配置，不能外推到中文模型、建库或并发查询。 |

词法和向量各有优势。MTEB 的公开示例中，NanoSciFact 上 BM25、向量及两者排名融合的 nDCG@10 分别为 0.710、0.725、0.754；NanoNFCorpus 上分别为 0.325、0.288、0.329。后者单用向量还落后于关键词。这些是其他数据集上的排名质量，不能换算成中文 Home Repo 的耗时或 token 节省比例。[MTEB 混合检索数据](https://docs.mteb.org/get_started/advanced_usage/hybrid_model/)
