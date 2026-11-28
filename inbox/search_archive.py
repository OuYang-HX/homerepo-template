#!/usr/bin/env python3
"""Search shared monthly inbox archives without extracting ZIP members."""
import argparse
from collections import Counter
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
        return "缺目标", exc.relative_path
    except (OSError, ValueError, TypeError, RuntimeError):
        return "源回执失效", None
    if target is None:
        return "当时无后续", None
    rel = target.relative_to(root).as_posix()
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


def emit_match(root, query, name, payload, location, check_target):
    number = line_hit(query, text(payload))
    if query not in name and number is None:
        return False
    label = location + (f":{number}" if number else "")
    if check_target:
        status, destination = target_evidence(root, payload)
        label += f"\t{status}" + (f"\t{destination}" if destination else "")
    print(label)
    return True


def emit_archive_version(root, query, name, payload, location, check_target, versions):
    copies = versions.setdefault(name, {})
    digest = hashlib.sha256(payload).digest()
    if digest not in copies:
        matched = emit_match(root, query, name, payload, location, check_target)
        copies[digest] = (location, matched)


def scan_zip(root, query, month, path, versions, check_target=False):
    rel = path.relative_to(root).as_posix()
    if not shared(root, rel, path):
        return 0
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
                payload = archive_zip.read(info)
                archive_location = f"{rel}[条目 {position}]" if name_counts[info.filename] > 1 else rel
                emit_archive_version(root, query, member.name, payload,
                                     f"{archive_location}!{info.filename}", check_target, versions)
    except (OSError, zipfile.BadZipFile, RuntimeError, EOFError, zlib.error) as exc:
        print(f"ZIP 错误：{rel}：{exc}", file=sys.stderr)
        return 1
    return 0


def scan(root, query, check_target=False):
    if check_target:
        for path in maintain.sessions(root):
            try:
                payload = path.read_bytes()
            except FileNotFoundError:
                continue  # A concurrent run may have moved the note into the archive.
            emit_match(root, query, path.name, payload, path.relative_to(root).as_posix(), check_target)
    # Check the shared index even if the entire archive directory has disappeared.
    try:
        path_issues, unreadable = compact._archive_path_issues(root, None, ())
    except OSError:
        path_issues, unreadable = {}, True
    for path, reason in path_issues.items():
        print(f"检索范围不完整：{path}：{reason}", file=sys.stderr)
    if unreadable:
        print("检索范围不完整：无法核对 Git 索引中的共享月包", file=sys.stderr)
    errors = len(path_issues) + int(unreadable)
    archive = root / "inbox" / "archive"
    if archive.is_symlink() or not archive.is_dir():
        return errors
    entries = list(archive.iterdir())
    months = {p.name for p in entries if MONTH.fullmatch(p.name)}
    months.update(p.stem for p in entries if p.suffix == ".zip" and MONTH.fullmatch(p.stem))
    for month in sorted(months):
        if int(month[:4]) == 0 or int(month[-2:]) not in range(1, 13):
            continue
        month_dir = archive / month
        versions = {}
        if month_dir.is_dir() and not month_dir.is_symlink() and not maintain._has_symlink_ancestor(root, month_dir):
            for path in sorted(month_dir.iterdir()):
                rel = path.relative_to(root).as_posix()
                if path.suffix.lower() == ".md" and shared(root, rel, path):
                    try:
                        payload = path.read_bytes()
                    except FileNotFoundError:
                        continue  # The monthly ZIP can carry a concurrently compacted note.
                    emit_archive_version(root, query, path.name, payload, rel, check_target, versions)
        errors += scan_zip(root, query, month, archive / f"{month}.zip", versions, check_target)
        for copies in versions.values():
            if len(copies) > 1 and any(matched for _, matched in copies.values()):
                locations = "、".join(location for location, _ in copies.values())
                print(f"同名记录内容不同，请核对各版本：{locations}", file=sys.stderr)
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog="同月同名异文分别检索。ZIP 同名条目按包内顺序从 1 编号。"
                                     "“相同”只表示目标文件内容摘要与收尾时一致，不证明其中事实仍然成立。")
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
