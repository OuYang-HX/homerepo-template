"""Losslessly compact safely closed inbox archives into monthly ZIP files."""
from __future__ import annotations

from datetime import date
import argparse
import hashlib
import json
import os
import stat
from pathlib import Path
import re
import tempfile
import zipfile
import zlib

if __package__:
    from . import maintain
else:
    import maintain

MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
UNMERGED_NOTE_REASON = "散件仍有 Git 合并冲突，请核对双方后完成合并"


def _signature(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def _open_regular(path: Path):
    """Open a regular file without following a symlink, where supported."""
    before = path.lstat()
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
        raise OSError(f"not a regular non-symlink file: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    opened = os.fstat(fd)
    if not stat.S_ISREG(opened.st_mode) or _signature(before) != _signature(opened):
        os.close(fd)
        raise OSError(f"file changed while opening: {path}")
    return fd, _signature(opened)


def _assert_path_signature(path: Path, signature):
    current = path.lstat()
    if stat.S_ISLNK(current.st_mode) or not stat.S_ISREG(current.st_mode) or _signature(current) != signature:
        raise OSError(f"file changed during operation: {path}")


def _path_signature(path: Path):
    current = path.lstat()
    if stat.S_ISLNK(current.st_mode) or not stat.S_ISREG(current.st_mode):
        raise OSError(f"not a regular non-symlink file: {path}")
    return _signature(current)


def _read_regular(path: Path):
    fd, signature = _open_regular(path)
    with os.fdopen(fd, "rb") as f:
        data = f.read()
    _assert_path_signature(path, signature)
    return data, signature


def _closed_archive_candidate(root: Path, month: str, path: Path, unmerged: set[str]):
    """Return a byte snapshot and signature, or a skip/error status or visible issue reason."""
    if path.suffix.lower() != ".md":
        return None, None, "skip"
    try:
        rel = path.relative_to(root).as_posix()
        if maintain.is_private_or_ignored(root, rel):
            return None, None, "skip"
    except (OSError, ValueError):
        return None, None, "error"
    try:
        st = path.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return None, None, "skip"
        data, signature = _read_regular(path)
        receipt, error = maintain.parse_receipt(data)
        if error or receipt is None:
            return None, None, "error"
        obj, body = receipt
        if obj["closed"][:7] != month:
            return None, None, "error"
        try:
            destination = maintain.receipt_destination(root, obj)
        except maintain.MissingDestination as exc:
            # The receipt validator has already checked this path's visibility.
            if exc.relative_path not in unmerged:
                raise
            destination = root / exc.relative_path
        if destination == path:
            return None, None, "error"
        if destination is not None:
            target_rel = destination.relative_to(root).as_posix()
            if target_rel in unmerged:
                return None, None, f"收尾去向 {target_rel} 仍有 Git 合并冲突，请核对后完成合并"
        if maintain.linked_reference(root, path, unmerged) or maintain.has_relative_link(body):
            return None, None, "skip"
        return data, signature, "ok"
    except (OSError, ValueError, KeyError, TypeError):
        return None, None, "error"


def _zip_snapshot(path: Path):
    """Read and validate every member, preserving duplicate names and order."""
    fd, signature = _open_regular(path)
    with os.fdopen(fd, "rb") as source, zipfile.ZipFile(source, "r") as archive:
        if archive.testzip() is not None:
            raise zipfile.BadZipFile("CRC check failed")
        rows = []
        for info in archive.infolist():
            payload = archive.read(info)
            rows.append((info, payload, hashlib.sha256(payload).digest()))
    _assert_path_signature(path, signature)
    return rows, signature


def _verify_zip(path: Path, expected):
    fd, signature = _open_regular(path)
    with os.fdopen(fd, "rb") as source, zipfile.ZipFile(source, "r") as archive:
        if archive.testzip() is not None:
            return False
        infos = archive.infolist()
        if len(infos) != len(expected):
            return False
        for info, (_old_info, payload, digest) in zip(infos, expected):
            actual = archive.read(info)
            if info.filename != _old_info.filename or actual != payload:
                return False
            if hashlib.sha256(actual).digest() != digest:
                return False
    _assert_path_signature(path, signature)
    return True


def _audit_zip(path: Path):
    """Stream each member once; ZipExtFile verifies CRC as it reaches EOF."""
    fd, signature = _open_regular(path)
    with os.fdopen(fd, "rb") as source, zipfile.ZipFile(source, "r") as archive:
        for info in archive.infolist():
            with archive.open(info, "r") as member:
                while member.read(1024 * 1024):
                    pass
    _assert_path_signature(path, signature)


AUDIT_STATE_REL = ".local/inbox-maintenance/archive-audit.json"
AUDIT_STATE_LIMIT = 1024 * 1024
MISSING_ARCHIVE_REASON = "月包已不存在；需维护者确认删除/改名或恢复"
UNMERGED_ARCHIVE_REASON = "Git 月包冲突尚未解决，请核对两侧成员并完成合并"


def _audit_state_path(root: Path, *, create=True):
    local = root / ".local"
    if local.is_symlink():
        raise OSError("private state parent is a symlink")
    state_dir = local / "inbox-maintenance"
    if state_dir.is_symlink():
        raise OSError("private state directory is a symlink")
    if create:
        state_dir.mkdir(parents=True, exist_ok=True)
    for directory in (local, state_dir):
        if directory.exists() and not directory.is_dir():
            raise OSError("private state directory is not a regular directory")
    path = state_dir / "archive-audit.json"
    if path.is_symlink():
        raise OSError("private state file is a symlink")
    if path.exists() and not stat.S_ISREG(path.lstat().st_mode):
        raise OSError("private state path is not a regular file")
    return path


def _load_audit_state(path: Path):
    if not path.exists():
        return {"version": 1, "last_day": None, "last_month": None, "errors": []}
    fd, signature = _open_regular(path)
    with os.fdopen(fd, "rb") as f:
        raw = f.read(AUDIT_STATE_LIMIT + 1)
    _assert_path_signature(path, signature)
    if len(raw) > AUDIT_STATE_LIMIT:
        raise ValueError("audit state exceeds size limit")
    state = json.loads(raw.decode("utf-8"))
    if (not isinstance(state, dict) or state.get("version") != 1
            or not isinstance(state.get("errors"), list)
            or len(state["errors"]) > 4096):
        raise ValueError("invalid audit state schema")
    last_day = state.get("last_day")
    last_month = state.get("last_month")
    if last_day is not None:
        try:
            if date.fromisoformat(last_day).isoformat() != last_day:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError("invalid audit state date") from None
    if last_month is not None and (not isinstance(last_month, str) or not _valid_past_month(last_month, "9999-99")):
        raise ValueError("invalid audit state month cursor")
    for item in state["errors"]:
        if (not isinstance(item, dict) or not isinstance(item.get("path"), str)
                or not isinstance(item.get("reason"), str)):
            raise ValueError("invalid audit error entry")
        rel = item["path"]
        parts = Path(rel).parts
        if (len(parts) != 3 or parts[:2] != ("inbox", "archive")
                or not parts[2].endswith(".zip")
                or not _valid_past_month(parts[2][:-4], "9999-99")
                or len(item["reason"]) > 4096):
            raise ValueError("invalid audit error path or reason")
    return state


def _save_audit_state(path: Path, state):
    payload = (json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    if len(payload) > AUDIT_STATE_LIMIT:
        raise ValueError("audit state exceeds size limit")
    if path.is_symlink():
        raise OSError("private state file became a symlink")
    if path.exists():
        fd, signature = _open_regular(path)
        with os.fdopen(fd, "rb") as f:
            existing = f.read(AUDIT_STATE_LIMIT + 1)
        _assert_path_signature(path, signature)
        if existing == payload:
            return
    fd, temp_name = tempfile.mkstemp(prefix=".archive-audit-", dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        if path.is_symlink():
            raise OSError("private state file became a symlink")
        os.replace(temp, path)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def _valid_past_month(month: str, current_month: str | None):
    if not MONTH_RE.fullmatch(month) or (current_month is not None and month >= current_month):
        return False
    try:
        return date.fromisoformat(month + "-01").isoformat()[:7] == month
    except ValueError:
        return False


def _zip_months(root: Path, archive_root: Path, current_month: str):
    candidates = {}
    if archive_root.is_symlink() or not archive_root.is_dir():
        return candidates
    for entry in archive_root.iterdir():
        if not entry.name.endswith(".zip") or entry.is_symlink():
            continue
        month = entry.name[:-4]
        if not _valid_past_month(month, current_month):
            continue
        try:
            rel = entry.relative_to(root).as_posix()
            if maintain.is_private_or_ignored(root, rel):
                continue
            if not stat.S_ISREG(entry.lstat().st_mode):
                continue
            candidates[month] = entry
        except (OSError, ValueError):
            continue
    return candidates


def _visible_archive_path(root: Path, rel: str, current_month: str | None):
    match = re.fullmatch(r"inbox/archive/(\d{4}-\d{2})\.zip", rel)
    return (match is not None and _valid_past_month(match[1], current_month)
            and not maintain.is_private_or_ignored(root, rel))


def _archive_path_issues(root: Path, current_month: str | None, recorded_paths):
    """Identify missing or unmerged visible packages, with an optional exclusive month cutoff."""
    git_state = maintain._git_state(root)
    paths = set(recorded_paths)
    unmerged = set()
    if git_state is None:
        raise OSError("Git index location unavailable")
    if git_state:
        result = maintain._git(root, "ls-files", "--stage", "-z", "--", ":(glob)inbox/archive/*.zip")
        if result.returncode:
            raise OSError("Git index listing unavailable")
        for entry in result.stdout.split(b"\0"):
            if not entry:
                continue
            metadata, name = entry.split(b"\t", 1)
            mode, _, stage = metadata.split()
            rel = os.fsdecode(name)
            if stage != b"0":
                unmerged.add(rel)
                paths.add(rel)
            elif mode.startswith(b"100"):
                paths.add(rel)

    if not paths:
        return {}, False
    archive_root = root / "inbox" / "archive"
    if maintain._has_symlink_ancestor(root, archive_root):
        raise OSError("archive directory may not traverse symlinks")
    issues = {}
    unreadable = False
    for rel in sorted(paths):
        if not _visible_archive_path(root, rel, current_month):
            continue
        if rel in unmerged:
            issues[rel] = UNMERGED_ARCHIVE_REASON
            continue
        try:
            info = (root / rel).lstat()
        except (FileNotFoundError, NotADirectoryError):
            issues[rel] = MISSING_ARCHIVE_REASON
        except OSError:
            unreadable = True
        else:
            if not stat.S_ISREG(info.st_mode):
                issues[rel] = MISSING_ARCHIVE_REASON
    return issues, unreadable


def verify_all_archives(root: Path) -> tuple[int, list[str]]:
    """Read-only full verification of visible historical monthly ZIPs."""
    root = Path(root).resolve()
    if (root / "inbox").is_symlink() or not (root / "inbox").is_dir():
        return 0, ["inbox: regular directory is unavailable"]
    archive_root = root / "inbox" / "archive"
    current_month = date.today().strftime("%Y-%m")
    errors = []
    recorded_paths = []
    try:
        state = _load_audit_state(_audit_state_path(root, create=False))
        recorded_paths = [item["path"] for item in state["errors"]]
    except (OSError, ValueError):
        errors.append("本机归档审计状态无法安全读取")
    try:
        path_issues, unreadable = _archive_path_issues(root, current_month, recorded_paths)
    except OSError:
        path_issues, unreadable = {}, True
    errors.extend(f"{rel}: {reason}" for rel, reason in sorted(path_issues.items()))
    if unreadable:
        errors.append("inbox/archive: 无法核对已知月包是否缺失")
    try:
        months = _zip_months(root, archive_root, current_month)
    except OSError as exc:
        return 0, errors + [f"inbox/archive: {type(exc).__name__}: {exc}"]
    for month, path in sorted(months.items()):
        rel = path.relative_to(root).as_posix()
        try:
            _audit_zip(path)
        except (OSError, zipfile.BadZipFile, RuntimeError, ValueError, EOFError, zlib.error, NotImplementedError) as exc:
            errors.append(f"{rel}: {exc}")
    return len(months), errors


def _compact_month(root: Path, month_dir: Path, month: str, counts: dict, zip_checked, unmerged, path_issues):
    archive_dir = month_dir.parent
    zip_path = archive_dir / f"{month}.zip"
    try:
        if maintain.is_private_or_ignored(root, zip_path.relative_to(root).as_posix()):
            counts["errors"] += 1
            return
    except (OSError, ValueError):
        counts["errors"] += 1
        return
    originals: list[tuple[Path, bytes, tuple[int, int, int, int]]] = []
    for path in sorted(month_dir.iterdir(), key=lambda p: p.name):
        if path.is_symlink() or not path.is_file() or path.suffix.lower() != ".md":
            continue
        if path.relative_to(root).as_posix() in path_issues:
            counts["skipped"] += 1
            continue
        data, signature, status = _closed_archive_candidate(root, month, path, unmerged)
        if status == "error":
            counts["errors"] += 1
            continue
        if status != "ok":
            if status != "skip":
                path_issues[path.relative_to(root).as_posix()] = status
            counts["skipped"] += 1
            continue
        originals.append((path, data, signature))
    if not originals:
        try:
            month_dir.rmdir()
        except OSError:
            pass
        return

    try:
        if zip_path.is_symlink() or (zip_path.exists() and not zip_path.is_file()):
            raise zipfile.BadZipFile("monthly ZIP path is not a regular file")
        if zip_path.exists():
            if zip_checked is not None:
                zip_checked.add(month)
            rows, old_zip_signature = _zip_snapshot(zip_path)
        else:
            rows, old_zip_signature = [], None
        existing: dict[str, list[bytes]] = {}
        for info, payload, _digest in rows:
            existing.setdefault(info.filename, []).append(payload)

        add: list[tuple[Path, bytes]] = []
        removable: list[tuple[Path, bytes, tuple[int, int, int, int]]] = []
        for path, data, source_signature in originals:
            members = existing.get(path.name, [])
            if members:
                if all(member == data for member in members):
                    # A prior run may have published the ZIP and stopped before unlinking.
                    removable.append((path, data, source_signature))
                else:
                    counts["skipped"] += 1
                    counts["errors"] += 1
                continue
            add.append((path, data))
            removable.append((path, data, source_signature))

        expected = list(rows)
        expected.extend((zipfile.ZipInfo(path.name), data, hashlib.sha256(data).digest()) for path, data in add)
        if add:
            fd, temp_name = tempfile.mkstemp(prefix=f".{month}.", suffix=".tmp.zip", dir=archive_dir)
            temp_path = Path(temp_name)
            try:
                temp_identity = _signature(os.fstat(fd))[:2]
                with os.fdopen(fd, "w+b") as temp_file:
                    with zipfile.ZipFile(temp_file, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                        for info, payload, _digest in rows:
                            archive.writestr(info, payload)
                        for path, data in add:
                            archive.writestr(path.name, data)
                    temp_file.flush()
                    os.fsync(temp_file.fileno())
                temp_signature = _path_signature(temp_path)
                if temp_signature[:2] != temp_identity:
                    raise OSError("temporary ZIP path changed while writing")
                if not _verify_zip(temp_path, expected):
                    raise zipfile.BadZipFile("temporary ZIP verification failed")
                # Refuse to publish over a monthly ZIP that changed after snapshot.
                current_zip_signature = None
                if zip_path.exists() or zip_path.is_symlink():
                    current_zip_signature = _path_signature(zip_path)
                if current_zip_signature != old_zip_signature:
                    raise OSError("monthly ZIP changed during compaction")
                _assert_path_signature(temp_path, temp_signature)
                if old_zip_signature is None:
                    # A hard link publishes atomically without clobbering a concurrent creator.
                    os.link(temp_path, zip_path)
                    temp_path.unlink()
                else:
                    os.replace(temp_path, zip_path)
                counts["packed"] += len(add)
            finally:
                try:
                    temp_path.unlink()
                except FileNotFoundError:
                    pass
        elif zip_path.exists():
            if zip_checked is not None:
                zip_checked.add(month)
            if not _verify_zip(zip_path, rows):
                raise zipfile.BadZipFile("existing ZIP verification failed")

        # Do not remove source bytes unless the published ZIP contains the exact member.
        published, published_signature = _zip_snapshot(zip_path)
        if zip_checked is not None:
            zip_checked.add(month)
        if not add and published_signature != old_zip_signature:
            raise OSError("monthly ZIP changed before source removal")
        published_by_name: dict[str, list[bytes]] = {}
        for info, payload, _digest in published:
            published_by_name.setdefault(info.filename, []).append(payload)
        for path, data, source_signature in removable:
            try:
                _assert_path_signature(zip_path, published_signature)
                current_data, current_signature = _read_regular(path)
                if (current_signature != source_signature or current_data != data or
                        data not in published_by_name.get(path.name, [])):
                    counts["skipped"] += 1
                    counts["errors"] += 1
                    continue
                _assert_path_signature(path, source_signature)
                path.unlink()
                counts["removed"] += 1
            except OSError:
                counts["errors"] += 1
        try:
            month_dir.rmdir()
        except OSError:
            pass
    except (OSError, zipfile.BadZipFile, RuntimeError, ValueError, EOFError, zlib.error, NotImplementedError) as exc:
        counts["errors"] += 1
        if zip_checked is not None and month in zip_checked:
            rel = zip_path.relative_to(root).as_posix()
            counts["audit_errors"].append(f"{rel}: {str(exc) or type(exc).__name__}")
        # Originals are intentionally left in place on every archive or I/O error.


def compact_archives(root: Path) -> dict[str, int | list[str] | dict[str, str]]:
    """Compact eligible past-month archives; caller must hold maintain.locked(root).

    The private cursor tracks the last audited month and unresolved errors.
    Archive contents and receipts are the source of truth for compaction.
    """
    root = Path(root).resolve()
    inbox_root = root / "inbox"
    archive_root = inbox_root / "archive"
    counts = {"months": 0, "packed": 0, "removed": 0, "skipped": 0, "errors": 0,
              "audited": 0, "audit_errors": []}
    today = date.today()
    current_month = today.strftime("%Y-%m")
    # Load existing errors before compaction so a missing old package cannot be
    # mistaken for an empty month and replaced with only the remaining loose files.
    state_path = None
    state = None
    try:
        state_path = _audit_state_path(root)
        state = _load_audit_state(state_path)
    except (OSError, ValueError) as exc:
        counts["errors"] += 1
        counts["audit_errors"].append(f"{AUDIT_STATE_REL}: 状态无法安全读取或写入 ({exc})")
    recorded_paths = [item["path"] for item in state["errors"]] if state is not None else []
    index_available = True
    path_issues = {}
    try:
        path_issues, unreadable = _archive_path_issues(root, current_month, recorded_paths)
        unmerged = maintain._unmerged_paths(root)
        # A maintainer may have removed the worktree copy before staging a resolution.
        for rel in unmerged:
            path = Path(rel)
            parts = path.parts
            if (len(parts) == 4 and parts[:2] == ("inbox", "archive") and path.suffix.lower() == ".md"
                    and _valid_past_month(parts[2], current_month)
                    and not maintain._has_symlink_ancestor(root, root / path)
                    and not maintain.is_private_or_ignored(root, rel)):
                path_issues[rel] = UNMERGED_NOTE_REASON
    except OSError:
        index_available = False
        unreadable = True
    if unreadable:
        counts["errors"] += 1
        counts["audit_errors"].append("inbox/archive: 无法核对已知月包是否缺失")

    archive_available = not inbox_root.is_symlink() and not archive_root.is_symlink() and archive_root.is_dir()
    archive_scan_failed = False
    try:
        entries = list(archive_root.iterdir()) if archive_available else []
    except OSError as exc:
        entries = []
        archive_scan_failed = True
        counts["errors"] += 1
        counts["audit_errors"].append(f"inbox/archive: {type(exc).__name__}: {exc}")
    zip_checked = set()
    for month_dir in sorted(entries, key=lambda p: p.name):
        month = month_dir.name
        if not _valid_past_month(month, current_month) or month_dir.is_symlink() or not month_dir.is_dir():
            continue
        if not index_available or f"inbox/archive/{month}.zip" in path_issues:
            continue
        counts["months"] += 1
        try:
            _compact_month(root, month_dir, month, counts, zip_checked, unmerged, path_issues)
        except (OSError, zipfile.BadZipFile, RuntimeError, ValueError, EOFError, zlib.error, NotImplementedError):
            counts["errors"] += 1

    if state is not None:
        candidates = {}
        if not archive_scan_failed:
            try:
                candidates = {m: p for m, p in _zip_months(root, archive_root, current_month).items()
                              if m not in zip_checked and f"inbox/archive/{m}.zip" not in path_issues}
            except OSError as exc:
                counts["errors"] += 1
                counts["audit_errors"].append(f"inbox/archive: {type(exc).__name__}: {exc}")
        failed_paths = {}
        for rendered in counts["audit_errors"]:
            rel, _, reason = rendered.partition(": ")
            if rel.startswith("inbox/archive/"):
                failed_paths[rel] = reason
        checked_paths = {f"inbox/archive/{m}.zip" for m in zip_checked}
        for item in state["errors"][:]:
            if item["path"] in checked_paths and item["path"] not in failed_paths:
                state["errors"].remove(item)
        for rel, reason in failed_paths.items():
            state["errors"] = [item for item in state["errors"] if item["path"] != rel]
            state["errors"].append({"path": rel, "reason": reason})
        # Include a ZIP in a retained month directory when compaction had only
        # pinned/skipped source files and therefore never opened that package.
        today_key = today.isoformat()
        if candidates and state.get("last_day") != today_key:
            months = sorted(candidates)
            last = state.get("last_month")
            next_month = next((m for m in months if isinstance(last, str) and m > last), months[0])
            zip_path = candidates[next_month]
            counts["audited"] = 1
            try:
                _audit_zip(zip_path)
                state["errors"] = [item for item in state["errors"] if item["path"] != zip_path.relative_to(root).as_posix()]
            except (OSError, zipfile.BadZipFile, RuntimeError, ValueError, EOFError, zlib.error, NotImplementedError) as exc:
                rel = zip_path.relative_to(root).as_posix()
                state["errors"] = [item for item in state["errors"] if item["path"] != rel]
                state["errors"].append({"path": rel, "reason": str(exc) or type(exc).__name__})
            state["last_day"] = today_key
            state["last_month"] = next_month
        # Keep disappearance visible until explicit repair/disposition; absence
        # alone cannot prove that a previously corrupt shared package is healthy.
        for item in state["errors"]:
            if path_issues.get(item["path"]) == MISSING_ARCHIVE_REASON:
                item["reason"] = MISSING_ARCHIVE_REASON
        try:
            _save_audit_state(state_path, state)
        except (OSError, ValueError) as exc:
            counts["errors"] += 1
            counts["audit_errors"].append(f"{AUDIT_STATE_REL}: 状态无法安全保存 ({exc})")
        # The final list is a stable contract for maintain.run and its queue.
        counts["audit_errors"] = sorted(set(counts["audit_errors"] +
                                              [f"{item['path']}: {item['reason']}" for item in state["errors"]
                                               if item["path"] not in path_issues
                                               and _visible_archive_path(root, item["path"], current_month)]))
        unique_audit = set(counts["audit_errors"])
        non_zip_audit = {item for item in unique_audit if not re.match(r"^inbox/archive/\d{4}-\d{2}\.zip:", item)}
        ordinary_errors = max(0, counts["errors"] - len(failed_paths) - len(non_zip_audit))
        counts["errors"] = ordinary_errors + len(unique_audit)
    indexed_errors = {f"{rel}: {reason}" for rel, reason in path_issues.items()}
    counts["errors"] += len(indexed_errors.difference(counts["audit_errors"]))
    counts["audit_errors"] = sorted(set(counts["audit_errors"]) | indexed_errors)
    if path_issues:
        counts["path_issues"] = path_issues
    return counts


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read-only monthly inbox archive verification")
    parser.add_argument("--root", default=".", help="repository root (defaults to current directory)")
    parser.add_argument("--verify-all", action="store_true", help="verify every visible historical monthly ZIP")
    args = parser.parse_args(argv)
    if not args.verify_all:
        parser.error("choose --verify-all")
    root = Path(args.root).resolve()
    if (root / "inbox").is_symlink() or not (root / "inbox").is_dir():
        parser.error("root must contain a regular inbox/ directory")
    checked, errors = verify_all_archives(root)
    print(f"已检查 {checked} 个可见历史月包，错误 {len(errors)} 项")
    for error in errors:
        print(error)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
