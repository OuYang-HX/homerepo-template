# 项目索引

首次使用时，运行 `mkdir -p personal/repos`，将仅含表格的 [projects.example.md](projects.example.md) 复制为 `personal/repos/README.md`，再登记自己的项目。示例绝不是已登记项目。`~` 指执行机器的用户主目录，连接信息留在本机。

类型为 `git` 时，工作目录须为 Git 工作树根目录；类型为 `directory` 时，表示普通目录。

## 查询路由和解析路径

`--route` 只读取索引，以制表符分隔输出机器和路径，不检查本机目录：

```sh
python3 shared/repos/resolve.py my-project --route
```

不带 `--route` 时，会展开 `~`、检查目录是否存在，并在类型为 `git` 时检查工作树根目录：

```sh
python3 shared/repos/resolve.py my-project
```

可用 `--target NAME` 指定目标；未指定时采用该项目表格中的第一条。机器私有覆盖使用 `.local/project-paths.json`，格式见[示例文件](project-paths.example.json)。只有新位置文件不存在时才读取兼容路径 `local/project-paths.json`。解析器只读根目录 `personal/repos/README.md`。
