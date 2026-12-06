# 项目表与解析器用法

首次登记时，将[空白项目表](projects.example.md)复制为仓根的 `repos/README.md`，第一条数据填已确认的项目。已有索引时在原表追加。`~` 指执行机器的用户主目录，连接信息留在本机。

例如，某个普通目录可以这样登记。请换成自己的项目 ID、机器和目录。

```text
| example-app | default | workstation | ~/src/example-app | directory | — |
```

类型为 `git` 时，工作目录须为 Git 工作树根目录；类型为 `directory` 时，表示普通目录。

## 查询路由和解析路径

将下面的 `my-project` 换成刚登记的项目 ID。`--route` 只读取索引，以制表符分隔输出机器和路径。核对两项与登记行一致。

```sh
python3 repos/resolve.py my-project --route
```

不带 `--route` 时，会展开 `~`、检查目录是否存在，并在类型为 `git` 时检查工作树根目录：

```sh
python3 repos/resolve.py my-project
```

可用 `--target NAME` 指定已登记的目标，省略该参数时采用项目表中该项目的第一条。机器私有路径覆盖使用 `.local/project-paths.json`，只调整已登记目标的本机路径。若多处用不同大小写登记同一项目的覆盖，同一目标的路径应一致。只有新位置文件不存在时才读取兼容路径 `local/project-paths.json`。[覆盖文件示例](project-paths.example.json)

对已登记来源的 Git 工作树，可在执行机加 `--verify-source` 核对本地远端配置。[合成示例及核验范围](../engineering.md)
