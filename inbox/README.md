# 会话随手记

没有任务归属时，第一次有事要记就新建一份 Markdown。本会话后续续写同一文件。同一天、同一主题的独立会话也各用一份。可以从仓库根运行下面的命令创建唯一文件，把「主题」换成便于回忆的词。

```sh
python3 -c "from tempfile import mkstemp; print(mkstemp(dir='inbox', prefix='主题-', suffix='.md')[1])"
```

私密观察放在 `.local/`。收尾时可以补一个任务链接，保留原始事实。
