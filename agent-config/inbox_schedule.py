#!/usr/bin/env python3
"""Manage the per-user macOS launchd schedule for Home Repo inbox maintenance."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import plistlib
import re
import shlex
import subprocess
import sys
import tempfile

account_label = re.sub(r"[^a-z0-9-]+", "-", Path.home().name.lower()).strip("-") or "user"
LABEL = f"com.{account_label}.homerepo.inbox-maintain"


def paths():
    python = Path(sys.executable).resolve()
    script = Path(__file__).resolve().parent / "../inbox/maintain.py"
    script = script.resolve()
    plist_path = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    return python, script, plist_path


def plist_data(python: Path, script: Path) -> dict:
    return {
        "Label": LABEL,
        "ProgramArguments": [str(python), str(script), "run"],
        "StartCalendarInterval": {"Hour": 9, "Minute": 15},
        "RunAtLoad": False,
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/dev/null",
    }


def launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["/bin/launchctl", *args], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def uses_schedule_arguments(args) -> bool:
    if not isinstance(args, list) or len(args) != 3 or not all(isinstance(arg, str) for arg in args):
        return False
    python, script = map(Path, args[:2])
    return (
        python.is_absolute()
        and script.is_absolute()
        and script.parts[-2:] == ("inbox", "maintain.py")
        and args == [str(python), str(script), "run"]
    )


def service_state(domain: str, plist_path: Path, expected_args: list[str], *, inspect_previous: bool = False):
    result = launchctl("print", f"{domain}/{LABEL}")
    if result.returncode:
        if re.search(rf'(?m)^Could not find service "{re.escape(LABEL)}"(?:\s|$)', result.stdout):
            return None, None
        raise RuntimeError(f"无法查询 launchd 任务：{result.stdout.strip()}")
    output = result.stdout
    # Require launchd's structured ownership fields to match. Substring checks
    # could accept another job whose arguments merely mention our paths.
    path_match = re.search(r"(?m)^\s*path\s*=\s*(.*?)\s*$", output)
    if path_match is None or path_match.group(1).strip('"') != str(plist_path):
        raise RuntimeError(f"同名 job 的加载 plist 路径不属于本工具，拒绝操作：{LABEL}")
    block = re.search(r"(?ms)^\s*arguments\s*=\s*\{\s*(.*?)^\s*\}", output)
    args = [] if block is None else [line.strip().strip(',"') for line in block.group(1).splitlines() if line.strip()]
    program = re.search(r"(?m)^\s*program\s*=\s*(.*?)\s*$", output)
    matches_args = args == expected_args or (inspect_previous and uses_schedule_arguments(args))
    if not matches_args or program is None or program.group(1).strip('"') != args[0]:
        raise RuntimeError(f"launchd 中存在同名 job，但无法确认属于本安装，拒绝操作：{LABEL}")
    match = re.search(r"last exit code\s*=\s*(-?\d+)", output)
    return args, int(match.group(1)) if match else None


def uses_schedule_format(data) -> bool:
    args = data.get("ProgramArguments") if isinstance(data, dict) else None
    return uses_schedule_arguments(args) and data == plist_data(Path(args[0]), Path(args[1]))


def read_existing(path: Path, expected: dict, *, inspect_previous: bool = False) -> dict | None:
    if path.is_symlink():
        raise RuntimeError(f"拒绝覆盖符号链接：{path}")
    if not path.exists():
        return None
    try:
        actual = plistlib.loads(path.read_bytes())
    except Exception as exc:
        raise RuntimeError(f"同名 plist 无法识别，拒绝覆盖：{path} ({exc})") from exc
    if actual != expected:
        if not uses_schedule_format(actual):
            raise RuntimeError(f"存在非本工具生成的同名 plist，拒绝覆盖：{path}")
        if not inspect_previous:
            raise RuntimeError("同名调度的 Python 或仓库路径不同，请用 status 核对原路径后再卸载")
    return actual


def atomic_write(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            plistlib.dump(data, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass


def require_macos():
    if sys.platform != "darwin":
        raise RuntimeError("launchd 用户调度仅支持 macOS")


@contextmanager
def schedule_lock(*, read_only: bool):
    import fcntl

    # The home directory is stable across checkouts, including before the first plist exists.
    fd = os.open(Path.home(), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH if read_only else fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def cmd_install(domain: str, plist_path: Path, expected: dict):
    require_macos()
    existed = read_existing(plist_path, expected)
    loaded, _exit_code = service_state(domain, plist_path, expected["ProgramArguments"])
    if loaded:
        if not existed:
            atomic_write(plist_path, expected)
            print(f"任务已加载，已恢复 plist：{plist_path}")
        else:
            print(f"已加载且配置一致，保持现状：{LABEL}")
        return
    if not existed:
        atomic_write(plist_path, expected)
    result = launchctl("bootstrap", domain, str(plist_path))
    if result.returncode:
        if not existed:
            plist_path.unlink(missing_ok=True)
        raise RuntimeError(f"launchctl bootstrap 失败：{result.stdout.strip()}")
    print(f"已安装并加载：{LABEL}")
    print(f"plist：{plist_path}")


def cmd_uninstall(domain: str, plist_path: Path, expected: dict):
    require_macos()
    existed = read_existing(plist_path, expected)
    loaded, _exit_code = service_state(domain, plist_path, expected["ProgramArguments"])
    if loaded:
        result = launchctl("bootout", f"{domain}/{LABEL}")
        if result.returncode:
            raise RuntimeError(f"launchctl bootout 失败：{result.stdout.strip()}")
    if existed:
        plist_path.unlink()
    print("已卸载" if loaded or existed else "未安装")


def cmd_status(domain: str, plist_path: Path, expected: dict):
    require_macos()
    existing = read_existing(plist_path, expected, inspect_previous=True)
    state = "一致" if existing else "不存在"
    if existing and existing != expected:
        state = "Python 或仓库路径与当前安装不同"
    disk_args = existing["ProgramArguments"] if existing else None
    loaded_args, exit_code = service_state(
        domain, plist_path, disk_args or expected["ProgramArguments"], inspect_previous=existing is None
    )
    print(f"label: {LABEL}")
    print(f"plist: {state} ({plist_path})")
    print(f"launchd: {'已加载' if loaded_args else '未加载'}")
    if loaded_args:
        print(f"最近退出码: {exit_code if exit_code is not None else 'launchd 未提供'}")
    installed_args = disk_args or loaded_args
    if installed_args and installed_args != expected["ProgramArguments"]:
        python, script = map(Path, installed_args[:2])
        command = ["python3", "agent-config/inbox_schedule.py", "uninstall", "--previous-paths",
                   str(python), str(script.parent.parent)]
        print("核对原路径后，在当前仓根执行以下卸载命令，再运行 install 安装当前路径")
        print(shlex.join(command))
    print("顶层笔记用 python3 inbox/maintain.py report 查看，待核提示在 .local/inbox-maintenance/next.md")


def absolute_path(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise argparse.ArgumentTypeError("请使用原安装的绝对路径")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    subs.add_parser("install", help="写入并加载当前用户 LaunchAgent")
    uninstall = subs.add_parser("uninstall", help="卸载本工具创建的 LaunchAgent")
    uninstall.add_argument(
        "--previous-paths", nargs=2, metavar=("PYTHON", "REPO"), type=absolute_path,
        help="按原 Python 和仓根绝对路径核对并卸载旧安装，原路径可以已不存在",
    )
    subs.add_parser("status", help="查看 plist 与 launchd 状态")
    subs.add_parser("print-plist", help="仅在 stdout 输出将生成的 plist")
    args = parser.parse_args(argv)
    python, script, plist_path = paths()
    if args.command == "uninstall" and args.previous_paths:
        python, repo = args.previous_paths
        script = repo / "inbox" / "maintain.py"
    expected = plist_data(python, script)
    try:
        if args.command == "print-plist":
            sys.stdout.buffer.write(plistlib.dumps(expected, sort_keys=True))
            return 0
        require_macos()
        domain = f"gui/{os.getuid()}"
        with schedule_lock(read_only=args.command == "status"):
            if args.command == "install":
                cmd_install(domain, plist_path, expected)
            elif args.command == "uninstall":
                cmd_uninstall(domain, plist_path, expected)
            else:
                cmd_status(domain, plist_path, expected)
    except (OSError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
