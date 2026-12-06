# 工程项目的执行位置与来源

按[项目表说明](examples/README.md)登记项目。从协调端运行 `python3 repos/resolve.py my-project --route` 得到执行机器和目录。在该机器用同一项目 ID、同一目标运行 `python3 repos/resolve.py my-project --verify-source`。成功时输出工作树根的绝对路径。

例如，合成项目登记为 `https://git.example.invalid/team/sample.git`，个人副本的 `origin` 指向自己的 fork，`upstream` 配有 `git@git.example.invalid:team/sample.git`，核验即可通过。若两个远端都指向其他项目，先检查登记行和本地远端，再决定是否更正。

该检查离线比较登记地址与本地 `origin` 或 `upstream` 的首个 fetch URL。实际访问权限、远端可用性或提交版本需要另外的证据。普通目录用默认解析检查路径；同一项目有多个目标时用 `--target` 指定。进入工作树后阅读适用的项目指引。
