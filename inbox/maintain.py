#!/usr/bin/env python3
"""Safely review and archive shared inbox session notes."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import subprocess
import stat
import tempfile
from collections.abc import Iterable
from contextlib import contextmanager
from typing import NamedTuple
from urllib.parse import unquote

MARKER = b"\n<!-- inbox-maintain:v1:"
ACTIVITY_MARKER = b"<!-- inbox-activity:v1:"
OPTIONAL_RECEIPT_DIGESTS = {"sha256_lf", "target_sha256", "target_sha256_lf"}


@contextmanager
def locked(root: Path):
    """Cross-process advisory lock, with a stdlib Windows fallback."""
    local = root / ".local"
    if local.is_symlink():
        raise ValueError(".local may not be a symlink")
    local.mkdir(exist_ok=True)
    lock_dir = local / "inbox-maintain"
    if lock_dir.is_symlink():
        raise ValueError("private lock directory may not be a symlink")
    lock_dir.mkdir(exist_ok=True)
    lock_path = lock_dir / "maintenance.lock"
    if lock_path.is_symlink():
        raise ValueError("lock file may not be a symlink")
    f = open(lock_path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            if f.read(1) == b"":
                f.write(b"0")
                f.flush()
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        f.close()


def root_path(raw: str | None) -> Path:
    p = Path(raw or Path(__file__).resolve().parent.parent).resolve()
    inbox = p / "inbox"
    if inbox.is_symlink() or not inbox.is_dir():
        raise ValueError(f"root must contain inbox/: {p}")
    return p


def session_path(root: Path, name: str) -> Path:
    p = Path(name)
    if p.is_absolute() or len(p.parts) != 1 or p.name in ("", ".", "..") or p.name.startswith(".") or p.suffix.lower() != ".md" or p.name.lower() == "readme.md":
        raise ValueError("session must be a top-level inbox .md filename")
    target = root / "inbox" / p.name
    if _has_symlink_ancestor(root, target) or not target.is_file() or is_private_or_ignored(root, target.relative_to(root).as_posix()):
        raise ValueError("session must be an existing regular file, not a symlink")
    return target


class MissingDestination(ValueError):
    def __init__(self, relative_path: str):
        super().__init__("destination must be an existing shared Markdown file inside this repository")
        self.relative_path = relative_path


def destination(root: Path, raw: str) -> Path:
    root = root.resolve()
    p = Path(raw)
    if (p.anchor or not p.parts or p.suffix.lower() != ".md" or
            any(part in ("", ".", "..") or part.startswith(".") or part.lower() == "inbox" for part in p.parts)):
        raise ValueError("destination must be a shared Markdown document outside hidden/private and temporary inbox paths")
    rel = p.as_posix()
    if is_private_or_ignored(root, rel):
        raise ValueError("destination is private or ignored")
    target = root / p
    cur = root
    for part in p.parts:
        cur = cur / part
        try:
            info = cur.lstat()
        except FileNotFoundError:
            raise MissingDestination(rel) from None
        except NotADirectoryError:
            raise ValueError("destination must be an existing shared Markdown file inside this repository") from None
        if stat.S_ISLNK(info.st_mode):
            raise ValueError("destination may not traverse symlinks")
    if not stat.S_ISREG(info.st_mode) or not target.resolve().is_relative_to(root):
        raise ValueError("destination must be an existing shared Markdown file inside this repository")
    return target


def _is_private_path(rel: str) -> bool:
    parts = Path(rel).parts
    lower = tuple(part.lower() for part in parts)
    if any(part.startswith(".") for part in parts):
        return True
    private_dirs = {
        ("local",), ("wiki", "archive"), ("personal", "wiki", "archive"),
        ("personal", "local"), ("personal", "systems", "nixos", "local"),
        ("systems", "nixos", "local"), ("backup",), ("backups",), ("result",), ("results",),
    }
    for private in private_dirs:
        if lower[:len(private)] == private:
            return True
    return False


def _has_symlink_ancestor(root: Path, path: Path) -> bool:
    try:
        rel = path.relative_to(root)
    except ValueError:
        return True
    current = root
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def _git(root: Path, *args: str, **kwargs):
    """Run Git against this root, even when invoked from another repository's hook."""
    env = os.environ.copy()
    # Repository-local variables reported by git rev-parse --local-env-vars.
    # Keep normal user/system Git configuration, executable lookup and locale.
    for name in (
        "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_CONFIG",
        "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_DIR", "GIT_GRAFT_FILE",
        "GIT_IMPLICIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_NO_REPLACE_OBJECTS",
        "GIT_OBJECT_DIRECTORY", "GIT_PREFIX", "GIT_REPLACE_REF_BASE", "GIT_SHALLOW_FILE",
        "GIT_WORK_TREE",
    ):
        env.pop(name, None)
    return subprocess.run(
        ["git", "-C", str(root), *args], env=env, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, **kwargs,
    )


