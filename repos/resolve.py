#!/usr/bin/env python3
"""Resolve a Home Repo project ID to a verified local execution directory."""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit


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


def indexed_target(project_id, target):
    targets = project_from_index(read_catalog(), project_id)["targets"]
    name = next(iter(targets)) if target is None else target
    if name not in targets:
        raise ResolveError("unknown target %s for project %s" % (name or "(empty)", project_id))
    return name, targets[name]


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


def remote_identity(url):
    """Compare hosted Git URLs across HTTPS, SSH and SCP-style SSH syntax."""
    if any(character.isspace() or ord(character) < 32 for character in url):
        return None
    if "://" not in url:
        # Git also accepts [user@]host:owner/repo for SSH remotes.
        scp = re.fullmatch(r"(?:[^/@:]+@)?([\w.-]+):([^:]+)", url)
        if scp is None:
            return None
        url = "ssh://%s/%s" % (scp[1], scp[2].lstrip("/"))
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        return None
    default_ports = {"https": 443, "ssh": 22}
    if not host or parsed.scheme not in default_ports or parsed.query or parsed.fragment:
        return None
    if not re.fullmatch(r"[a-z0-9.-]+", host):
        return None
    path = re.sub(r"\.git$", "", parsed.path[1:].rstrip("/"))
    parts = path.split("/")
    if len(parts) < 2 or any(
        part in (".", "..") or not re.fullmatch(r"[\w.-]+", part) for part in parts
    ):
        return None
    if host == "github.com":
        path = path.casefold()
    endpoint = None if port in (None, default_ports[parsed.scheme]) else (parsed.scheme, port)
    return host, endpoint, path


def run_git(path, env, *args):
    try:
        return subprocess.run(
            ["git", "-C", str(path), *args], capture_output=True,
            text=True, errors="replace", env=env, check=False,
        )
    except OSError as exc:
        raise ResolveError("cannot run git: %s" % exc)


def verify_repository_source(path, git_env, source):
    expected = remote_identity(source)
    if expected is None:
        raise ResolveError("cannot verify repository source: catalog has no supported HTTPS or SSH URL")
    config = run_git(path, git_env, "config", "--local", "--null", "--get-regexp", r"^remote\..*\.url$")
    if config.returncode == 1 and not config.stdout and not config.stderr:
        raise ResolveError("cannot verify repository source: no local fetch remote URLs are configured")
    if config.returncode != 0:
        raise ResolveError("cannot verify repository source: cannot read local Git remote configuration")

    # Git fetches from the first URL of a remote. A project's declared upstream
    # can match the catalog when origin is the user's fork.
    remotes = {}
    for record in config.stdout.split("\0"):
        key, _, url = record.partition("\n")
        if key in ("remote.origin.url", "remote.upstream.url"):
            remotes.setdefault(key, url)
    identities = {remote_identity(url) for url in remotes.values()}
    identities.discard(None)
    if expected in identities:
        return
    if not identities:
        raise ResolveError("cannot verify repository source: origin and upstream have no supported HTTPS or SSH fetch URL")
    raise ResolveError("repository source mismatch: neither origin nor upstream matches the project catalog")


def resolve(project_id, target=None, *, verify_source=False):
    target_name, route = indexed_target(project_id, target)
    # Keep existing machine-local overrides usable after the private directory
    # moved; the new location wins when both files exist.
    local_path = LOCAL_PATHS if LOCAL_PATHS.exists() else LEGACY_LOCAL_PATHS
    local = read_json(local_path, "local project paths")
    local_projects = local.get("projects", {}) if isinstance(local, dict) else None
    if not isinstance(local_projects, dict):
        raise ResolveError("local project paths must contain a projects object")
    project_key = project_id.casefold()
    overrides = set()
    for local_id, local_targets in local_projects.items():
        if local_id.casefold() != project_key or local_targets is None:
            continue
        if not isinstance(local_targets, dict):
            raise ResolveError("local paths for %s must be a targets object" % project_id)
        if target_name in local_targets:
            overrides.add(configured_path(local_targets[target_name], "target path"))
    if len(overrides) > 1:
        raise ResolveError("conflicting local paths for target %s of project %s" % (target_name, project_id))
    candidate = overrides.pop() if overrides else configured_path(route["path"], "target path")
    try:
        path = candidate.resolve(strict=True)
    except FileNotFoundError:
        raise ResolveError("target is missing on this machine: %s" % candidate)
    except (OSError, RuntimeError) as exc:
        raise ResolveError("cannot resolve target %s: %s" % (candidate, exc))
    if not path.is_dir():
        raise ResolveError("target is not a directory: %s" % path)

    kind = route["kind"]
    if kind == "git":
        # Hooks and other Git callers can export their own repository location.
        # Let Git discover the worktree from the indexed path instead.
        git_env = os.environ.copy()
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_IMPLICIT_WORK_TREE"):
            git_env.pop(name, None)
        proc = run_git(path, git_env, "rev-parse", "--show-toplevel")
        if proc.returncode != 0:
            raise ResolveError("target is not a Git working tree: %s" % path)
        try:
            git_root = Path(proc.stdout.rstrip("\r\n")).resolve(strict=True)
        except OSError:
            raise ResolveError("Git returned an invalid working-tree root")
        if git_root != path:
            raise ResolveError("target is nested inside a Git working tree; expected root %s" % git_root)
        if verify_source:
            verify_repository_source(path, git_env, route["remote"])
    elif kind != "directory":
        raise ResolveError("unsupported project kind: %s" % kind)
    elif verify_source:
        raise ResolveError("cannot verify repository source for a directory target")

    return str(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", help="project ID from repos/README.md")
    parser.add_argument("--target", help="named target (defaults to the project's first indexed target)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--route", action="store_true", help="print indexed machine and path without local validation")
    mode.add_argument("--verify-source", action="store_true", help="require a Git origin or upstream matching the catalog")
    args = parser.parse_args()
    try:
        if args.route:
            _, route = indexed_target(args.project, args.target)
            print("%s\t%s" % (route["machine"], route["path"]))
        else:
            print(resolve(args.project, args.target, verify_source=args.verify_source))
        return 0
    except ResolveError as exc:
        print("resolve: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
