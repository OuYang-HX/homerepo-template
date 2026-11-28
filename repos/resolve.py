#!/usr/bin/env python3
"""Resolve a Home Repo project ID to a verified local execution directory."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
INDEX = REPO_ROOT / "repos" / "README.md"
LOCAL_PATHS = REPO_ROOT / ".local" / "project-paths.json"
LEGACY_LOCAL_PATHS = REPO_ROOT / "local" / "project-paths.json"


class ResolveError(Exception):
    pass


def read_json(path, label):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ResolveError("cannot read %s: %s" % (label, exc))


HEADERS = ["项目 ID", "目标", "执行机器", "工作目录", "类型", "仓库来源"]

def markdown_cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def read_catalog():
    """Read the routing catalog from its Markdown table."""
    if not INDEX.exists():
        raise ResolveError("project index is missing; copy repos/examples/projects.example.md to repos/README.md and add a confirmed project (see repos/examples/README.md)")
    try:
        lines = INDEX.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise ResolveError("cannot read project index: %s" % exc)
    projects = {}
    table_found = False
    for i, line in enumerate(lines):
        if markdown_cells(line) != HEADERS:
            continue
        if i + 1 >= len(lines):
            raise ResolveError("project index table has no separator line")
        separators = markdown_cells(lines[i + 1])
        if len(separators) != len(HEADERS) or any(not x or any(c not in ":-" for c in x) or "-" not in x for x in separators):
            raise ResolveError("project index table has no valid separator line")
        table_found = True
        for row in lines[i + 2:]:
            cells = markdown_cells(row)
            if len(cells) != len(HEADERS):
                if not row.lstrip().startswith("|"):
                    break
                raise ResolveError("malformed project index row: %s" % row)
            if any("`" in x for x in cells):
                raise ResolveError("project index cells must be plain text")
            pid, target, machine, path, kind, remote = cells
            if not pid or not target or not machine or not path.startswith("~/"):
                raise ResolveError("invalid project index row: %s" % row)
            clean_home_relative(path[2:])
            if kind not in ("git", "directory"):
                raise ResolveError("unsupported project kind: %s" % kind)
            key = pid.casefold()
            entry = projects.setdefault(key, {"id": pid, "targets": {}})
            if target in entry["targets"]:
                raise ResolveError("duplicate target %s for project %s" % (target, pid))
            entry["targets"][target] = {"machine": machine, "path": path,
                                         "kind": kind, "remote": remote}
        break
    if not table_found:
        raise ResolveError("project index table not found")
    return projects


def project_from_index(projects, project_id):
    entry = projects.get(project_id.casefold())
    if entry is None:
        raise ResolveError("unknown project ID: %s" % project_id)
    return entry


def clean_home_relative(value):
    """Accept a clean relative path; reject traversal and empty/dot paths."""
    p = Path(value)
    if p.anchor or not p.parts or ".." in p.parts:
        raise ResolveError("path must be absolute or a clean home-relative path")
    return p


def configured_path(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ResolveError("%s must be a non-empty path" % label)
    if any(character in value for character in ("\n", "\r", "\0")):
        raise ResolveError("%s contains an invalid character" % label)
    p = Path(value)
    if p.is_absolute():
        return p
    if value == "~":
        return Path.home()
    if value.startswith("~/"):
        return Path.home() / clean_home_relative(value[2:])
    if value.startswith("~"):
        raise ResolveError("only ~/ is supported for home expansion")
    return Path.home() / clean_home_relative(value)


def resolve(project_id, target=None):
    entry = project_from_index(read_catalog(), project_id)
    targets = entry["targets"]
    # Keep existing machine-local overrides usable after the private directory
    # moved; the new location wins when both files exist.
    local_path = LOCAL_PATHS if LOCAL_PATHS.exists() else LEGACY_LOCAL_PATHS
    local = read_json(local_path, "local project paths")
    local_projects = local.get("projects", {}) if isinstance(local, dict) else None
    if not isinstance(local_projects, dict):
        raise ResolveError("local project paths must contain a projects object")
    local_entry = local_projects.get(project_id)
    if local_entry is None:
        local_entry = next((v for k, v in local_projects.items()
                            if isinstance(k, str) and k.casefold() == project_id.casefold()), None)
    if local_entry is not None and not isinstance(local_entry, dict):
        raise ResolveError("local paths for %s must be a targets object" % project_id)
    local_targets = local_entry or {}

    target_name = target or next(iter(targets))
    if target_name not in targets and target_name not in local_targets:
        raise ResolveError("unknown target %s for project %s" % (target_name, project_id))

    value = local_targets.get(target_name, targets.get(target_name, {}).get("path"))

    candidate = configured_path(value, "target path")
    try:
        path = candidate.resolve(strict=True)
    except FileNotFoundError:
        raise ResolveError("target is missing on this machine: %s" % candidate)
    except (OSError, RuntimeError) as exc:
        raise ResolveError("cannot resolve target %s: %s" % (candidate, exc))
    if not path.is_dir():
        raise ResolveError("target is not a directory: %s" % path)

    kind = targets.get(target_name, next(iter(targets.values())))["kind"]
    if kind == "git":
        # Hooks and other Git callers can export their own repository location.
        # Let Git discover the worktree from the indexed path instead.
        git_env = os.environ.copy()
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_IMPLICIT_WORK_TREE"):
            git_env.pop(name, None)
        try:
            proc = subprocess.run(
                ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                env=git_env, check=False,
            )
        except OSError as exc:
            raise ResolveError("cannot run git: %s" % exc)
        if proc.returncode != 0:
            raise ResolveError("target is not a Git working tree: %s" % path)
        try:
            git_root = Path(proc.stdout.rstrip("\r\n")).resolve(strict=True)
        except OSError:
            raise ResolveError("Git returned an invalid working-tree root")
        if git_root != path:
            raise ResolveError("target is nested inside a Git working tree; expected root %s" % git_root)
    elif kind != "directory":
        raise ResolveError("unsupported project kind: %s" % kind)

    return str(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", help="project ID from repos/README.md")
    parser.add_argument("--target", help="named target (defaults to default_target)")
    parser.add_argument("--route", action="store_true", help="print indexed machine and path without local validation")
    args = parser.parse_args()
    try:
        if args.route:
            entry = project_from_index(read_catalog(), args.project)
            target_name = args.target or next(iter(entry["targets"]))
            route = entry["targets"].get(target_name)
            if route is None:
                raise ResolveError("unknown target %s for project %s" % (target_name, args.project))
            print("%s\t%s" % (route["machine"], route["path"]))
        else:
            print(resolve(args.project, args.target))
        return 0
    except ResolveError as exc:
        print("resolve: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