def _git_state(root: Path):
    marker = root / ".git"
    if not marker.exists() and not marker.is_symlink():
        return False
    try:
        result = _git(root, "rev-parse", "--show-toplevel")
        if result.returncode != 0:
            return None
        return Path(os.fsdecode(result.stdout.strip())).resolve() == root.resolve()
    except OSError:
        return None


def _unmerged_paths(root: Path, *pathspecs: str) -> set[str]:
    """List unmerged index paths, including entries missing from the worktree."""
    state = _git_state(root)
    if state is False:
        return set()
    if state is None:
        raise OSError("无法核对 Git 冲突状态")
    result = _git(root, "--literal-pathspecs", "ls-files", "--unmerged", "-z", "--", *pathspecs)
    if result.returncode:
        raise OSError("无法读取 Git 索引中的冲突条目")
    return {os.fsdecode(entry.split(b"\t", 1)[1]) for entry in result.stdout.split(b"\0") if entry}


def is_private_or_ignored(root: Path, rel: str) -> bool:
    root = root.resolve()
    rel = Path(rel).as_posix()
    if _is_private_path(rel):
        return True
    git_state = _git_state(root)
    if git_state is None:
        return True
    if not git_state:
        return False
    try:
        result = _git(root, "check-ignore", "--no-index", "-q", "--", rel)
        return result.returncode == 0 if result.returncode in (0, 1) else True
    except OSError:
        return True


def _shared_markdown_paths(root: Path):
    root = root.resolve()
    git_state = _git_state(root)
    if git_state is None:
        return None
    if git_state:
        try:
            listing = _git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z", check=True).stdout
            paths = [os.fsdecode(x) for x in listing.split(b"\0") if x]
            # Tracked files may still be ignored. Ask git with --no-index so old private paths stay excluded.
            feed = b"\0".join(os.fsencode(p) for p in paths) + (b"\0" if paths else b"")
            ignored_run = _git(root, "check-ignore", "--no-index", "-z", "--stdin", input=feed)
            if ignored_run.returncode not in (0, 1):
                return None
            ignored = {os.fsdecode(x) for x in ignored_run.stdout.split(b"\0") if x}
            return [p for p in paths if p not in ignored and not _is_private_path(p) and Path(p).suffix.lower() == ".md"]
        except (OSError, subprocess.SubprocessError):
            return None
    result = []
    for directory, dirs, files in os.walk(root):
        rel_dir = Path(directory).relative_to(root)
        if rel_dir.parts and rel_dir.parts[0].startswith("."):
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if not d.startswith(".") and not (Path(directory) / d).is_symlink()]
        for name in files:
            path = (Path(directory) / name).relative_to(root).as_posix()
            if not _is_private_path(path) and Path(path).suffix.lower() == ".md":
                result.append(path)
    return result


class _ReceiptDigests(NamedTuple):
    raw: str
    lf: str
    crlf: str

    def fields(self, name: str) -> dict:
        fields = {name: self.raw}
        # A uniform LF or CRLF source can be reconstructed after Git conversion.
        if self.raw not in (self.lf, self.crlf):
            fields[f"{name}_lf"] = self.lf
        return fields

    def matches(self, raw: str, lf: str | None) -> bool:
        return raw in self or (lf is not None and lf == self.lf)


def _receipt_digests(chunks: Iterable[bytes]) -> _ReceiptDigests:
    """Hash the exact bytes and the uniform LF and CRLF Markdown representations."""
    raw, lf, crlf = (hashlib.sha256() for _ in range(3))
    carry = b""
    exact_only = False
    for chunk in chunks:
        raw.update(chunk)
        # A CR at the end of a block may belong to a CRLF in the next block.
        block = carry + chunk
        if block.endswith(b"\r"):
            block, carry = block[:-1], b"\r"
        else:
            carry = b""
        block = block.replace(b"\r\n", b"\n")
        exact_only |= b"\r" in block or b"\0" in block
        lf.update(block)
        crlf.update(block.replace(b"\n", b"\r\n"))
    exact = raw.hexdigest()
    if carry or exact_only:
        # Require exact matching for content with standalone CR or NUL bytes.
        return _ReceiptDigests(exact, exact, exact)
    return _ReceiptDigests(exact, lf.hexdigest(), crlf.hexdigest())


