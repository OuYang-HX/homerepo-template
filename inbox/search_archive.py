#!/usr/bin/env python3
"""Search shared monthly inbox archives without extracting ZIP members."""
import argparse
from collections import Counter, defaultdict
import hashlib
import re
import stat
import sys
import zipfile
import zlib
from pathlib import PurePosixPath

if __package__:
    from . import compact, maintain
else:
    import compact
    import maintain

MONTH = re.compile(r"\d{4}-\d{2}\Z")
SOURCE_CONFLICT = "源文件有未合并的 Git 版本，请核对各侧"
TARGET_CONFLICT = "目标有未合并的 Git 版本，请核对两侧"
SOURCE_INDEX_UNKNOWN = "无法核对源文件的 Git 冲突状态"
TARGET_INDEX_UNKNOWN = "无法核对目标的 Git 冲突状态"
ZIP_READ_ERRORS = (OSError, zipfile.BadZipFile, RuntimeError, EOFError, zlib.error)


def shared(root, rel, path):
    return (
        not path.is_symlink()
        and path.is_file()
        and not maintain._has_symlink_ancestor(root, path)
        and not maintain.is_private_or_ignored(root, rel)
    )


def text(data):
    # Keep line numbers and any later corrections, even after a second receipt.
    lines = data.decode("utf-8", errors="replace").splitlines()
    return "\n".join("" if line.startswith("<!-- inbox-maintain:v1:") else line for line in lines)


def line_hit(query, text_value):
    return next((n for n, line in enumerate(text_value.splitlines(), 1) if query in line), None)


def source_index_issues(root, check_target):
    scope = "inbox" if check_target else "inbox/archive"
    try:
        conflicts = maintain._unmerged_paths(root, scope)
    except OSError:
        return {scope: SOURCE_INDEX_UNKNOWN}
    issues = {}
    for rel in conflicts:
        path = PurePosixPath(rel)
        if path.suffix.lower() != ".md" or path.name.startswith(".") or path.name.lower() == "readme.md":
            continue
        parents = path.parts[:-1]
        top = check_target and parents == ("inbox",)
        loose = (len(parents) == 3 and parents[:2] == ("inbox", "archive")
                 and compact._valid_past_month(parents[2], None))
        if not (top or loose):
            continue
        if not maintain.is_private_or_ignored(root, rel) and not maintain._has_symlink_ancestor(root, root / rel):
            issues[rel] = SOURCE_CONFLICT
    return issues


def markdown_versions(root, path, issues):
    """Include regular merge sides for a visible source, grouping identical versions."""
    rel = path.relative_to(root).as_posix()
    conflicted = issues.get(rel) == SOURCE_CONFLICT
    if maintain._has_symlink_ancestor(root, path) or maintain.is_private_or_ignored(root, rel):
        return
    versions = defaultdict(list)
    failures = []
    try:
        data, _ = compact._read_regular(path)
    except FileNotFoundError:
        pass  # A conflict side can still exist, or a concurrent run may have archived the file.
    except OSError:
        failures.append("工作树原件无法读取")
    else:
        if not conflicted:
            yield rel, data
            return
        versions[data].append("工作树")
    if conflicted:
        try:
            for stage, data in maintain._merge_side_blobs(root, rel):
                versions[data].append(f"Git 阶段 {stage}")
        except OSError:
            failures.append("Git 冲突侧无法完整读取")
    if failures:
        issues[rel] = "，".join(([SOURCE_CONFLICT] if conflicted else []) + failures)
    for data, origins in versions.items():
        yield f"{rel}[{'、'.join(origins)}]", data


def target_evidence(root, data):
    """Return a safe, shared target path and a cautious comparison label."""
    receipt, error = maintain.parse_receipt(data)
    if error:
        return "源回执失效", None
    if receipt is None:
        return "源回执无", None
    obj, _body = receipt
    try:
        target = maintain.receipt_destination(root, obj)
    except maintain.MissingDestination as exc:
        target, rel = None, exc.relative_path
    except (OSError, ValueError, TypeError, RuntimeError):
        return "源回执失效", None
    else:
        if target is None:
            return "当时无后续", None
        rel = target.relative_to(root).as_posix()
    try:
        if maintain._unmerged_paths(root, rel):
            return TARGET_CONFLICT, rel
    except OSError:
        return TARGET_INDEX_UNKNOWN, rel
    if target is None:
        return "缺目标", rel
    target_hash = obj.get("target_sha256")
    if target_hash is None:
        return "旧回执未保存版本", rel
    try:
        current_hashes = maintain._receipt_target_digests(root, target)
    except FileNotFoundError:
        return "缺目标", rel
    except OSError:
        return "目标无法核对请复核", None
    if current_hashes.matches(target_hash, obj.get("target_sha256_lf")):
        return "相同", rel
    return "目标已改请复核具体事实", rel


def emit_match(root, query, name, payload, location, check_target, issues, source):
    number = line_hit(query, text(payload))
    if query not in name and number is None:
        return False
    label = location + (f":{number}" if number else "")
    if check_target:
        if source in issues or issues.get("inbox") == SOURCE_INDEX_UNKNOWN:
            status, destination = issues.get(source, SOURCE_INDEX_UNKNOWN), None
        else:
            status, destination = target_evidence(root, payload)
            if status in (TARGET_CONFLICT, TARGET_INDEX_UNKNOWN):
                issues[destination] = status
        label += f"\t{status}" + (f"\t{destination}" if destination else "")
    print(label)
    return True


