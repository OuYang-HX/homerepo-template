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
        return subprocess.run(["git", *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              check=False)
    except FileNotFoundError:
        raise RuntimeError("git executable not found")


def global_value(key):
    # --global reads only one file, while Git normally layers the XDG config
    # and ~/.gitconfig. Keep the last user-level value, including its includes.
    result = git("config", "--includes", "--show-scope", "--null", "--get-all", key)
    if result.returncode not in (0, 1):
        raise RuntimeError(os.fsdecode(result.stderr).strip() or f"cannot read global Git setting {key}")
    fields = result.stdout.split(b"\0")
    configured = None
    for scope, value in zip(fields[::2], fields[1::2]):
        if scope == b"global":
            configured = os.fsdecode(value)
    return configured


def ignore_path():
    configured = global_value("core.excludesFile")
    if configured is not None:
        if not configured:
            raise RuntimeError("core.excludesFile is explicitly empty; refusing to guess a path")
        # Let Git expand only the selected value against an empty config.
        result = git("config", "--file", "-", "--path", "--null", "--default", configured,
                     "--get", "core.excludesFile")
        if result.returncode:
            raise RuntimeError(os.fsdecode(result.stderr).strip() or "cannot expand core.excludesFile")
        path = Path(os.fsdecode(result.stdout.rstrip(b"\0")))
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


def positive_rules(data):
    if data.startswith(codecs.BOM_UTF8):
        data = data[len(codecs.BOM_UTF8):]
    for line in data.split(b"\n"):
        if line.endswith(b"\r"):
            line = line[:-1]
        if line.endswith(b" "):
            trimmed = line.rstrip(b" ")
            backslashes = len(trimmed) - len(trimmed.rstrip(b"\\"))
            line = trimmed + (b" " if backslashes % 2 else b"")
        if line and not line.startswith((b"#", b"!")):
            yield line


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
        template = TEMPLATE.read_bytes()
        template.decode("utf-8")  # Reject malformed templates before writing any defaults.
    except (OSError, UnicodeError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    present = set(positive_rules(existing))
    missing = [rule for rule in dict.fromkeys(positive_rules(template)) if rule not in present]
    if missing:
        print(f"{path}: add {len(missing)} missing rule(s)")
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
                raise OSError(os.fsdecode(result.stderr).strip() or f"git config failed for {key}")
        if missing:
            style_source = existing if b"\n" in existing else template
            newline = b"\r\n" if style_source.partition(b"\n")[0].endswith(b"\r") else b"\n"
            addition = newline.join(missing) + newline
            bom = codecs.BOM_UTF8 if existing.startswith(codecs.BOM_UTF8) else b""
            atomic_write(path, bom + addition + existing[len(bom):], file_mode)
    except (OSError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print("Applied.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