def parse_receipt(data: bytes):
    marker = b"<!-- inbox-maintain:v1:"
    pos = data.rfind(marker)
    if pos < 0:
        return (None, "malformed receipt marker") if b"inbox-maintain:v1:" in data else (None, None)
    end = data.find(b" -->", pos)
    if end < 0:
        return None, "malformed or non-terminal receipt marker"
    try:
        raw_json = data[pos + len(marker):end]
        obj = json.loads(raw_json.decode("utf-8"))
        if not isinstance(obj, dict):
            raise ValueError()
        keys = set(obj) - OPTIONAL_RECEIPT_DIGESTS
        legacy = {"sha256", "to", "closed"}
        current = {"sha256", "to", "closed", "no_followup"}
        if keys not in (legacy, current):
            raise ValueError()
        digest_keys = obj.keys() & (OPTIONAL_RECEIPT_DIGESTS | {"sha256"})
        if any(not re.fullmatch(r"[0-9a-f]{64}", obj[key]) for key in digest_keys):
            raise ValueError()
        if "target_sha256_lf" in obj and "target_sha256" not in obj:
            raise ValueError()
        dt.date.fromisoformat(obj["closed"])
        if keys == current and obj["no_followup"] is True:
            if obj["to"] is not None or "target_sha256" in obj:
                raise ValueError()
        elif not isinstance(obj["to"], str) or (keys == current and obj["no_followup"] is not False):
            raise ValueError()
    except Exception:
        return None, "invalid receipt"
    if data[end + 4:].strip():
        return None, "content changed after close"
    # Older receipts may share the separator with the body's final newline.
    # Check both boundaries without changing the body bytes returned to callers.
    boundaries = [pos]
    if data[pos - 1:pos] == b"\n":
        boundaries.insert(0, pos - 1)
        if data[pos - 2:pos] == b"\r\n":
            boundaries.insert(0, pos - 2)
    for boundary in boundaries:
        body = data[:boundary]
        if _receipt_digests((body,)).matches(obj["sha256"], obj.get("sha256_lf")):
            return (obj, body), None
    return None, "content changed after close"


def receipt_destination(root: Path, obj: dict) -> Path | None:
    if obj.get("no_followup") is True and obj.get("to") is None:
        return None
    keys = set(obj) - OPTIONAL_RECEIPT_DIGESTS
    if keys == {"sha256", "to", "closed"} and isinstance(obj.get("to"), str):
        return destination(root, obj["to"])
    if keys == {"sha256", "to", "closed", "no_followup"} and obj.get("no_followup") is False and isinstance(obj.get("to"), str):
        return destination(root, obj["to"])
    raise ValueError("invalid receipt destination")


def _receipt_file_signature(info: os.stat_result):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _receipt_target_digests(root: Path, target: Path) -> _ReceiptDigests:
    """Hash a regular shared target only when every path component is non-symlink."""
    if _has_symlink_ancestor(root, target):
        raise OSError("destination may not traverse symlinks")
    before = target.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise OSError("destination is not a regular file")
    signature = _receipt_file_signature(before)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(target, flags)
    with os.fdopen(fd, "rb") as f:
        opened = os.fstat(f.fileno())
        if not stat.S_ISREG(opened.st_mode) or signature != _receipt_file_signature(opened):
            raise OSError("destination changed while opening")
        digests = _receipt_digests(iter(lambda: f.read(1024 * 1024), b""))
        if (_has_symlink_ancestor(root, target) or signature != _receipt_file_signature(os.fstat(f.fileno()))
                or signature != _receipt_file_signature(target.lstat())):
            raise OSError("destination changed while reading")
        return digests


def update_queue(root: Path, rows: list[tuple[int, str, str]]) -> None:
    local = root / ".local"
    if local.is_symlink():
        return
    local.mkdir(exist_ok=True)
    queue_dir = local / "inbox-maintenance"
    if queue_dir.is_symlink():
        return
    queue_dir.mkdir(exist_ok=True)
    queue = queue_dir / "next.md"
    if queue.is_symlink():
        return
    if not rows:
        if queue.is_file():
            queue.unlink()
        return
    ordered = sorted(rows, key=lambda row: (-row[0], row[1]))
    # The first recommendation rotates through every row, including small
    # queues. Other slots retain context: oldest, then exceptions, then peers.
    ordinal = dt.date.today().toordinal()
    first = ordered[ordinal % len(ordered)]
    selected = [first]
    for row in (ordered[0], *(item for item in ordered if not item[2].startswith("超过14天待核"))):
        if row not in selected and len(selected) < 5:
            selected.append(row)
    for offset in range(len(ordered)):
        row = ordered[(ordinal + offset) % len(ordered)]
        if row not in selected and len(selected) < 5:
            selected.append(row)
    lines = ["# Inbox maintenance queue", "", f"待核或异常总数：{len(rows)}", "", f"今日优先处理（逐日轮换；若积压稳定且连续每日触发，每项至多 {len(rows)} 个维护日成为首推）:", "", "另列最老项及异常；被阻塞时检查下一项。`report` 列出顶层会话；归档异常详情见最近一次 `run` 输出。", ""]
    for age, name, reason in selected:
        safe_name = name.replace("\t", " ").replace("\n", " ").replace("\r", " ")
        safe_reason = reason.replace("\t", " ").replace("\n", " ").replace("\r", " ")
        display = safe_name if safe_name.startswith("inbox/") else f"inbox/{safe_name}"
        lines.append(f"- `{display}` — {age} 天；{safe_reason}")
    content = ("\n".join(lines) + "\n").encode("utf-8")
    if queue.exists() and queue.read_bytes() == content:
        return
    with tempfile.NamedTemporaryFile(dir=queue_dir, prefix=".next-", delete=False) as f:
        temp = Path(f.name)
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(temp, queue)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def _merge_side_blobs(root: Path, rel: str):
    """Yield (index stage, bytes) for regular merge sides of this exact path."""
    entries = _git(root, "--literal-pathspecs", "ls-files", "--unmerged", "-z", "--", rel)
    if entries.returncode:
        raise OSError("无法读取 Git 冲突条目")
    unreadable = False
    for entry in entries.stdout.split(b"\0"):
        if entry:
            metadata, _, name = entry.partition(b"\t")
            if name != os.fsencode(rel):
                continue  # A literal Git pathspec can also match descendants.
            mode, oid, stage = metadata.split()
            if mode.startswith(b"100") and stage in (b"2", b"3"):
                blob = _git(root, "cat-file", "blob", oid.decode("ascii"))
                if blob.returncode:
                    unreadable = True
                    continue
                yield int(stage), blob.stdout
    if unreadable:
        raise OSError("无法读取 Git 合并版本")


