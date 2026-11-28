#!/usr/bin/env python3
"""Preview or apply this checkout's user-level Git defaults."""

import argparse
import codecs
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "agent-config" / "config" / "gitignore-global"


def git(*args):
    try:
        return subprocess.run(["git", *args], cwd=ROOT, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              check=False)
    except FileNotFoundError:
        raise RuntimeError("git executable not found")


def global_value(key, path=False):
    # --global reads only one file, while Git normally layers the XDG config
    # and ~/.gitconfig. Keep the last user-level value, including its includes.
    args = ["config", "--includes", "--show-scope", "--null"]
    if path:
        args.append("--path")
    args.extend(["--get-all", key])
    result = git(*args)
    if result.returncode not in (0, 1):
        raise RuntimeError(result.stderr.strip() or f"cannot read global Git setting {key}")
    fields = result.stdout.split("\0")
    configured = None
    for scope, value in zip(fields[::2], fields[1::2]):
        if scope == "global":
            configured = value
    return configured


def ignore_path():
    configured = global_value("core.excludesFile", path=True)
    if configured is not None:
        if not configured:
            raise RuntimeError("core.excludesFile is explicitly empty; refusing to guess a path")
        path = Path(configured)
        if not path.is_absolute():
            raise RuntimeError("core.excludesFile is relative; refusing an unsafe write")
        return path
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    if not base.is_absolute():
        raise RuntimeError("XDG_CONFIG_HOME is relative; refusing an unsafe write")
    return base / "git" / "ignore"


def load_ignore(path):
    try:
        metadata = path.stat()
    except FileNotFoundError:
        if path.is_symlink():
            raise RuntimeError(f"dangling ignore-file symlink: {path}")
        return b"", None
    if not stat.S_ISREG(metadata.st_mode):
        raise RuntimeError(f"ignore target is not a regular file: {path}")
    return path.read_bytes(), stat.S_IMODE(metadata.st_mode)


def atomic_write(path, data, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Resolve an existing symlink so replacement updates its target and leaves
    # the link itself intact. Refuse dangling links rather than replacing them.
    if path.is_symlink():
        if not path.exists():
            raise RuntimeError(f"dangling ignore-file symlink: {path}")
        path = path.resolve(strict=True)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if mode is not None:
            os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="preview only (default)")
    mode.add_argument("--apply", action="store_true", help="apply changes")
    args = parser.parse_args()
    apply = args.apply

    try:
        if git("--version").returncode:
            raise RuntimeError("git is required")
        if "GIT_CONFIG" in os.environ:
            raise RuntimeError("GIT_CONFIG selects a single file and conflicts with git config --global. "
                               "Use GIT_CONFIG_GLOBAL to select a user configuration.")
        path = ignore_path()
        existing, file_mode = load_ignore(path)
        template = TEMPLATE.read_text(encoding="utf-8")
    except (OSError, UnicodeError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    positive = [line for line in template.splitlines()
                if line.strip() and not line.lstrip().startswith("#")
                and not line.lstrip().startswith("!")]
    bom = codecs.BOM_UTF8 if existing.startswith(codecs.BOM_UTF8) else b""
    existing_rules = existing[len(bom):]
    present = {line.decode("utf-8", errors="surrogateescape")
               for line in existing_rules.splitlines()}
    missing = [line for line in positive if line not in present]
    if missing:
        print(f"{path}: add {sum(bool(line.strip()) and not line.lstrip().startswith('#') for line in missing)} missing rule(s)")
    else:
        print(f"{path}: ignore rules already present")

    defaults = []
    try:
        for key in ("rerere.enabled", "rerere.autoupdate"):
            value = global_value(key)
            if value is None:
                defaults.append(key)
                print(f"{key}: set true (unset)")
            else:
                print(f"{key}: keep {value} (already configured)")
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if not apply:
        print("Preview only; pass --apply to write changes.")
        return 0

    try:
        for key in defaults:
            result = git("config", "--global", key, "true")
            if result.returncode:
                raise OSError(result.stderr.strip() or f"git config failed for {key}")
        if missing:
            addition = ("\n".join(missing) + "\n").encode("utf-8")
            atomic_write(path, bom + addition + existing_rules, file_mode)
    except (OSError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print("Applied.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