def emit_archive_version(name, payload, location, versions, emit, source=None):
    copies = versions.setdefault(name, {})
    digest = hashlib.sha256(payload).digest()
    if digest not in copies:
        matched = emit(name, payload, location, source)
        copies[digest] = (location, matched)


def scan_zip(root, month, path, versions, emit):
    rel = path.relative_to(root).as_posix()
    if not shared(root, rel, path):
        return 0
    errors = 0
    try:
        with zipfile.ZipFile(path) as archive_zip:
            members = archive_zip.infolist()
            name_counts = Counter(info.filename for info in members)
            for position, info in enumerate(members, 1):
                member = PurePosixPath(info.filename)
                if (len(member.parts) != 1 or member.name.startswith(".") or member.suffix.lower() != ".md" or
                        member.name.lower() == "readme.md" or stat.S_ISLNK(info.external_attr >> 16)):
                    continue
                if maintain.is_private_or_ignored(root, f"inbox/archive/{month}/{member.name}"):
                    continue
                archive_location = f"{rel}[条目 {position}]" if name_counts[info.filename] > 1 else rel
                location = f"{archive_location}!{info.filename}"
                try:
                    payload = archive_zip.read(info)
                except ZIP_READ_ERRORS as exc:
                    print(f"ZIP 条目无法读取：{location}（{type(exc).__name__}）", file=sys.stderr)
                    errors += 1
                    continue
                emit_archive_version(member.name, payload, location, versions, emit, source=rel)
    except ZIP_READ_ERRORS as exc:
        print(f"ZIP 错误：{rel}：{exc}", file=sys.stderr)
        return 1
    return errors


def scan(root, query, check_target=False):
    issues = source_index_issues(root, check_target)
    conflicts_by_dir = defaultdict(set)
    for rel, reason in issues.items():
        if reason == SOURCE_CONFLICT:
            path = root / rel
            conflicts_by_dir[path.parent].add(path)

    def emit(name, payload, location, source=None):
        return emit_match(root, query, name, payload, location, check_target, issues, source or location)

    if check_target:
        top = set(maintain.sessions(root)) | conflicts_by_dir[root / "inbox"]
        for path in sorted(top):
            for location, payload in markdown_versions(root, path, issues):
                emit(path.name, payload, location, path.relative_to(root).as_posix())
    # Check the shared index even if the entire archive directory has disappeared.
    try:
        path_issues, unreadable = compact._archive_path_issues(root, None, ())
    except OSError:
        path_issues, unreadable = {}, True
    issues.update(path_issues)
    if unreadable:
        print("检索范围不完整：无法核对 Git 索引中的共享月包", file=sys.stderr)
    errors = int(unreadable)
    archive = root / "inbox" / "archive"
    entries = list(archive.iterdir()) if not archive.is_symlink() and archive.is_dir() else []
    months = {p.name for p in entries if MONTH.fullmatch(p.name)}
    months.update(p.stem for p in entries if p.suffix == ".zip" and MONTH.fullmatch(p.stem))
    months.update(directory.name for directory in conflicts_by_dir if directory.parent == archive)
    for month in sorted(months):
        if int(month[:4]) == 0 or int(month[-2:]) not in range(1, 13):
            continue
        month_dir = archive / month
        versions = {}
        loose = conflicts_by_dir[month_dir]
        if month_dir.is_dir() and not month_dir.is_symlink() and not maintain._has_symlink_ancestor(root, month_dir):
            for path in month_dir.iterdir():
                rel = path.relative_to(root).as_posix()
                if path.suffix.lower() == ".md" and shared(root, rel, path):
                    loose.add(path)
        for path in sorted(loose):
            for location, payload in markdown_versions(root, path, issues):
                emit_archive_version(path.name, payload, location, versions, emit,
                                     source=path.relative_to(root).as_posix())
        errors += scan_zip(root, month, archive / f"{month}.zip", versions, emit)
        for copies in versions.values():
            if len(copies) > 1 and any(matched for _, matched in copies.values()):
                locations = "、".join(location for location, _ in copies.values())
                print(f"同名记录内容不同，请核对各版本：{locations}", file=sys.stderr)
    for path, reason in sorted(issues.items()):
        if reason == SOURCE_CONFLICT:
            print(f"{path}：{reason}（已检索可读的工作树及 Git 阶段 2、3）", file=sys.stderr)
        else:
            print(f"检索范围不完整：{path}：{reason}", file=sys.stderr)
    return errors + len(issues)


def main(argv=None):
    parser = argparse.ArgumentParser(description="在共享月目录和 ZIP 中查文件名或正文。"
                                     "查顶层原件（含原位归档）请加 --check-target。",
                                     epilog="同月同名异文分别检索。ZIP 同名条目按包内顺序从 1 编号。"
                                     "Markdown 冲突分别查工作树与 Git 阶段 2、3，相同字节合列来源。"
                                     "冲突月包仅读工作树，仍有冲突或缺失时返回非零。"
                                     "“相同”只表示目标文件内容摘要与收尾时一致。")
    parser.add_argument("query", help="正文或原文件名中的检索词")
    parser.add_argument("--root", help="Home Repo 根目录")
    parser.add_argument("--check-target", action="store_true", help="连同顶层共享笔记一起检索，并核对匹配记录的收尾目标")
    args = parser.parse_args(argv)
    try:
        errors = scan(maintain.root_path(args.root), args.query, args.check_target)
    except (OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
