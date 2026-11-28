# Home Repo 说明

在仓库根启动 Agent，按[首页](../README.md)上的用途进入对应目录。新笔记写到 `wiki/`，项目位置写到 `repos/README.md`，自己的技能以独立名称放在 `skills/<名称>/SKILL.md`。模板分支维护通用文件。个人约定可写入 `rules/preferences.md`，私密资料留在 Git 忽略的 `.local/`。

新副本第一次登记项目时用[项目表说明](../repos/examples/README.md)。要让 Agent 在指定范围内盘点项目，用[初始化提示词](setup-home-repo.md)。第一次写知识笔记时按[知识笔记约定](../rules/knowledge-notes.md)创建 `wiki/README.md`，从索引链接到原文。

## 将个人副本同步到自己的仓库

直接克隆 `template` 后，本地 `template` 分支跟踪分发仓的 `origin/template`。在常规 Git 配置下，普通 `git push` 也会指向它。若要把个人资料同步到自己的空仓库，可在首次推送前，在新克隆的根目录运行以下命令，将最后一条中的地址换成自己的仓库地址。

```sh
git remote rename origin upstream
git branch -m main
git branch --unset-upstream
git remote add origin <自己的空仓库地址>
```

用 `git remote -v` 核对 `origin` 的推送地址，再用 `git push --dry-run origin main` 预览。准备发布到自己的仓库时执行 `git push -u origin main`，以后普通拉取和推送跟随个人仓。已有个人仓和远端配置的使用者按自己的远端名核对即可。

## 升级个人副本

从模板克隆且想合入整版更新时，先备份个人提交，在干净的个人分支上用 `git rev-parse HEAD` 记下当前版本。以下命令中的 `upstream` 是分发仓的远端名，直接克隆后未改名时用 `origin`。抓取成功且双方有共同祖先时才合并，原有个人提交保留在当前分支历史中。

```sh
git fetch upstream refs/heads/template &&
  git merge-base HEAD FETCH_HEAD &&
  git merge --no-edit FETCH_HEAD
```

遇到冲突可用 `git merge --abort` 回到合并前。合并后用 `git merge-base --is-ancestor <升级前的个人提交> HEAD` 核对退出码为 0，再打开一条原有记录。只想采用个别改动时，在抓取后用 `git diff <上次采用的模板提交> FETCH_HEAD -- <文件路径>` 查看并选用需要的变更。

从 ZIP 自建首个提交，或换用没有共同祖先的分发仓时，沿用个人分支逐项升级。将上次采用和本次收到的两份原版分别放在新目录中，把两条目录路径赋给 `old_dir` 和 `new_dir`，用 `git diff --no-index -- "$old_dir" "$new_dir"` 查看新增、修改和删除。只收单文件时，两项填对应的原版文件路径即可。有差异时退出码为 1。对照自己的改动合入选中的内容，核对原有记录，记下新模板版本。使用 Git 管理个人副本时，在原分支上提交这次更新。

## 旧布局迁移

升级前保留旧副本，从实际使用过的入口选一项作对照，例如项目 ID、Wiki 笔记、旧收件箱档案中的原文检索词。Git 更新会移动模板跟踪的文件。旧版使用者自行建在 `personal/` 下的目录仍在原处。

1. 按旧副本的实际位置整理。已在根目录的个人资料原位核对。曾使用 `personal/repos/`、`personal/wiki/`、`personal/inbox/` 的副本，将自有项目表、知识索引及笔记、共享会话及其 `archive/` 对应到根目录的 `repos/`、`wiki/`、`inbox/`，保留文件名和相对层级。旧版自有的技能、任务、研究与系统说明同样归入各自目录，`personal/AGENTS.md` 中的个人约定归入 `rules/preferences.md`。
2. 逐文件比较后合并，索引保留两边的有效条目，修正相对链接及旧解析器调用。同名月包先各留一份，按[收件箱说明](../inbox/README.md)核对成员。旧版忽略的资料在新位置也应受保护，例如 `personal/wiki/archive/` 对应 `wiki/archive/`，可用 `git check-ignore --no-index -- <新路径>` 核对。若最早版本直接改过随模板分发的索引，也从升级前的副本核对自己的条目是否仍在生效路径。
3. 从仓根用 `python3 repos/resolve.py <旧项目 ID> --route` 核对原机器和路径，从 `wiki/README.md` 打开旧笔记。用过收件箱的，再用 `python3 inbox/maintain.py report` 查顶层共享会话，用 `python3 inbox/compact.py --verify-all` 核对预期的历史月包数，并用 `python3 inbox/search_archive.py '<旧档案原文词>'` 找回已知记录。确认各入口能找到旧资料后再收起旧副本。

旧版 `shared/` 中若有自己改写的通用文件，拉取时保留自己的提交，按对应的新路径合并。
