#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gwf - Git Worktree Flow CLI

跨平台（Windows / macOS / Linux）零第三方依赖的纯 Worktree 工作流引擎。

目录形态：
    my-project/
    ├── .git/        # 完整 Git 数据库
    ├── main/        # 主干工作树
    └── feat-xxx/    # 特性工作树（每个带 worktree.md）

命令：
    gwf init <url> [dir] [--fork URL]   初始化纯 worktree 拓扑仓库
    gwf migrate [--force]               扁平仓库就地整改为纯 worktree 拓扑
    gwf new <name> [desc]               开新需求：建 worktree + 生成 worktree.md
    gwf status                          所有工作树状态总览
    gwf scan                            并行分支冲突/重叠预警
    gwf sync [目标...] [--all]          一键同步上游官方代码（含审计与裁决提示）
    gwf archive <folder> [--merge]      合入主干并归档清理
    gwf config [init]                   查看/自动探测项目配置 (.gwf.json)
    gwf doctor                          环境体检（多机器接入时先跑这个）
"""

import argparse
import filecmp
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

CONFIG_FILE = ".gwf.json"
DOC_FILE = "worktree.md"
VERSION = "2.3.0"


# ---------------------------------------------------------------- 基础工具

def say(msg=""):
    print(f"[gwf] {msg}")


def warn(msg):
    print(f"[gwf] 警告: {msg}")


def die(msg, code=1):
    print(f"[gwf] 错误: {msg}", file=sys.stderr)
    sys.exit(code)


def run(args, cwd=None, check=False):
    """执行 git 命令，返回 {code, out, err}。不抛异常，便于按返回码裁决。"""
    try:
        p = subprocess.Popen(
            ["git"] + args,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
        out, err = p.communicate()
        res = {
            "code": p.returncode,
            "out": out.decode("utf-8", "replace").strip(),
            "err": err.decode("utf-8", "replace").strip(),
        }
    except FileNotFoundError:
        die("系统中未找到 git，请先安装 Git 并确保其在 PATH 中")
    if check and res["code"] != 0:
        die("命令失败: git %s\n%s" % (" ".join(args), res["err"] or res["out"]))
    return res


def git_ok(args, cwd=None):
    return run(args, cwd=cwd)["code"] == 0


def shortstat(stat_line):
    """解析 '3 files changed, 12 insertions(+), 4 deletions(-)' 为 (files, lines)。"""
    if not stat_line:
        return (0, 0)
    files = 0
    lines = 0
    m = re.search(r"(\d+) files? changed", stat_line)
    if m:
        files = int(m.group(1))
    for m in re.finditer(r"(\d+) (?:insertions?|deletions?)", stat_line):
        lines += int(m.group(1))
    return (files, lines)


def diff_size(cwd, base, ref="HEAD"):
    res = run(["diff", "--shortstat", "%s..%s" % (base, ref)], cwd=cwd)
    return shortstat(res["out"])


def split_status(cwd):
    """把工作树状态拆成 (已跟踪改动, 未跟踪文件)。构建产物等未跟踪文件不应阻塞流程。"""
    lines = [l for l in run(["status", "--porcelain"], cwd=cwd).get("out", "").splitlines() if l.strip()]
    tracked = [l for l in lines if not l.startswith("??")]
    untracked = [l for l in lines if l.startswith("??")]
    return tracked, untracked


# ---------------------------------------------------------------- 仓库与配置

def git_common_dir():
    res = run(["rev-parse", "--path-format=absolute", "--git-common-dir"])
    if res["code"] == 0 and res["out"]:
        return Path(res["out"]).resolve()
    res = run(["rev-parse", "--git-common-dir"])
    if res["code"] != 0:
        die("当前目录不在任何 Git 仓库内")
    p = Path(res["out"])
    return p.resolve() if p.is_absolute() else (Path.cwd() / p).resolve()


def project_root():
    """纯 worktree 架构下的容器根目录（.git 的父目录）。"""
    common = git_common_dir()
    return common.parent if common.name == ".git" else common


def list_worktrees(cwd=None):
    res = run(["worktree", "list", "--porcelain"], cwd=cwd)
    if res["code"] != 0:
        die("无法读取 worktree 列表（确认当前目录在 Git 仓库内）")
    blocks = []
    cur = {}
    for line in res["out"].splitlines():
        if not line.strip():
            if cur:
                blocks.append(cur)
                cur = {}
            continue
        key, _, val = line.partition(" ")
        cur[key] = val if val else True
    if cur:
        blocks.append(cur)
    items = []
    root = project_root()
    root_is_bare = None
    for b in blocks:
        if b.get("bare"):
            continue
        wt_path = Path(b.get("worktree")).resolve()
        if wt_path == root and (root / ".git").is_dir():
            # 仅当根目录为 bare 模式时才跳过（避免普通克隆工作区被误跳过）
            if root_is_bare is None:
                root_is_bare = run(["config", "--get", "core.bare"], cwd=root).get("out", "") == "true"
            if root_is_bare:
                continue
        ref = b.get("branch", "")
        items.append({
            "path": Path(b.get("worktree")).resolve(),
            "branch": ref.replace("refs/heads/", "") if ref else "",
            "head": b.get("HEAD", ""),
            "detached": bool(b.get("detached")),
        })
    return items


def load_config(root):
    p = Path(root) / CONFIG_FILE
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        warn("%s 解析失败(%s)" % (p, e))
        return None


def save_config(root, cfg):
    p = Path(root) / CONFIG_FILE
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # 让 .gwf.json 永远不进 git（扁平布局下它就在工作区里，必须本地忽略）
    common = run(["rev-parse", "--git-common-dir"], cwd=root).get("out", "")
    if common:
        gitdir = Path(root) / common if not Path(common).is_absolute() else Path(common)
        exclude = Path(gitdir) / "info" / "exclude"
        try:
            content = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
            if CONFIG_FILE not in content.splitlines():
                exclude.parent.mkdir(parents=True, exist_ok=True)
                with open(exclude, "a", encoding="utf-8") as f:
                    if content and not content.endswith("\n"):
                        f.write("\n")
                    f.write("\n# gwf 项目事实配置（本地）\n" + CONFIG_FILE + "\n")
        except OSError:
            pass
    return p


ECOSYSTEM_RULES = [
    ("rust", ["Cargo.toml"], ["Cargo.lock"],
     "cargo check", "cargo test", "cargo clippy -- -D warnings", "cargo build"),
    ("go", ["go.mod"], ["go.sum"],
     "go vet ./...", "go test ./...", "gofmt -l .", "go build ./..."),
    ("maven", ["pom.xml"], [],
     "mvn -q -DskipTests compile", "mvn -q test", "", "mvn -q -DskipTests package"),
    ("gradle", ["build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"],
     ["gradle.lockfile"],
     "./gradlew check", "./gradlew test", "", "./gradlew build"),
    ("cmake", ["CMakeLists.txt"], ["conan.lock", "vcpkg.json", "CMakePresets.json"],
     "cmake --build build", "ctest --test-dir build --output-on-failure", "",
     "cmake -S . -B build && cmake --build build"),
    ("python", ["pyproject.toml", "setup.py", "requirements.txt"],
     ["poetry.lock", "uv.lock", "Pipfile.lock"],
     "python -m compileall -q .", "pytest -q", "ruff check .", ""),
    ("node", ["package.json"],
     ["pnpm-lock.yaml", "yarn.lock", "package-lock.json", "bun.lockb"],
     "", "", "", ""),
    ("swift", ["Package.swift"], ["Package.resolved"],
     "swift build", "swift test", "", "swift build"),
]


def ecosystem_for(main_path):
    """按主干工作树根目录的标记文件探测语言生态与验证命令。"""
    try:
        names = set(os.listdir(str(main_path)))
    except OSError:
        return None
    for eco, markers, locks, check, test, lint, build in ECOSYSTEM_RULES:
        if not any(m in names for m in markers):
            continue
        if eco == "node":
            if "pnpm-lock.yaml" in names:
                pm = "pnpm"
                check = "pnpm install --frozen-lockfile"
            elif "yarn.lock" in names:
                pm = "yarn"
                check = "yarn install --frozen-lockfile"
            elif "bun.lockb" in names:
                pm = "bun"
                check = "bun install --frozen-lockfile"
            else:
                pm = "npm"
                check = "npm ci"
            test = "%s test" % pm
            lint = "%s run lint" % pm
            build = "%s run build" % pm
        return {
            "ecosystem": eco,
            "check": check,
            "test": test,
            "lint": lint,
            "build": build,
            "lockfiles": list(locks),
        }
    return None


def pick_main_worktree(root, wts, cfg):
    if cfg and cfg.get("main_branch"):
        for w in wts:
            if w["branch"] == cfg["main_branch"]:
                return w
    for w in wts:
        if w["path"] == (Path(root) / "main").resolve():
            return w
    for w in wts:
        if w["branch"] in ("main", "master"):
            return w
    return wts[0] if wts else None


def detect_patch_tags(cwd):
    """从最近提交里自动识别自定义提交前缀，如 [team]。"""
    res = run(["log", "--pretty=%s", "-n", "200"], cwd=cwd)
    counts = {}
    for line in res.get("out", "").splitlines():
        m = re.match(r"^\[([^\]]{1,16})\]\s", line.strip())
        if m:
            counts["[" + m.group(1) + "]"] = counts.get("[" + m.group(1) + "]", 0) + 1
    top = [t for t, _ in sorted(counts.items(), key=lambda kv: -kv[1])][:3]
    return top or ["[fork]", "[me]", "[custom]"]


def detect_config(root, wts=None):
    wts = wts if wts is not None else list_worktrees(cwd=root)
    main = pick_main_worktree(root, wts, None)
    remotes = [r for r in run(["remote"], cwd=root).get("out", "").splitlines() if r.strip()]

    if "upstream" in remotes:
        upstream = "upstream"
        origin = "origin" if "origin" in remotes else ""
    elif len(remotes) >= 2:
        upstream = "origin"
        origin = [r for r in remotes if r != "origin"][0]
    elif remotes:
        upstream = remotes[0]
        origin = ""
    else:
        upstream = ""
        origin = ""

    main_branch = main["branch"] if main and main["branch"] else "main"

    def upstream_default_branch():
        if not upstream:
            return main_branch
        head = run(["symbolic-ref", "refs/remotes/%s/HEAD" % upstream]).get("out", "")
        if head:
            return head.split("refs/remotes/%s/" % upstream)[-1]
        for cand in ("main", "master"):
            if git_ok(["rev-parse", "--verify", "--quiet", "refs/remotes/%s/%s" % (upstream, cand)]):
                return cand
        return main_branch

    up_branch = upstream_default_branch()
    eco = ecosystem_for(main["path"]) if main else None

    return {
        "_doc": "由 `gwf config init` 自动生成；改这里即可，无需每次向 Agent 复述项目事实。",
        "main_branch": main_branch,
        "main_worktree": main["path"].name if main else "main",
        "upstream_remote": upstream,
        "origin_remote": origin,
        "upstream_ref": ("%s/%s" % (upstream, up_branch)) if upstream else main_branch,
        "patch_tags": detect_patch_tags(main["path"]) if main else ["[fork]", "[me]", "[custom]"],
        "verify": {
            "check": eco["check"] if eco else "",
            "test": eco["test"] if eco else "",
            "lint": eco["lint"] if eco else "",
            "build": eco["build"] if eco else "",
        },
        "ecosystem": eco["ecosystem"] if eco else "unknown",
        "lockfiles": eco["lockfiles"] if eco else [],
    }


def get_config(root, auto_write=False):
    cfg = load_config(root)
    if cfg is not None:
        if not isinstance(cfg, dict):
            die("配置必须是 JSON 对象")
        return cfg
    if (Path(root) / CONFIG_FILE).exists():
        die("配置无效，拒绝忽略已有的保护设置")
    cfg = detect_config(root)
    if auto_write:
        p = save_config(root, cfg)
        say("已自动探测并生成项目配置: %s" % p)
    else:
        say("配置缺失或无效：仅在内存中探测；使用 gwf config init 显式保存")
    return cfg



def git_paths(cwd, args):
    """Read NUL-terminated Git paths without shell quoting or newline ambiguity."""
    proc = subprocess.run(["git"] + args, cwd=str(cwd), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    if proc.returncode:
        die("无法读取 Git 路径: %s" % proc.stderr.decode("utf-8", "replace"))
    return {os.fsdecode(x) for x in proc.stdout.split(b"\0") if x}


def safe_relative(root, value):
    p = Path(value)
    if p.is_absolute() or not p.parts or any(x in ("..", ".") for x in p.parts):
        die("路径必须是容器内相对路径: %s" % value)
    target = Path(root) / p
    current = Path(root)
    for part in p.parts:
        current = current / part
        if current.is_symlink():
            die("拒绝符号链接路径: %s" % value)
    if not target.resolve().is_relative_to(Path(root).resolve()):
        die("路径超出容器: %s" % value)
    return target


def protected_paths(root, cfg):
    values = cfg.get("protected_dirs", [])
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        die("protected_dirs 必须是相对目录列表")
    return [safe_relative(root, value).resolve() for value in values]


def check_boundary(root, cfg, path):
    target = Path(path).resolve()
    for protected in protected_paths(root, cfg):
        if target == protected or target.is_relative_to(protected) or protected.is_relative_to(target):
            die("目标与受保护目录重叠: %s" % path)


def registered_target(root, cfg, wts, value):
    path = safe_relative(root, value)
    check_boundary(root, cfg, path)
    matches = [w for w in wts if w["path"] == path.resolve()]
    if len(matches) != 1:
        die("目标不是 Git 登记的工作树: %s" % value)
    if role(root, cfg, matches[0]) == "resource":
        die("资源工作树不可同步或归档: %s" % value)
    return matches[0]



def validate_main(root, cfg, wts, main):
    if not main or main["branch"] != cfg.get("main_branch", "main"):
        die("找不到配置的主干工作树")
    if main["path"] == root:
        check_boundary(root, cfg, root)
        if role(root, cfg, main) == "resource":
            die("主干不能是资源工作树")
    else:
        registered_target(root, cfg, wts, os.path.relpath(main["path"], root))

def role(root, cfg, w):
    resources = cfg.get("resource_worktrees", [])
    if not isinstance(resources, list) or not all(isinstance(v, str) for v in resources):
        die("resource_worktrees 必须是相对工作树路径列表")
    paths = [safe_relative(root, x).resolve() for x in resources]
    return "resource" if w["path"] in paths else "source"


def related(w, base):
    return git_ok(["merge-base", base, "HEAD"], cwd=w["path"])


def working_paths(path):
    return (git_paths(path, ["diff", "--name-only", "-z", "--no-renames"]) |
            git_paths(path, ["diff", "--cached", "--name-only", "-z", "--no-renames"]) |
            git_paths(path, ["ls-files", "--others", "--exclude-standard", "-z"]))


def changed_paths(path, base):
    merge_base = run(["merge-base", base, "HEAD"], cwd=path)["out"]
    if not merge_base:
        die("无法确定与 %s 的共同祖先" % base)
    return git_paths(path, ["diff", "--name-only", "-z", "--no-renames", merge_base + "..HEAD"]) | working_paths(path)

def ensure_global_ignore(write=True):
    """确保 worktree.md 与 .gwf.json 被全局 gitignore 排除，并开启 rerere。"""
    info = {"excludesfile": "", "created": False, "appended": False, "rerere": False}
    res = run(["config", "--global", "core.excludesfile"])
    path = res["out"] if res["code"] == 0 and res["out"] else ""
    if not path:
        path = str(Path.home() / ".gitignore_global")
        if write:
            run(["config", "--global", "core.excludesfile", path])
            info["created"] = True
    info["excludesfile"] = path

    p = Path(os.path.expanduser(path))
    needed = ["worktree.md", "worktree-*.md", ".gwf.json"]
    content = ""
    if p.exists():
        try:
            content = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            content = ""
    missing = [n for n in needed if n not in content]
    if missing and write:
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                if content and not content.endswith("\n"):
                    f.write("\n")
                f.write("\n# gwf: 工作树本地需求文档与项目配置，不入库\n")
                for n in missing:
                    f.write(n + "\n")
            info["appended"] = True
        except OSError as e:
            warn("无法写入全局忽略文件 %s: %s" % (p, e))
    if write:
        run(["config", "--global", "rerere.enabled", "true"])
        run(["config", "--global", "rerere.autoupdate", "true"])
    info["rerere"] = run(["config", "--global", "rerere.enabled"]).get("out") == "true"
    return info


def slugify(text):
    s = re.sub(r"[^0-9A-Za-z\u4e00-\u9fa5]+", "-", str(text).strip()).strip("-").lower()
    return s or "task"


def now_str():
    import datetime
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def stamp_str():
    import datetime
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def repo_cwd(root):
    """能执行分支类命令的工作目录：优先主干工作树，扁平仓库用根目录。"""
    try:
        wts = list_worktrees(cwd=root)
    except SystemExit:
        return root
    cfg = load_config(root) or {}
    base = cfg.get("main_branch", "")
    for w in wts:
        if w["branch"] == base:
            return w["path"]
    return wts[0]["path"] if wts else root


def make_backup(path, cfg, args):
    """同步前把当前 HEAD 备份成 backup/<branch>-<时间戳> 分支。"""
    if getattr(args, "no_backup", False):
        say("--no-backup：跳过备份分支")
        return ""
    branch = run(["rev-parse", "--abbrev-ref", "HEAD"], cwd=path).get("out", "")
    if not branch or branch == "HEAD":
        warn("detached HEAD，跳过备份")
        return ""
    name = "backup/%s-%s" % (branch.replace("/", "-"), stamp_str())
    res = run(["branch", name, "HEAD"], cwd=path)
    if res["code"] != 0:
        warn("创建备份分支失败: %s" % (res["err"] or res["out"])[:160])
        return ""
    sha = run(["rev-parse", "--short", "HEAD"], cwd=path).get("out", "")
    say("已备份 %s (%s) -> 分支 %s" % (branch, sha, name))
    if getattr(args, "backup_push", False) or cfg.get("backup_push"):
        remote = cfg.get("origin_remote") or "origin"
        rc = run(["push", "-q", remote, "%s:refs/heads/%s" % (name, name)], cwd=path)
        if rc["code"] == 0:
            say("备份分支已推送 %s" % remote)
        else:
            warn("备份分支推送失败（本地备份仍在）: %s" % (rc["err"] or rc["out"])[:120])
    return name


def rebase_in_progress(root):
    """返回处于 rebase 中的工作树名；没有则返回空串。"""
    try:
        wts = list_worktrees(cwd=root)
    except SystemExit:
        return ""
    for w in wts:
        gd = run(["rev-parse", "--git-dir"], cwd=w["path"]).get("out", "")
        if not gd:
            continue
        gdp = Path(gd) if Path(gd).is_absolute() else Path(w["path"]) / gd
        for sub in ("rebase-merge", "rebase-apply"):
            if (gdp / sub).exists():
                return w["path"].name
    return ""


def list_backup_branches(cwd):
    res = run(["for-each-ref", "--format=%(refname:short)|%(objectname:short)|%(committerdate:short)",
               "refs/heads/backup/"], cwd=cwd)
    rows = []
    for line in res.get("out", "").splitlines():
        parts = line.split("|")
        if len(parts) >= 3:
            rows.append({"name": parts[0], "sha": parts[1], "date": parts[2]})
    return rows


# ---------------------------------------------------------------- init

def cmd_init(args):
    url = args.url
    target = args.dir
    if not target:
        base = re.split(r"[\\/]", url.rstrip("/"))[-1]
        target = base[:-4] if base.endswith(".git") else base
    root = Path(target).resolve()
    root.mkdir(parents=True, exist_ok=True)
    if (root / ".git").exists():
        die("%s 下已存在 .git，请换目录或先手动处理" % root)

    ensure_global_ignore()
    say("克隆裸库到 %s" % (root / ".git"))
    res = run(["clone", "--bare", url, ".git"], cwd=root)
    if res["code"] != 0:
        die("克隆失败:\n%s" % (res["err"] or res["out"]))

    # 根目录保持 bare 状态：.git 即仓库本体，根下不会有幽灵工作区
    gdir = ["--git-dir", str(root / ".git")]

    def groot(sub, **kw):
        return run(gdir + sub, cwd=root, **kw)

    # 官方远端统一命名 upstream，并补 fetch refspec（bare clone 默认没有）
    groot(["remote", "rename", "origin", "upstream"])
    groot(["config", "remote.upstream.fetch", "+refs/heads/*:refs/remotes/upstream/*"])
    if args.fork:
        groot(["remote", "add", "origin", args.fork])
        groot(["config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*"])
    say("拉取远端引用...")
    groot(["fetch", "--no-tags", "upstream"])

    head = groot(["symbolic-ref", "--short", "HEAD"]).get("out", "") or "main"
    branch = head if groot(["show-ref", "--verify", "--quiet", "refs/heads/%s" % head])["code"] == 0 else ""
    if not branch:
        for cand in ("main", "master"):
            if groot(["show-ref", "--verify", "--quiet", "refs/heads/%s" % cand])["code"] == 0:
                branch = cand
                break
    if not branch:
        die("未能确定主干分支，请手动执行 git worktree add")

    say("检出主干 %s -> ./%s" % (branch, branch))
    res = groot(["worktree", "add", branch, branch])
    if res["code"] != 0:
        die("主干工作树创建失败:\n%s" % (res["err"] or res["out"]))

    cfg = detect_config(root)
    cfg["main_branch"] = branch
    save_config(root, cfg)
    say("初始化完成：%s" % root)
    for child in sorted(Path(root).iterdir()):
        if child.is_dir() and child.name.startswith(".") and child.name != ".git":
            continue
        say("  %s" % (child.name + "/" if child.is_dir() else child.name))
    say('下一步: cd "%s" && gwf new <需求名> "<一句话目标>"' % root)


# ---------------------------------------------------------------- migrate

def _tracked_dirs(tracked):
    """把已跟踪文件列表展开为其所有祖先目录，用于判断目录树里是否含已检出内容。"""
    dirs = set()
    for p in tracked:
        parts = p.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            dirs.add("/".join(parts[:i]))
    return dirs


def _gitlink_paths(root):
    """索引中 mode 160000 的路径（submodule），迁移时绝不递归进入。"""
    paths = set()
    for entry in run(["ls-files", "-s", "-z"], cwd=root).get("out", "").split("\0"):
        if not entry:
            continue
        meta, _, path = entry.partition("\t")
        if path and meta.startswith("160000 "):
            paths.add(path)
    return paths


def _submodule_expendable(path):
    """未初始化（空目录）或工作区与 HEAD 完全一致时返回 True——内容可由 git 复原。"""
    if not (path / ".git").exists():
        try:
            return not any(path.iterdir())
        except OSError:
            return False
    res = run(["status", "--porcelain"], cwd=path)
    return res["code"] == 0 and not res["out"]


def migrate_flat_content(root, target_dir):
    """把扁平工作区内容归位到主干工作树，绝不覆盖已检出文件。

    - 目标缺失：直接搬过去（未跟踪/被忽略的本地文件、node_modules 等）
    - 目标存在且内容相同：丢弃根目录副本
    - 目标存在但内容不同：归档到 `.gwf-migrate-backup-<时间戳>/`，不覆盖任何一侧
    - submodule（gitlink）：不搬移、不递归——干净则移除，否则归档；新工作树需 `git submodule update --init`

    返回 (归档目录或 None, 已归档的相对路径列表, 处理过的 submodule 路径列表)。
    """
    tracked = {p for p in run(["ls-files", "-z"], cwd=root).get("out", "").split("\0") if p}
    tracked_dirs = _tracked_dirs(tracked)
    gitlinks = _gitlink_paths(root)
    backup = root / (".gwf-migrate-backup-" + time.strftime("%Y%m%d-%H%M%S"))
    archived = []
    submodules = []
    skip_top = {".git", CONFIG_FILE, target_dir.name}

    def exists(p):
        return p.exists() or p.is_symlink()

    def archive(src, rel):
        dest = backup / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        archived.append(rel)

    def place(src, rel):
        dest = target_dir / rel
        if not exists(dest):
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            return
        if dest.is_file() and not dest.is_symlink() and not src.is_symlink():
            try:
                if filecmp.cmp(str(src), str(dest), shallow=False):
                    src.unlink()
                    return
            except OSError:
                pass
        archive(src, rel)

    def take_submodule(p, rel):
        # 子模块的 .git 文件与 core.worktree 记的是相对旧位置的路径，整目录搬移会直接失效
        dest = target_dir / rel
        if dest.is_dir() and not dest.is_symlink():
            try:
                if not any(dest.iterdir()):
                    dest.rmdir()  # worktree add 只为 gitlink 建了空目录
            except OSError:
                pass
        if _submodule_expendable(p):
            shutil.rmtree(str(p), ignore_errors=True)
        else:
            archive(p, rel)
        submodules.append(rel)

    def walk(d):
        for entry in sorted(d.iterdir()):
            p = d / entry.name
            rel = p.relative_to(root).as_posix()
            if rel.split("/")[0] in skip_top or rel.startswith(".gwf-migrate-backup-"):
                continue
            if rel in gitlinks:
                take_submodule(p, rel)
                continue
            if p.is_symlink() or not p.is_dir():
                place(p, rel)
                continue
            if rel not in tracked_dirs and not exists(target_dir / rel):
                # 纯本地目录（node_modules、.venv 等），整目录搬移，保留 rename 语义
                dest = target_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(p), str(dest))
                continue
            walk(p)
            try:
                p.rmdir()
            except OSError:
                pass

    walk(root)
    return (backup if archived else None), archived, submodules


def cmd_migrate(args):
    """将普通克隆的扁平仓库就地快速整改为纯 worktree 拓扑。"""
    root = project_root()
    wts = list_worktrees()
    if not is_flat_layout(root, wts):
        die("当前仓库已是纯 worktree 拓扑或非单工作区扁平仓库，无需迁移")

    # 状态检查
    tracked, _untracked = split_status(root)
    if tracked and not args.force:
        die("当前工作区有未提交的改动，请先提交或 stash，或加 --force 强制继续：\n%s"
            % "\n".join(tracked[:10]))
    if tracked:
        warn("工作区有 %d 处未提交改动；迁移会把与检出内容不同的副本归档，不会覆盖" % len(tracked))

    branch = run(["rev-parse", "--abbrev-ref", "HEAD"], cwd=root).get("out", "")
    if not branch or branch == "HEAD":
        # 尝试从常见主干分支找
        for cand in ("main", "master"):
            if git_ok(["rev-parse", "--verify", "--quiet", "refs/heads/%s" % cand], cwd=root):
                branch = cand
                break
    if not branch or branch == "HEAD":
        die("无法识别当前主干分支名（处于 detached HEAD 状态）")

    target_dir = root / branch
    if target_dir.exists():
        die("目标目录 %s 已存在，迁移前请先处理该目录" % target_dir)

    say("正在将扁平仓库就地整改为纯 worktree 拓扑（主干: %s）..." % branch)

    # 1. 确保全局忽略生效（worktree.md, .gwf.json）
    ensure_global_ignore()

    # 2. 将 core.bare 设为 true
    res = run(["config", "core.bare", "true"], cwd=root)
    if res["code"] != 0:
        die("设置 core.bare 失败: %s" % (res["err"] or res["out"]))

    # 3. 创建主干工作树（git worktree add 要求目标目录不存在或为空）
    res = run(["worktree", "add", branch, branch], cwd=root)
    if res["code"] != 0:
        # 失败必须回滚，否则根目录变成无工作树的 bare 仓库，工作区不可用
        run(["config", "core.bare", "false"], cwd=root)
        die("创建主干工作树失败（已恢复 core.bare=false）: %s" % (res["err"] or res["out"]))

    # 4. 把根目录剩余的本地内容归位到主干工作树（不覆盖已检出文件）
    backup, archived, submodules = migrate_flat_content(root, target_dir)

    # 5. 生成/更新配置
    new_wts = list_worktrees(cwd=root)
    cfg = detect_config(root, wts=new_wts)
    cfg["main_branch"] = branch
    cfg["main_worktree"] = branch
    save_config(root, cfg)

    say("整改完成！已就绪为纯 worktree 拓扑。")
    if backup:
        warn("%d 个与检出内容冲突的本地副本已归档到 %s（未覆盖任何一侧）" % (len(archived), backup.name))
        for rel in archived[:10]:
            print("  - %s" % rel)
        if len(archived) > 10:
            print("  ... 其余 %d 项见该目录" % (len(archived) - 10))
    if submodules:
        say("%d 个子模块的旧检出未随迁移搬移（相对 gitdir 会失效）：" % len(submodules))
        for rel in submodules[:10]:
            print("  - %s" % rel)
        print("  在新主干工作树里重新初始化：")
        print('    cd "%s" && git submodule update --init --recursive' % branch)
    print("")
    say("当前目录结构:")
    for child in sorted(Path(root).iterdir()):
        if child.is_dir() and child.name.startswith(".") and child.name != ".git":
            continue
        say("  %s" % (child.name + "/" if child.is_dir() else child.name))
    print("")
    say('接下来进入主干工作树或直接开新需求:')
    print('  cd "%s"' % branch)
    print('  gwf new <需求名> "<一句话目标>"')


# ---------------------------------------------------------------- new

def cmd_new(args):
    root = project_root()
    wts = list_worktrees()
    cfg = get_config(root)
    main = pick_main_worktree(root, wts, cfg)
    if not main:
        die("找不到主干工作树")
    if is_flat_layout(root, wts) and not getattr(args, "force", False):
        die("当前是扁平仓库（根目录即工作区），先在需求隔离上开工作树会打架。\n"
            "  一键整改命令: gwf migrate\n"
            "  或加 --force 强制继续。")

    name = args.name.strip()
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        die("需求名必须是单个目录名")
    validate_main(root, cfg, wts, main)
    folder = name if re.match(r"^(feat|fix|chore|refactor|perf)-", name) else "feat-" + slugify(name)
    branch = folder.replace("-", "/", 1) if re.match(r"^(feat|fix|chore|refactor|perf)-", folder) else folder
    dest = safe_relative(root, folder)
    check_boundary(root, cfg, dest)
    if dest.exists():
        die("目录 %s 已存在" % dest)

    base = cfg.get("main_branch", "main")
    ensure_global_ignore(write=False)

    up = cfg.get("upstream_ref", "")
    if up and git_ok(["rev-parse", "--verify", "--quiet", up], cwd=main["path"]):
        say("同步主干基线 %s -> %s ..." % (base, up))
        res = run(["merge", "--ff-only", up], cwd=main["path"])
        if res["code"] != 0:
            warn("主干无法快进到 %s（可能有下游提交），本次基于现有主干创建" % up)

    say("创建 worktree %s（分支 %s，基线 %s）" % (folder, branch, base))
    res = run(["worktree", "add", "-b", branch, str(dest), base], cwd=main["path"])
    if res["code"] != 0:
        die("创建失败:\n%s" % (res["err"] or res["out"]))

    sha = run(["rev-parse", "--short", "HEAD"], cwd=dest).get("out", "")
    verify = cfg.get("verify", {}) or {}
    verify_lines = "\n".join("- `%s`" % v for v in verify.values() if v) or "- 按项目实际命令补充"

    doc = """# 需求台账：{name}

