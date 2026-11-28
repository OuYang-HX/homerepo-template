# 新增可复用知识

Wiki、复盘和研究笔记用现象或问题作标题，首段写结论和适用条件。使用已有主题标签，通常一至三个。常用别称可放进 `aliases`。

```yaml
---
tags:
  - 知识检索
aliases:
  - 本地笔记搜索选型
---
```

在用到依据、案例或更正的句子里，用 Markdown 相对路径链接原文或小节。Obsidian 自动显示反向链接。把新主题按问题登记到 `wiki/README.md`；首次写入时创建这份索引；个人复盘索引维护在 `wiki/reviews/README.md`。个人知识写入 `wiki/` 或 `research/`。[内部链接](https://help.obsidian.md/links) · [反向链接](https://help.obsidian.md/plugins/backlinks)

会指挥后续操作的结论，注明适用范围、哪一天生效、哪一份原始回执能证明它。事后补录时另记补录日期。同一回执的转述只算一个来源。结论被替代时在原入口连到替代依据，旧记录保留当时的解释。例如“新版入口 B 自 4 月 8 日生效，依据 E2。4 月 12 日补录的 E1 记录 4 月 3 日使用 A”。只掌握历史材料时把当前状态留作待核。

按问题查找时同时考虑 `wiki/` 和 `research/`。两处都已建立时，用 `rg -l -F '关键词或别名' wiki/ research/` 搜当前工作区。刚克隆且没有个人 Wiki 时，先查已有的 `research/`。在 Git 仓也可用 `git grep -lF -e '关键词或别名' -- wiki/ research/` 只查已跟踪的文件。