_MARKDOWN_ESCAPE = re.compile(r"\\([!-/:-@\[-`{-~])")
_MARKDOWN_BRACKETS = re.compile(_MARKDOWN_ESCAPE.pattern + r"|[\[\]]")
_MARKDOWN_REFERENCE_PREFIX = re.compile(r"[ \t]*(?:>[ \t]*|(?:[-+*]|\d{1,9}[.)])[ \t]+)*")
_MARKDOWN_SPACE = re.compile(r"[ \t]*(?:\r?\n[ \t]*)?")
_MARKDOWN_ANGLE = re.compile(r"<((?:\\[^\r\n]|[^<>\\\r\n])*)>")
_MARKDOWN_TITLE = r'''(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\))'''
_MARKDOWN_INLINE_END = re.compile(rf"(?:[ \t\r\n]+{_MARKDOWN_TITLE})?[ \t\r\n]*\)")
_MARKDOWN_REFERENCE_END = re.compile(rf"(?:[ \t]+{_MARKDOWN_TITLE})?[ \t]*(?=\r?\n|\Z)")
_MARKDOWN_BLANK_LINE = re.compile(r"\n[ \t]*\r?\n")
_MARKDOWN_LINK_LIMIT = 8192
_MARKDOWN_NESTING_LIMIT = 32
_ABSOLUTE_LINK = re.compile(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*:|/|#)")


def _markdown_destination(text: str, offset: int, definition: bool) -> tuple[str, int] | None:
    """Read a bounded target and optional title, or signal an ambiguous candidate."""
    end = min(len(text), offset + _MARKDOWN_LINK_LIMIT)
    start = _MARKDOWN_SPACE.match(text, offset, end).end()
    if text[start:start + 1] == "<":
        angle = _MARKDOWN_ANGLE.match(text, start, end)
        if angle is None:
            return None
        target, cursor = angle[1], angle.end()
    else:
        cursor, depth = start, 0
        while cursor < end:
            char = text[cursor]
            if char.isspace() or (char == ")" and depth == 0):
                break
            if char in "<>":
                return None
            escape = _MARKDOWN_ESCAPE.match(text, cursor, end)
            if escape is not None:
                cursor = escape.end()
                continue
            if char == "(":
                depth += 1
                if depth > _MARKDOWN_NESTING_LIMIT:
                    return None
            elif char == ")":
                depth -= 1
            cursor += 1
        if depth or (definition and cursor == start):
            return None
        target = text[start:cursor]
    ending = _MARKDOWN_REFERENCE_END if definition else _MARKDOWN_INLINE_END
    tail = ending.match(text, cursor, end)
    if tail is None or (definition and tail.end() == end and end < len(text)):
        return None
    if _MARKDOWN_BLANK_LINE.search(text, offset, tail.end()):
        return None
    return _MARKDOWN_ESCAPE.sub(r"\1", target), tail.end()


def _markdown_targets(text: str) -> Iterable[str | None]:
    """Yield targets of inline links, images and definitions, or None if unclear."""
    openings = []
    resume = 0
    for marker in _MARKDOWN_BRACKETS.finditer(text):
        if marker.start() < resume:
            continue
        token = marker[0]
        if token == "[":
            openings.append(marker.start())
            if len(openings) > _MARKDOWN_NESTING_LIMIT:
                yield None
                return
        elif token == "]":
            opening = openings.pop() if openings else None
            delimiter = text[marker.end():marker.end() + 1]
            if delimiter == ":" and opening is not None:
                prefix_start = max(0, opening - _MARKDOWN_LINK_LIMIT)
                line_start = text.rfind("\n", prefix_start, opening) + 1
                if line_start == 0 and prefix_start:
                    yield None
                    continue
                if not _MARKDOWN_REFERENCE_PREFIX.fullmatch(text, line_start, opening):
                    continue
            elif delimiter != "(":
                continue
            # Inspect every ]( candidate. Literal brackets in a label (such
            # as within a code span) can obscure the matching open bracket.
            parsed = _markdown_destination(text, marker.end() + 1, delimiter == ":")
            if parsed is None:
                yield None
            else:
                target, end = parsed
                if opening is not None:
                    resume = end
                yield target


def linked_reference(root: Path, source: Path, unmerged=()) -> bool:
    root = root.resolve()
    source = source.resolve()
    rel = source.relative_to(root).as_posix()
    variants = {rel, source.name, unquote(rel), unquote(source.name)}
    obsidian_names = {source.name, source.stem, rel, rel[:-3]}
    obsidian_names |= {unquote(name) for name in tuple(obsidian_names)}
    obsidian = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
    plain_terms = [re.compile(r"(?<![\w.-])" + re.escape(term) + r"(?![\w.-])") for term in variants]

    def mentions_source(text):
        decoded = unquote(text)
        if any(pattern.search(decoded) for pattern in plain_terms):
            return True
        for target in _markdown_targets(text):
            if not target:
                continue
            normalized_target = unquote(target).split("#", 1)[0].split("?", 1)[0]
            if normalized_target in variants or normalized_target.lstrip("./") in variants:
                return True
        return any(unquote(link).strip().lstrip("./") in obsidian_names for link in obsidian.findall(text))

    paths = _shared_markdown_paths(root)
    if paths is None:
        return True
    for item in dict.fromkeys(paths):
        p = root / item
        if p == source:
            continue
        try:
            if item in unmerged and not _has_symlink_ancestor(root, p.parent):
                if any(mentions_source(data.decode("utf-8", errors="replace"))
                       for _, data in _merge_side_blobs(root, item)):
                    return True
            if _has_symlink_ancestor(root, p):
                if p.resolve() == source:
                    return True
                continue
            if p.is_file() and mentions_source(p.read_bytes().decode("utf-8", errors="replace")):
                return True
        except (OSError, RuntimeError):
            return True
    return False


def has_relative_link(body: bytes) -> bool:
    """Whether a note may depend on its current location."""
    text = body.decode("utf-8", errors="replace")
    # Vault links and embedded resources need to stay addressable as documents.
    if re.search(r"\[\[[^\]]+\]\]", text):
        return True
    return any(target is None or (target and _ABSOLUTE_LINK.match(target) is None)
               for target in _markdown_targets(text))


def _activity_date(root: Path, p: Path, data: bytes) -> dt.date:
    """Use portable content history where available; mtime is only a fallback."""
    rel = p.relative_to(root).as_posix()
    if _git_state(root):
        try:
            tracked = _git(root, "--literal-pathspecs", "ls-files", "--error-unmatch", "--", rel).returncode == 0
            if tracked:
                # Git's clean filters normalize checkout EOLs. Pickaxe ignores
                # mode-only changes. Force text comparison so all note bytes count.
                content_change = ["--no-ext-diff", "--no-textconv", "--text", "-G", r"^$|."]
                changed = _git(root, "--literal-pathspecs", "diff", "--quiet", *content_change, "HEAD", "--", rel)
                if changed.returncode == 1:
                    return dt.date.fromtimestamp(p.stat().st_mtime)
                log = ["--literal-pathspecs", "log", "-1", "--format=%cs"]
                result = _git(root, *log, *content_change, "--", rel)
                if result.returncode == 0 and not result.stdout.strip():
                    # A file committed empty has no matching lines in its initial diff.
                    result = _git(root, *log, "--diff-filter=A", "--", rel)
                if result.returncode == 0 and result.stdout.strip():
                    return dt.date.fromisoformat(os.fsdecode(result.stdout.strip()))
        except (OSError, ValueError):
            pass

    normalized = data.replace(b"\r\n", b"\n")
    marker = re.search(rb"(?m)^<!-- inbox-activity:v1:(\d{4}-\d{2}-\d{2})(?::([0-9a-f]{64}))? -->$", normalized)
    if marker:
        digest = marker.group(2)
        content = normalized[:marker.start()] + normalized[marker.end():]
        if digest is None or hashlib.sha256(content).hexdigest().encode("ascii") == digest:
            try:
                return dt.date.fromisoformat(marker.group(1).decode("ascii"))
            except ValueError:
                pass
    return dt.date.fromtimestamp(p.stat().st_mtime)


GIT_CONFLICT = "待办：Git 冲突尚未解决"


def inspect(root: Path, p: Path, unmerged: set[str]):
    if p.relative_to(root).as_posix() in unmerged:
        return 0, GIT_CONFLICT
    data = p.read_bytes()
    receipt, error = parse_receipt(data)
    age = 0
    if error:
        age = max(0, (dt.date.today() - _activity_date(root, p, data)).days)
        state = "待办：" + error
    elif receipt is None:
        age = max(0, (dt.date.today() - _activity_date(root, p, data)).days)
        state = f"超过14天待核 {age}天" if age >= 14 else "开放"
    else:
        obj, body = receipt
        try:
            dest = receipt_destination(root, obj)
            if dest and dest.relative_to(root).as_posix() in unmerged:
                return 0, GIT_CONFLICT + "（收尾去向）"
            dest_ok = True
        except MissingDestination as exc:
            if exc.relative_path in unmerged:
                return 0, GIT_CONFLICT + "（收尾去向）"
            dest_ok = False
        except (ValueError, OSError):
            dest_ok = False
        if not dest_ok:
            state = "待办：收尾去向无效"
        elif linked_reference(root, p, unmerged):
            state = "原位归档：被引用"
        elif has_relative_link(body):
            state = "原位归档：正文含相对链接或无法判定的链接"
        else:
            state = "收尾待归档（无后续）" if obj.get("no_followup") is True else "收尾待归档"
    return age, state


def sessions(root: Path, unmerged=()):
    inbox = root / "inbox"
    if inbox.is_symlink():
        raise ValueError("inbox may not be a symlink")
    paths = {p for p in inbox.iterdir() if p.is_file() and not p.is_symlink()}
    # A modify/delete conflict may have no worktree file to enumerate.
    for rel in unmerged:
        p = root / rel
        if p.parent == inbox and not p.is_symlink():
            paths.add(p)
    return sorted((p for p in paths if not p.name.startswith(".") and p.suffix.lower() == ".md"
                   and p.name.lower() != "readme.md" and not is_private_or_ignored(root, p.relative_to(root).as_posix())),
                  key=lambda p: p.name)


def cmd_close(root: Path, filename: str, to: str | None, no_followup: bool = False):
    if (to is None) == (not no_followup):
        raise ValueError("provide exactly one of --to or --no-followup")
    p = session_path(root, filename)
    dest = destination(root, to) if to is not None else None
    if dest == p:
        raise ValueError("session cannot be its own destination")
    with locked(root):
        unmerged = _unmerged_paths(root)
        if p.relative_to(root).as_posix() in unmerged or (dest and dest.relative_to(root).as_posix() in unmerged):
            raise ValueError(GIT_CONFLICT + "，请先核对会话和收尾去向")
        # Refuse if a receipt already exists or content changed while preparing.
        before = p.lstat()
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("session must remain a regular file")
        flags = os.O_RDWR | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(p, flags)
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
            os.close(fd)
            raise ValueError("session changed while opening")
        with os.fdopen(fd, "r+b") as f:
            f.seek(0)
            data = f.read()
            if p.is_symlink() or p.stat().st_ino != opened.st_ino or p.stat().st_dev != opened.st_dev:
                raise ValueError("session changed while closing")
            rec, err = parse_receipt(data)
            if err not in (None, "content changed after close"):
                raise ValueError("record has a malformed receipt")
            if rec is not None:
                try:
                    receipt_destination(root, rec[0])
                except MissingDestination as exc:
                    if exc.relative_path in unmerged:
                        raise ValueError(GIT_CONFLICT + "（已有回执的收尾去向）") from None
                except (ValueError, OSError):
                    pass  # Append a replacement receipt after the previous destination disappeared.
                else:
                    raise ValueError("record is already closed")
            payload = {
                **_receipt_digests((data,)).fields("sha256"),
                "to": dest.relative_to(root).as_posix() if dest else None,
                "closed": dt.date.today().isoformat(),
                "no_followup": bool(no_followup),
            }
            if dest is not None:
                try:
                    payload.update(_receipt_target_digests(root, dest).fields("target_sha256"))
                except OSError:
                    pass
                if (_receipt_file_signature(opened) != _receipt_file_signature(os.fstat(f.fileno()))
                        or _receipt_file_signature(opened) != _receipt_file_signature(p.lstat())):
                    raise ValueError("session changed while closing")
            line = MARKER + json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode() + b" -->\n"
            f.seek(0, os.SEEK_END)
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
    print(f"已收尾 {p.relative_to(root)} -> {dest.relative_to(root) if dest else '无后续'}")


def cmd_new(root: Path, topic: str):
    """Create a cross-machine dated session note with exclusive creation."""
    title = topic.strip()
    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", title).strip("-")[:48] or "session"
    body = b"\n\n"
    inbox = root / "inbox"
    for _ in range(10):
        name = f"{slug}-{os.urandom(4).hex()}.md"
        p = inbox / name
        rel = p.relative_to(root).as_posix()
        if is_private_or_ignored(root, rel):
            if slug == "session" or _is_private_path(rel):
                raise ValueError("new session path is private or ignored")
            slug = "session"
            heading = " ".join(title.splitlines())
            body = f"\n\n# {heading}\n\n".encode("utf-8")
            continue
        try:
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "wb") as f:
                digest = hashlib.sha256(body).hexdigest().encode("ascii")
                f.write(ACTIVITY_MARKER + dt.date.today().isoformat().encode("ascii") + b":" + digest + b" -->" + body)
            print(f"已新建 inbox/{name}")
            return
        except FileExistsError:
            continue
    raise ValueError("could not allocate a unique session filename")


