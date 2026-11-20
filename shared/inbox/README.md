# 无任务归属的随手记

第一次有事要记时，由当前会话在 `personal/inbox/` 新建一份 Markdown。文件名用简短主题加随机后缀，正文直接写发生了什么。即使在同一个工作目录讨论同一主题，每个会话也各用一份。记住自己的文件路径，同一会话跨天继续追加。

例如在 Home Repo 根目录执行下面的命令，会独占创建一个文件并返回路径。把「知识检索」换成本次主题即可。

```sh
mkdir -p personal/inbox
python3 -c "from tempfile import mkstemp; print(mkstemp(dir='personal/inbox', prefix='知识检索-', suffix='.md')[1])"
```

私密记录用同样的方式写到本机的 `.local/inbox/sessions/`，首次使用时创建目录。已有明确任务时按[任务规则](../rules/learning.md)记录。

复盘时直接浏览 `personal/inbox/` 的会话文件，或按关键词搜索正文。会话结束后再整理归属，保留原始事实和去向。本页仅说明用法。