- **分支**: {branch}
- **工作树**: {folder}/
- **基线**: {base} ({sha})
- **技术栈**: {eco}
- **状态**: 进行中
- **创建**: {date}

## 1. 目标（一句话）
{desc}

## 2. 改动范围
- 主要模块/文件：
- 明确不改动的部分：

## 3. 上游追踪与覆盖判据（DEP-3）
| 本需求的增量入口 | 判定上游是否已覆盖（可执行判据） | 处置 |
| --- | --- | --- |
| 例：新配置项 `foo.bar` | `git grep -n "foo.bar" {upref} -- <路径>` | 上游已有 → 删本增量 |

## 4. 验证方式（在本工作树内执行）
{verify_lines}

## 5. 冲突记录
- 与并行工作树重叠文件：暂无（用 `gwf scan` 复核）
""".format(
        name=name, branch=branch, folder=folder, base=base, sha=sha,
        eco=cfg.get("ecosystem", "unknown"), desc=args.desc or "（一句话目标待补充）",
        upref=cfg.get("upstream_ref", base), verify_lines=verify_lines, date=now_str(),
    )
    (dest / DOC_FILE).write_text(doc, encoding="utf-8")

    say("完成：%s（分支 %s）" % (dest, branch))
    ignored = git_ok(["check-ignore", "-q", DOC_FILE], cwd=dest)
    say("%s 已生成%s" % (dest / DOC_FILE, "（已忽略）" if ignored else "（未被忽略，请按项目规则保全）"))
    print("")
    print('  接下来: cd "%s"' % folder)


# ---------------------------------------------------------------- status / scan


def worktree_label(root, w):
    return root.name if w["path"] == root else os.path.relpath(w["path"], root)

def feature_rows(root, wts, cfg, base=None):
    base = base or cfg.get("main_branch", "main")
    rows = []
    for w in wts:
        kind = role(root, cfg, w)
        connected = related(w, base)
        category = "resource" if kind == "resource" else ("source" if connected else "unrelated")
        tracked, untracked = split_status(w["path"])
        rows.append({"folder": worktree_label(root, w), "branch": w["branch"], "role": category,
                     "ahead": run(["rev-list", "--count", base + "..HEAD"], cwd=w["path"])["out"] if category == "source" else "-",
                     "behind": run(["rev-list", "--count", "HEAD.." + base], cwd=w["path"])["out"] if category == "source" else "-",
                     "dirty": len(tracked), "untracked": len(untracked),
                     "files": len(changed_paths(w["path"], base)) if category == "source" else "-",
                     "sha": run(["rev-parse", "--short", "HEAD"], cwd=w["path"])["out"],
                     "subject": run(["log", "-1", "--pretty=%s"], cwd=w["path"])["out"]})
    return rows


def cmd_status(args):
    root = project_root()
    cfg = get_config(root)
    wts = list_worktrees()
    upstream = cfg.get("upstream_ref", "")
    base = upstream if is_flat_layout(root, wts) and upstream else cfg.get("main_branch", "main")
    rows = feature_rows(root, wts, cfg, base)
    print("\n项目根: %s\n主干: %s    官方基线: %s" % (root, cfg.get("main_branch"), upstream or "(未配置)"))
    print("工作树               分支               角色          ahead behind dirty 未跟踪 改动文件 HEAD")
    for r in rows:
        print("%-20s %-18s %-10s %5s %6s %5s %6s %8s %s" %
              (r["folder"], r["branch"], r["role"], r["ahead"], r["behind"], r["dirty"], r["untracked"], r["files"], r["sha"]))
    stale = [r["folder"] for r in rows if r["role"] == "source" and r["behind"] not in ("0", "", "?") and r["branch"] != cfg.get("main_branch")]
    if stale:
        say("落后主干，需要同步: %s" % ", ".join(stale))
        say("一键执行: gwf sync %s" % " ".join(stale))
    else:
        say("已关联的源码工作树均已对齐主干")


def cmd_scan(args):
    root = project_root()
    cfg = get_config(root)
    base = cfg.get("main_branch", "main")
    all_wts = list_worktrees()
    wts = [w for w in all_wts if w["branch"] != base]
    eligible = []
    for w in wts:
        category = role(root, cfg, w)
        if category == "resource" or not related(w, base):
            say("跳过 %s: %s" % (w["path"].name, "resource" if category == "resource" else "unrelated"))
        else:
            eligible.append(w)
    if not eligible:
        say("没有特性工作树可扫描")
        return
    changed = {worktree_label(root, w): changed_paths(w["path"], base) for w in eligible}
    main = next((w for w in all_wts if w["branch"] == base), None)
    main_label = None
    if main:
        main_changes = working_paths(main["path"])
        if main_changes:
            main_label = worktree_label(root, main)
            changed[main_label] = main_changes
            eligible.append(main)
            say("主工作树存在未提交变更，纳入碰撞扫描")
    say("扫描 %d 个源码工作树（已提交、暂存、未暂存和未跟踪；基线 %s）" % (len(eligible), base))
    hot = {}
    for name, files in changed.items():
        ignored = git_paths(next(w["path"] for w in eligible if worktree_label(root, w) == name), ["ls-files", "--others", "--ignored", "--exclude-standard", "-z"])
        say("%s: %d 个变更路径；%d 个忽略路径（未纳入碰撞）" % (name, len(files), len(ignored)))
        for f in files:
            hot.setdefault(f, []).append(name)
    overlaps = {f: v for f, v in hot.items() if len(v) > 1}
    if overlaps:
        print("[冲突预警] %d 个路径被多个工作树修改：" % len(overlaps))
        for f, names in sorted(overlaps.items()):
            print("  - %r <- %s" % (f, ", ".join(sorted(names))))
        if main_label and any(main_label in names for names in overlaps.values()):
            say("请先处理主工作树的未提交变更，再安排分支合入")
        else:
            say("建议：先合入改动更基础的分支，再同步另一个")
    else:
        say("无文件重叠")
    for w in eligible:
        n = run(["rev-list", "--count", "HEAD.." + base], cwd=w["path"])["out"]
        if n not in ("0", ""):
            say("%s 落后主干 %s 个提交" % (w["path"].name, n))


# ---------------------------------------------------------------- sync

def sync_one(root, cfg, target, args, base):
    path = Path(target).resolve()
    if not path.exists():
        die("目标不存在: %s" % path)

    tracked, untracked = split_status(path)
    if tracked:
        die("%s 有未提交的已跟踪改动，先提交或 stash 再同步：\n%s"
            % (path.name, "\n".join(tracked[:10])))
    if untracked:
        warn("%s 有 %d 个未跟踪文件，请确认 rebase 不会覆盖，本次保留" % (path.name, len(untracked)))

    mb = run(["merge-base", base, "HEAD"], cwd=path).get("out", "")
    if not mb:
        die("%s 与 %s 无共同祖先，无法 rebase" % (path.name, base))

    our_files = [l for l in run(["diff", "--name-only", "%s..HEAD" % mb], cwd=path).get("out", "").splitlines() if l.strip()]
    our_commits = [l for l in run(["log", "--oneline", "%s..HEAD" % mb], cwd=path).get("out", "").splitlines() if l.strip()]
    upstream_commits = [l for l in run(["log", "--oneline", "%s..%s" % (mb, base)], cwd=path).get("out", "").splitlines() if l.strip()]
    touched = []
    if our_files and len(our_files) <= 200:
        touched = [l for l in run(["log", "--oneline", "%s..%s" % (mb, base), "--"] + our_files,
                                  cwd=path).get("out", "").splitlines() if l.strip()]

    before = diff_size(path, base)
    branch = run(["rev-parse", "--abbrev-ref", "HEAD"], cwd=path).get("out", "")
    print("")
    print("=" * 68)
    print("工作树 %s（分支 %s）" % (path.name, branch))
    print("=" * 68)
    print("  我们的提交        : %d 个" % len(our_commits))
    tags = cfg.get("patch_tags") or []
    if tags:
        counts = []
        untagged = 0
        for line in our_commits:
            subject = line.split(" ", 1)[1] if " " in line else line
            hit = next((t for t in tags if subject.startswith(t)), None)
            if hit:
                counts.append(hit)
            else:
                untagged += 1
        detail = ", ".join("%s %d" % (t, counts.count(t)) for t in tags)
        print("  自定义前缀分布    : %s, 未标记 %d" % (detail, untagged))
    print("  我们的改动文件    : %d 个" % len(our_files))
    print("  上游新增提交      : %d 个" % len(upstream_commits))
    print("  上游动过我们的文件: %d 个提交   <-- 冲突高发区" % len(touched))
    for line in touched[:10]:
        print("      %s" % line)
    print("  同步前增量        : %d 文件 / %d 行   (单调递减基线)" % (before[0], before[1]))

    if args.dry_run:
        say("--dry-run：仅审计，未执行 rebase")
        return "dry"

    backup = make_backup(path, cfg, args)
    if backup:
        args.backups = getattr(args, "backups", []) + ["%s:%s" % (backup, path.name)]

    say("rebase 到 %s ..." % base)
    res = run(["rebase", "--empty=drop", base], cwd=path)
    if res["code"] != 0:
        conflicted = [l for l in run(["diff", "--name-only", "--diff-filter=U"], cwd=path).get("out", "").splitlines() if l.strip()]
        print("")
        warn("rebase 停在冲突处（未自动 abort，交给裁决）")
        if conflicted:
            print("  冲突文件：")
            for f in conflicted:
                print("    - %s" % f)
        print("")
        print("  裁决顺序（官方优先）：")
        print("   1) 上游已实现同等功能 -> 取上游版本，删我方实现")
        print("   2) 上游改了结构未实现功能 -> 按上游新结构重写")
        print("   3) 无关新增 -> 两边都保留")
        print("   4) 锁文件(%s) -> git checkout --theirs <lock> 后由项目工具重新生成"
              % (", ".join(cfg.get("lockfiles") or []) or "按项目"))
        print("  解决后: git add -A && git rebase --continue  /  放弃: git rebase --abort")
        if backup:
            print("  回滚到同步前: git reset --hard %s" % backup)
        return "conflict"

    dropped = [l for l in (res["out"] + "\n" + res["err"]).splitlines()
               if "dropping" in l or "already upstream" in l]
    # git 版本不同消息可能缺失：用 subject 对比兜底
    try:
        before_subjects = [l.split(" ", 1)[1].strip() for l in our_commits if " " in l]
        after_commits = [l for l in run(["log", "--oneline", "%s..HEAD" % base], cwd=path).get("out", "").splitlines() if l.strip()]
        after_subjects = set(l.split(" ", 1)[1].strip() for l in after_commits if " " in l)
        for subj in before_subjects:
            if subj not in after_subjects and not any(subj in d for d in dropped):
                dropped.append("dropped: " + subj)
    except Exception:
        pass
    after = diff_size(path, base)
    print("")
    say("rebase 完成")
    if dropped:
        print("  变空被丢弃的提交（上游多半已实现，需逐条确认）：")
        for d in dropped:
            print("    %s" % d)
    print("  同步后增量: %d 文件 / %d 行" % (after[0], after[1]))
    if after[0] > before[0] or after[1] > before[1]:
        warn("增量变大，违反单调递减：检查是否重复实现了上游已有能力")
    else:
        say("单调递减通过 (%d->%d 文件, %d->%d 行)" % (before[0], after[0], before[1], after[1]))

    if backup:
        print("")
        say("备份分支: %s" % backup)
        print("  核对功能是否丢失: gwf backup show %s" % backup)
        print("  确认无误后删除:   gwf backup clean %s" % backup)
        print("  发现问题回滚:     git reset --hard %s" % backup)

    if args.verify:
        verify = cfg.get("verify", {}) or {}
        for key in ("check", "test"):
            cmd = verify.get(key)
            if not cmd:
                continue
            say("验证 %s: %s" % (key, cmd))
            try:
                rc = subprocess.call(cmd, cwd=str(path), shell=True)
            except (FileNotFoundError, OSError):
                warn("命令不可用: %s" % cmd)
                continue
            if rc != 0:
                warn("验证失败(%s)：按仓库规则改代码，不要改门禁" % cmd)
                return "verify-failed"
    return "ok"


def is_flat_layout(root, wts):
    """扁平仓库：根目录本身就是唯一工作区（还没转成纯 worktree 布局）。"""
    return len(wts) == 1 and wts[0]["path"] == root


def cmd_sync(args):
    root = project_root()
    cfg = get_config(root)
    wts = list_worktrees()
    flat = is_flat_layout(root, wts)
    main = pick_main_worktree(root, wts, cfg)
    if not main:
        die("找不到主干工作树")
    base = cfg.get("main_branch", "main")
    up = cfg.get("upstream_ref", "")
    # Validate every selected target before fetch, merge or backup.
    validate_main(root, cfg, wts, main)
    if flat:
        selected = [main]
    elif args.all:
        for w in wts:
            if w["branch"] != base and (role(root, cfg, w) == "resource" or not related(w, base)):
                say("跳过 %s: %s" % (w["path"].name, "resource" if role(root, cfg, w) == "resource" else "unrelated"))
        selected = [w for w in wts if w["branch"] != base and role(root, cfg, w) != "resource" and related(w, base)]
        for w in selected:
            registered_target(root, cfg, wts, os.path.relpath(w["path"], root))
    else:
        values = args.targets or [os.path.relpath(Path.cwd(), root)]
        selected = [registered_target(root, cfg, wts, value) for value in values]
        for w in selected:
            if not related(w, base):
                die("目标与主干无共同祖先: %s" % w["path"])
    # 扁平仓库或显式 --upstream：目标分支直接变基到官方引用，不经 main 中转
    onto_upstream = bool(up) and (flat or args.upstream)

    ensure_global_ignore(write=False)

    if not args.skip_fetch and up and cfg.get("upstream_remote"):
        say("拉取官方 %s ..." % up)
        # 官方分支名取 upstream_ref 的后半段（扁平仓库里本地主干名可能与官方不同）
        up_branch = up.split("/", 1)[1] if "/" in up else base
        res = run(["fetch", "--no-tags", cfg["upstream_remote"],
                   "+refs/heads/%s:refs/remotes/%s" % (up_branch, up)])
        if res["code"] != 0:
            warn("fetch 失败（无网络或无该远端）: %s" % (res["err"] or res["out"])[:160])
        elif not onto_upstream:
            say("主干 %s 快进到 %s ..." % (base, up))
            res = run(["merge", "--ff-only", up], cwd=main["path"])
            if res["code"] != 0:
                warn("主干无法快进到官方（存在下游提交）")
                if args.rebase_main:
                    say("按 --rebase-main 变基主干 ...")
                    run(["rebase", up], cwd=main["path"])
                else:
                    say("保持现有主干继续；需要把主干也变基到官方时加 --rebase-main")

    targets = [w["path"] for w in selected]
    if flat:
        say("直接同步到官方 %s（不经主干中转）" % up)

    results = {}
    for t in targets:
        if not onto_upstream and Path(t).resolve() == main["path"].resolve():
            say("跳过主干 %s" % Path(t).name)
            continue
        results[Path(t).name] = sync_one(root, cfg, t, args, up if onto_upstream else base)

    if results:
        print("")
        say("同步结果：")
        label = {"ok": "完成", "conflict": "有冲突待裁决", "dry": "仅审计",
                 "verify-failed": "验证失败"}
        for name, status in results.items():
            print("  - %-20s %s" % (name, label.get(status, status)))
    if any(v == "conflict" for v in results.values()):
        print("")
        say("有工作树停在冲突中：解决后 git rebase --continue，或 git rebase --abort 回滚")
        sys.exit(2)


# ---------------------------------------------------------------- archive


def read_regular_file(path):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            die("台账不是普通文件，拒绝归档: %s" % path)
        fd = os.open(str(path), flags)
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                die("台账不是普通文件，拒绝归档: %s" % path)
            return source.read()
    except OSError as exc:
        die("无法读取台账 %s: %s" % (path, exc))


def archive_ledger(target):
    source = Path(target) / DOC_FILE
    content = read_regular_file(source)
    digest = hashlib.sha256(content).hexdigest()
    directory = git_common_dir() / "gwf-archive"
    try:
        directory.mkdir(mode=0o700, exist_ok=True)
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077:
            die("台账归档目录必须是私密普通目录: %s" % directory)
        destination = directory / (digest + ".md")
        try:
            fd = os.open(str(destination), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            if read_regular_file(destination) != content:
                die("台账归档哈希冲突或内容损坏: %s" % destination)
        else:
            try:
                with os.fdopen(fd, "wb") as out:
                    out.write(content)
                    out.flush()
                    os.fsync(out.fileno())
            except OSError:
                destination.unlink(missing_ok=True)
                raise
        if read_regular_file(destination) != content:
            die("台账归档回读失败: %s" % destination)
    except OSError as exc:
        die("台账归档失败: %s" % exc)
    say("台账已保全: %s (sha256 %s)" % (destination, digest))
    return content

def cmd_archive(args):
    root = project_root()
    cfg = get_config(root)
    base = cfg.get("main_branch", "main")
    wts = list_worktrees()
    main = pick_main_worktree(root, wts, cfg)

    if not main:
        die("找不到主干工作树")
    validate_main(root, cfg, wts, main)
    w = registered_target(root, cfg, wts, args.folder)
    target = w["path"]
    if target == main["path"]:
        die("不能归档主干工作树")
    if not related(w, base):
        die("目标与主干无共同祖先，不能归档")
    tracked, _ = split_status(target)
    if tracked and not args.force:
        die("%s 有未提交的已跟踪改动，先提交/清理（或加 --force 丢弃）" % args.folder)
    untracked = git_paths(target, ["ls-files", "--others", "--exclude-standard", "-z"])
    ignored = git_paths(target, ["ls-files", "--others", "--ignored", "--exclude-standard", "-z"])
    ledger = DOC_FILE in untracked or DOC_FILE in ignored
    untracked.discard(DOC_FILE)
    ignored.discard(DOC_FILE)
    if untracked:
        die("%s 有未跟踪文件，归档前请先保全并清理" % args.folder)
    if ignored and not args.force:
        die("%s 有 %d 个忽略文件；归档前请保全并清理，或确认后加 --force 删除" % (args.folder, len(ignored)))
    branch = w["branch"]
    if not branch:
        die("无法确定 %s 的分支名（可能处于 detached HEAD）" % args.folder)

    def is_merged():
        return run(["merge-base", "--is-ancestor", branch, base], cwd=main["path"])["code"] == 0

    if not is_merged() and not args.merge:
        die("分支 %s 尚未合入 %s。加 --merge 尝试快进合入，或先手动合并" % (branch, base))
    ledger_content = archive_ledger(target) if ledger else None
    if not is_merged():
        say("合入 %s -> %s（仅允许快进）" % (branch, base))
        res = run(["merge", "--ff-only", branch], cwd=main["path"])
        if res["code"] != 0:
            die("无法快进合入（主干已分叉），请先在 %s 内 rebase 后重试" % args.folder)
        if not is_merged():
            die("合入后校验失败，未做任何删除操作")
        say("合入完成")
        if not args.no_push and cfg.get("origin_remote"):
            res = run(["push", cfg["origin_remote"], base], cwd=main["path"])
            if res["code"] != 0:
                warn("推送失败（可稍后手动推）: %s" % (res["err"] or res["out"])[:160])

    # 最后一道保险：未合入且未强制时绝不移除，避免丢工作
    if not is_merged() and not args.force:
        die("分支 %s 仍未合入 %s，已中止（确需丢弃请加 --force）" % (branch, base))

    ledger_path = target / DOC_FILE
    if ledger_content is not None:
        if read_regular_file(ledger_path) != ledger_content:
            die("台账在归档后发生变化，已停止移除；请重新执行")
        ledger_path.unlink()
    say("移除工作树 %s" % target)
    res = run(["worktree", "remove", str(target)] + (["--force"] if args.force else []), cwd=main["path"])
    if res["code"] != 0:
        if ledger_content is not None and target.exists() and not ledger_path.exists():
            ledger_path.write_bytes(ledger_content)
        die("移除失败: %s" % (res["err"] or res["out"]))
    if not args.keep_branch:
        run(["branch", "-D" if args.force else "-d", branch], cwd=main["path"])
    run(["worktree", "prune"], cwd=main["path"])
    say("归档完成，目录已清理")


# ---------------------------------------------------------------- config / doctor

def cmd_backup(args):
    root = project_root()
    cfg = get_config(root)
    cwd = repo_cwd(root)
    action = args.action or "list"

    if action == "list":
        rows = list_backup_branches(cwd)
        print("")
        if not rows:
            say("没有备份分支")
            return
        say("备份分支（同步前自动创建）:")
        for r in rows:
            ahead = run(["rev-list", "--count", "HEAD..%s" % r["name"]], cwd=cwd).get("out", "?")
            print("  %-46s %-10s %-12s 相对当前多出 %s 个提交" % (r["name"], r["sha"], r["date"], ahead))
        print("")
        say("核对: gwf backup show <分支名>    删除: gwf backup clean <分支名> | --all")
        return

    if action == "show":
        if not args.names:
            die("用法: gwf backup show <备份分支名>")
        name = args.names[0]
        if not name.startswith("backup/"):
            name = "backup/" + name
        if not git_ok(["rev-parse", "--verify", "--quiet", "refs/heads/%s" % name], cwd=cwd):
            die("备份分支不存在: %s" % name)
        print("")
        say("备份 %s 相对当前 HEAD 的差异（HEAD..备份 = 被丢弃/被改写的提交）" % name)
        commits = run(["log", "--oneline", "HEAD..%s" % name], cwd=cwd).get("out", "")
        print(commits if commits else "  (无提交差异：当前分支已包含备份内容)")
        diff = run(["diff", "--stat", "HEAD..%s" % name], cwd=cwd).get("out", "")
        if diff:
            print("")
            print("  文件差异：")
            for line in diff.splitlines():
                print("    " + line)
        print("")
        say("确认功能未丢失后：gwf backup clean %s" % name)
        say("发现问题回滚：  git reset --hard %s" % name)
        return

    if action == "clean":
        busy = rebase_in_progress(root)
        if busy:
            die("工作树 %s 仍处于 rebase 中：先解决冲突（git rebase --continue）或回滚（git rebase --abort），再清理备份" % busy)
        names = list(args.names)
        if args.all:
            names = [r["name"] for r in list_backup_branches(cwd)]
        if not names:
            die("用法: gwf backup clean <备份分支...> | --all")
        for n in names:
            if not n.startswith("backup/"):
                die("只允许删除 backup/ 前缀的分支: %s" % n)
            if not git_ok(["rev-parse", "--verify", "--quiet", "refs/heads/%s" % n], cwd=cwd):
                warn("不存在，跳过: %s" % n)
                continue
            ahead = run(["rev-list", "--count", "HEAD..%s" % n], cwd=cwd).get("out", "0")
            if ahead not in ("0", ""):
                warn("%s 相对当前多出 %s 个提交（确认这些提交确实不需要了）" % (n, ahead))
            res = run(["branch", "-D", n], cwd=cwd)
            if res["code"] != 0:
                warn("删除失败: %s" % (res["err"] or res["out"]).strip())
                continue
            if args.remote and cfg.get("origin_remote"):
                rc = run(["push", cfg["origin_remote"], "--delete", n], cwd=cwd)
                if rc["code"] != 0:
                    warn("远端删除失败: %s" % (rc["err"] or rc["out"])[:120])
            say("已删除备份分支 %s" % n)
        return

    die("未知动作: %s（可选 list / show / clean）" % action)


def cmd_config(args):
    root = project_root()
    cfg = load_config(root)
    if cfg is None and (Path(root) / CONFIG_FILE).exists():
        die("配置无效，拒绝忽略已有的保护设置")
    if cfg is not None and not isinstance(cfg, dict):
        die("配置必须是 JSON 对象")
    if args.action == "init":
        existing = cfg or {}
        cfg = detect_config(root)
        for key in ("protected_dirs", "resource_worktrees"):
            if key in existing:
                cfg[key] = existing[key]
        p = save_config(root, cfg)
        say("已生成配置: %s" % p)
    elif cfg is None:
        cfg = detect_config(root)
        say("配置缺失：仅在内存中探测；使用 gwf config init 显式保存")
    else:
        say("当前配置: %s" % (Path(root) / CONFIG_FILE))
    print(json.dumps(cfg, ensure_ascii=False, indent=2))


def cmd_doctor(args):
    root = project_root()
    wts = list_worktrees()
    cfg = get_config(root)
    print("")
    print("== gwf doctor ==")
    print("gwf 版本      : %s" % VERSION)
    print("python        : %s" % sys.version.split()[0])
    print("git           : %s" % (run(["--version"]).get("out") or "未知"))
    print("项目根        : %s" % root)
    print("工作树数量    : %d" % len(wts))
    for w in wts:
        print("   - %-20s %s" % (w["path"].name, w["branch"]))
    flat = is_flat_layout(root, wts)
    print("布局          : %s" % ("扁平仓库（根目录即工作区）" if flat else "纯 worktree 拓扑"))
    if flat:
        say("  扁平布局可直接同步官方: gwf sync（自动直连 %s）" % (cfg.get("upstream_ref") or "upstream"))
        say("  一键整改为纯 worktree 拓扑: gwf migrate")
    print("配置文件      : %s" % ("已就绪" if (Path(root) / CONFIG_FILE).exists() else "缺失"))
    info = ensure_global_ignore(write=args.repair)
    print("全局忽略文件  : %s%s" % (info["excludesfile"],
                                "  (本次已写入规则)" if info["appended"] else ""))
    print("rerere        : %s" % ("已开启" if info["rerere"] else "未开启"))
    main = pick_main_worktree(root, wts, cfg)
    if main:
        ignored = run(["check-ignore", "-q", DOC_FILE], cwd=main["path"])["code"] == 0
        cfg_ignored = run(["check-ignore", "-q", CONFIG_FILE], cwd=main["path"])["code"] == 0
        print("worktree.md   : %s" % ("已被忽略 OK" if ignored else "未被忽略（会进 git 历史！）"))
        print(".gwf.json     : %s" % ("已被忽略 OK" if cfg_ignored else "未被忽略（会进 git 历史！）"))
        if not ignored:
            warn("请在全局忽略文件里加入 worktree.md")
        if not cfg_ignored:
            warn("请在全局忽略文件里加入 .gwf.json")
    print("")


# ---------------------------------------------------------------- 入口

def build_parser():
    p = argparse.ArgumentParser(
        prog="gwf",
        description="Git Worktree Flow：纯 worktree 布局 + 多需求并行 + 上游同步一键引擎",
    )
    p.add_argument("--version", action="version", version="gwf " + VERSION)
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("init", help="初始化纯 worktree 拓扑（克隆裸库到 .git）")
    sp.add_argument("url", help="官方仓库地址")
    sp.add_argument("dir", nargs="?", help="目标目录名")
    sp.add_argument("--fork", default="", help="个人 fork 地址（写入 origin 远端）")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("migrate", help="将普通克隆的扁平仓库就地整改为纯 worktree 拓扑")
    sp.add_argument("--force", action="store_true", help="工作区有改动时强制迁移")
    sp.set_defaults(func=cmd_migrate)

    sp = sub.add_parser("new", help="开新需求：建 worktree + 生成 worktree.md")
    sp.add_argument("name", help="需求名（如 login 或 feat-login）")
    sp.add_argument("desc", nargs="?", default="", help="一句话目标")
    sp.add_argument("--force", action="store_true", help="扁平仓库下仍强制创建（不推荐）")
    sp.set_defaults(func=cmd_new)

    sub.add_parser("status", help="工作树状态总览").set_defaults(func=cmd_status)
    sub.add_parser("scan", help="并行分支冲突/重叠预警").set_defaults(func=cmd_scan)

    sp = sub.add_parser("sync", help="同步上游官方代码（含审计与裁决提示）")
    sp.add_argument("targets", nargs="*", help="目标工作树目录（默认当前目录）")
    sp.add_argument("--all", action="store_true", help="同步所有特性工作树")
    sp.add_argument("--dry-run", action="store_true", help="只审计不动手")
    sp.add_argument("--verify", action="store_true", help="同步后执行 .gwf.json 里的验证命令")
    sp.add_argument("--rebase-main", action="store_true", help="主干无法快进时把主干也变基到官方")
    sp.add_argument("--skip-fetch", action="store_true", help="不联网，只用已有引用")
    sp.add_argument("--no-backup", action="store_true", help="同步前不创建备份分支（不推荐）")
    sp.add_argument("--backup-push", action="store_true", help="把备份分支推到个人远端")
    sp.add_argument("--upstream", action="store_true",
                    help="目标分支直接变基到官方引用（扁平仓库/单分支 fork 用；扁平布局默认启用）")
    sp.set_defaults(func=cmd_sync)

    sp = sub.add_parser("archive", help="合入主干并归档清理工作树")
    sp.add_argument("folder", help="工作树目录名")
    sp.add_argument("--merge", action="store_true", help="未合入时尝试快进合入主干")
    sp.add_argument("--no-push", action="store_true", help="合入后不推送")
    sp.add_argument("--keep-branch", action="store_true", help="保留分支")
    sp.add_argument("--force", action="store_true", help="确认后删除已跟踪改动及忽略文件；其他未跟踪文件仍拒绝")
    sp.set_defaults(func=cmd_archive)

    sp = sub.add_parser("backup", help="查看/核对/清理同步前自动创建的备份分支")
    sp.add_argument("action", nargs="?", default="list", choices=["list", "show", "clean"])
    sp.add_argument("names", nargs="*")
    sp.add_argument("--all", action="store_true", help="clean 时删除全部 backup/* 分支")
    sp.add_argument("--remote", action="store_true", help="clean 时同时删除远端备份分支")
    sp.set_defaults(func=cmd_backup)

    sp = sub.add_parser("config", help="查看/生成项目配置 .gwf.json")
    sp.add_argument("action", nargs="?", default="show", choices=["show", "init"])
    sp.set_defaults(func=cmd_config)

    sp = sub.add_parser("doctor", help="只读环境体检；--repair 显式修复全局配置")
    sp.add_argument("--repair", action="store_true", help="写入全局忽略和 rerere 设置")
    sp.set_defaults(func=cmd_doctor)
    return p


def main():
    parser = build_parser()
    args = parser.parse_args()
    if not getattr(args, "cmd", None):
        parser.print_help()
        return
    args.func(args)


if __name__ == "__main__":
    main()