def cmd_report(root: Path):
    unmerged = _unmerged_paths(root)
    rows = [(p, *inspect(root, p, unmerged)) for p in sessions(root, unmerged)]
    stale = sum(1 for _, age, state in rows if state.startswith("超过14天待核"))
    print(f"共享 inbox 会话：{len(rows)}；沉默≥14天待核：{stale}")
    for p, age, state in rows:
        print(f"{p.relative_to(root)}\t{state}")


def cmd_run(root: Path):
    moved, stationary, pending = [], [], []
    compact_stats = {}
    queue_rows = []
    compact_error = None
    queue_error = None
    git_conflict = False
    with locked(root):
        unmerged = _unmerged_paths(root)
        for p in sessions(root, unmerged):
            age, state = inspect(root, p, unmerged)
            if state.startswith("原位归档"):
                stationary.append(p.name)
                continue
            if not state.startswith("收尾待归档"):
                if state.startswith("待办") or state.startswith("超过14天待核"):
                    if state.startswith(GIT_CONFLICT):
                        git_conflict = True
                    pending.append((p.name, state))
                    queue_rows.append((age, p.name, state))
                continue
            try:
                source_stat = p.stat()
                data = p.read_bytes()
                receipt, error = parse_receipt(data)
                if error or receipt is None:
                    raise ValueError("receipt changed during run")
                obj, _body = receipt
                month = obj["closed"][:7]
                dt.datetime.strptime(month, "%Y-%m")
                archive_rel = f"inbox/archive/{month}/{p.name}"
                if archive_rel in unmerged:
                    git_conflict = True
                    pending.append((p.name, GIT_CONFLICT + "（归档去向）"))
                    queue_rows.append((age, p.name, GIT_CONFLICT + "（归档去向）"))
                    continue
                if is_private_or_ignored(root, archive_rel):
                    raise ValueError("archive path is private or ignored")
                archive_root = root / "inbox" / "archive"
                if archive_root.is_symlink():
                    raise ValueError("archive root is a symlink")
                archive_root.mkdir(exist_ok=True)
                target_dir = archive_root / month
                if target_dir.is_symlink():
                    raise ValueError("archive month is a symlink")
                target_dir.mkdir(exist_ok=True)
            except (ValueError, OSError) as e:
                pending.append((p.name, f"待办：归档路径或回执无效 ({e})"))
                queue_rows.append((age, p.name, f"归档路径或回执无效 ({e})"))
                continue
            target = target_dir / p.name
            if target.is_symlink():
                pending.append((p.name, "待办：归档同名冲突"))
                queue_rows.append((age, p.name, "归档同名冲突"))
                continue
            # Hard-link is atomic and no-clobber; unlink only after link success. Same filesystem under inbox.
            try:
                if target.exists():
                    tstat = target.lstat()
                    if stat.S_ISREG(tstat.st_mode) and (tstat.st_dev, tstat.st_ino) == (source_stat.st_dev, source_stat.st_ino) and target.read_bytes() == data:
                        pstat = p.lstat()
                        if stat.S_ISREG(pstat.st_mode) and (pstat.st_dev, pstat.st_ino) == (source_stat.st_dev, source_stat.st_ino) and p.read_bytes() == data:
                            p.unlink()
                            moved.append(p.name)
                        else:
                            raise ValueError("source replaced")
                    else:
                        pending.append((p.name, "待办：归档同名冲突"))
                        queue_rows.append((age, p.name, "归档同名冲突"))
                    continue
                pstat_before_link = p.lstat()
                if not stat.S_ISREG(pstat_before_link.st_mode) or (pstat_before_link.st_dev, pstat_before_link.st_ino) != (source_stat.st_dev, source_stat.st_ino):
                    raise ValueError("source replaced before link")
                os.link(p, target, follow_symlinks=False)
                target_stat = target.lstat()
                current = p.lstat()
                current_data = p.read_bytes()
                check_receipt, check_error = parse_receipt(current_data)
                if (not stat.S_ISREG(target_stat.st_mode) or (target_stat.st_dev, target_stat.st_ino) != (source_stat.st_dev, source_stat.st_ino)
                        or target.read_bytes() != data or not stat.S_ISREG(current.st_mode) or (current.st_dev, current.st_ino) != (source_stat.st_dev, source_stat.st_ino)
                        or current_data != data or check_receipt is None or check_error):
                    target.unlink()
                    pending.append((p.name, "待办：移动前内容变化或竞争替换"))
                    queue_rows.append((age, p.name, "移动前内容变化或竞争替换"))
                    continue
                p.unlink()
                moved.append(p.name)
            except FileExistsError:
                pending.append((p.name, "待办：归档同名冲突"))
                queue_rows.append((age, p.name, "归档同名冲突"))
            except OSError as e:
                pending.append((p.name, f"待办：归档失败 ({e})"))
                queue_rows.append((age, p.name, f"归档失败 ({e})"))
            except ValueError as e:
                pending.append((p.name, f"待办：归档状态变化 ({e})"))
                queue_rows.append((age, p.name, f"归档状态变化 ({e})"))
        try:
            if __package__:
                from . import compact as compact_module
            else:
                import compact as compact_module
            compact_stats = compact_module.compact_archives(root)
            audit_errors = list(dict.fromkeys(compact_stats.get("audit_errors", [])))
            # Keep the original path even when a filename contains the report delimiter.
            path_issues = compact_stats.pop("path_issues", {})
            for rel, reason in path_issues.items():
                queue_rows.append((0, rel, f"归档审计异常：{reason}"))
            queued_errors = {f"{rel}: {reason}" for rel, reason in path_issues.items()}
            for error in audit_errors:
                if error in queued_errors:
                    continue
                rel, _, reason = error.partition(": ")
                if re.fullmatch(r"inbox/archive/\d{4}-\d{2}(?:\.zip|/[^/]+\.[mM][dD])", rel):
                    queue_rows.append((0, rel, f"归档审计异常：{reason}"))
                elif rel == "inbox/archive":
                    queue_rows.append((0, "archive", "归档目录无法读取，请检查目录后重跑 run"))
                elif rel == compact_module.AUDIT_STATE_REL:
                    queue_rows.append((0, "archive", "本机归档审计状态无法读取或保存，请检查状态文件后重跑 run"))
                else:
                    queue_rows.append((0, "archive", "归档审计异常，请查看 run 输出"))
            ordinary_errors = max(0, compact_stats.get("errors", 0) - len(audit_errors))
            if ordinary_errors:
                compact_error = f"压缩错误 {ordinary_errors} 项"
        except Exception as e:
            compact_error = f"压缩执行失败 ({type(e).__name__}: {e})"
        if compact_error:
            queue_rows.append((0, "archive", compact_error))
        try:
            update_queue(root, queue_rows)
        except (OSError, ValueError):
            queue_error = "本机待核队列无法刷新，请检查维护状态目录后重跑 run"
    oldest = max((age for age, _, _ in queue_rows), default=0)
    print(f"归档移动 {len(moved)}；原位归档 {len(stationary)}；待核/异常 {len(queue_rows)}；最老 {oldest} 天")
    for name in moved:
        print(f"已移动 inbox/{name}")
    for name in stationary:
        print(f"原位归档 inbox/{name}")
    for name, why in pending:
        print(f"{why} inbox/{name}")
    if compact_stats:
        print("归档合并 " + "；".join(f"{k}={v}" for k, v in sorted(compact_stats.items())))
    if compact_error:
        print(f"待办：{compact_error}")
    elif compact_stats.get("errors", 0):
        print("待办：归档审计异常；详情见上方 audit_errors")
    if queue_error:
        print(f"待办：{queue_error}")
    if git_conflict or queue_error or compact_error or compact_stats.get("errors", 0):
        return 2
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", help="repository root (defaults to script parent)")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("report", help="read-only status")
    sub.add_parser("run", help="archive safe, explicitly closed records")
    close = sub.add_parser("close", help="append an explicit close receipt")
    close.add_argument("file")
    group = close.add_mutually_exclusive_group(required=True)
    group.add_argument("--to")
    group.add_argument("--no-followup", action="store_true")
    new = sub.add_parser("new", help="create a cross-machine dated session note")
    new.add_argument("topic")
    args = ap.parse_args(argv)
    try:
        root = root_path(args.root)
        if args.command == "new":
            cmd_new(root, args.topic)
        elif args.command == "close":
            cmd_close(root, args.file, args.to, args.no_followup)
        elif args.command == "report":
            cmd_report(root)
        else:
            return cmd_run(root)
    except (ValueError, OSError) as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
