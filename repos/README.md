# 项目索引

按项目 ID 查找机器和工作目录。表格是解析器唯一的数据源。将明显虚构的示例替换为自己的项目；私有路径和连接信息放在被 Git 忽略的本机覆盖文件中。

| 项目 ID | 目标 | 执行机器 | 工作目录 | 类型 | 仓库来源 |
| --- | --- | --- | --- | --- | --- |
| example-app | default | workstation | ~/src/example-app | directory | — |

`example-app`、`workstation` 和 `~/src/example-app` 均为虚构示例。类型为 `git` 时，工作目录须为 Git 工作树根目录；类型为 `directory` 时，表示普通目录。

## 查询路由和解析路径

`--route` 只读取索引，以制表符分隔输出机器和路径，不检查本机目录：

```sh
python3 repos/resolve.py example-app --route
```

不带 `--route` 时，会展开 `~`、检查目录是否存在，并在类型为 `git` 时检查工作树根目录：

```sh
python3 repos/resolve.py example-app
```

可用 `--target NAME` 指定目标；未指定时采用该项目表格中的第一条。机器私有覆盖使用 `.local/project-paths.json`，格式见[示例文件](project-paths.example.json)。只有新位置文件不存在时才读取兼容路径 `local/project-paths.json`。
