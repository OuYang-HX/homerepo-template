import hashlib
import datetime
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT = Path(__file__).with_name("maintain.py")
SPEC = importlib.util.spec_from_file_location("maintain_under_test", SCRIPT)
MAINTAIN = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MAINTAIN)


class MaintainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "inbox").mkdir()
        (self.root / "wiki").mkdir()
        self.dest = self.root / "wiki" / "known.md"
        self.dest.write_text("authoritative\n")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, check=True):
        r = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), *args], text=True, capture_output=True)
        if check and r.returncode:
            self.fail(r.stderr)
        return r

    def create(self, name="note.md", content="note\n"):
        p = self.root / "inbox" / name
        p.write_text(content)
        return p

    def close(self, p):
        self.run_cli("close", p.name, "--to", "wiki/known.md")

    def test_close_and_repeatable_archive(self):
        p = self.create()
        original = p.read_bytes()
        self.close(p)
        data = p.read_bytes()
        self.assertIn(hashlib.sha256(original).hexdigest().encode(), data)
        self.run_cli("run")
        archived = self.root / "inbox" / "archive" / data.decode().split('"closed":"')[1][:7] / p.name
        self.assertEqual(archived.read_bytes(), data)
        self.assertFalse(p.exists())
        self.run_cli("run")
        self.assertEqual(len(list((self.root / "inbox" / "archive").rglob("note.md"))), 1)

    def test_appended_after_close_stays_pending(self):
        p = self.create()
        self.close(p)
        with p.open("ab") as f:
            f.write(b"late addition\n")
        self.assertIn("content changed", self.run_cli("report").stdout)
        self.run_cli("run")
        self.assertTrue(p.exists())

    def test_reclose_after_append_preserves_previous_receipt(self):
        p = self.create()
        self.close(p)
        first = p.read_bytes()
        with p.open("ab") as f:
            f.write(b"late addition\n")
        self.close(p)
        final = p.read_bytes()
        self.assertEqual(final.count(b"inbox-maintain:v1:"), 2)
        self.assertTrue(final.startswith(first))
        self.assertIn("收尾待归档", self.run_cli("report").stdout)

    def test_no_followup_closes_and_archives(self):
        p = self.create()
        self.run_cli("close", p.name, "--no-followup")
        self.assertIn("无后续", self.run_cli("report").stdout)
        self.run_cli("run")
        self.assertFalse(p.exists())

    def test_relative_link_and_direct_reference_stay_in_place(self):
        p = self.create(content="[wiki](../wiki/known.md)\n")
        self.close(p)
        self.run_cli("run")
        self.assertTrue(p.exists())
        self.assertIn("原位归档", self.run_cli("report").stdout)

        q = self.create("other.md")
        self.close(q)
        (self.root / "wiki" / "ref.md").write_text("see inbox/other.md\n")
        self.run_cli("run")
        self.assertTrue(q.exists())

    def test_markdown_link_targets_control_archive_eligibility(self):
        kept = {
            "badge-note.md": '[![badge](https://example.invalid/badge.svg)](../wiki/known.md)\n',
            "balanced-note.md": '[nested [label]](../wiki/known(v2).md "title")\n',
            "reference-note.md": '[docs][ref]\n\n> [ref]: <../wiki/my notes.md>\n',
            "ambiguous-note.md": '[docs](https://example.invalid/page "unclosed title)\n',
            "blank-line-note.md": '[docs](https://example.invalid/page "\n\n[local](../wiki/known.md)\n\n")\n',
            "escaped-label-note.md": r'\[literal](https://example.invalid/page "[local](../wiki/known.md)")' + "\n",
        }
        stationary = {}
        for name, body in kept.items():
            note = self.create(name, body)
            self.close(note)
            stationary[note] = note.read_bytes()
        external = self.create(
            "external-note.md",
            '[![badge](https://example.invalid/badge.svg)](https://example.invalid/(docs) "title")\n'
            '[docs][ref]\n\n[ref]: <https://example.invalid/docs>\n',
        )
        self.close(external)
        original = external.read_bytes()
        receipt, _ = MAINTAIN.parse_receipt(original)
        archived = self.root / "inbox" / "archive" / receipt[0]["closed"][:7] / external.name

        self.run_cli("run")

        for note, original_note in stationary.items():
            with self.subTest(note=note.name):
                self.assertTrue(note.is_file())
                self.assertEqual(note.read_bytes(), original_note)
        self.assertFalse(external.exists())
        self.assertEqual(archived.read_bytes(), original)

    def test_rehome_closed_record_after_destination_disappears(self):
        p = self.create(content="see [[project-specific evidence]]\n")
        self.close(p)
        previous = p.read_bytes()
        self.dest.unlink()
        self.assertIn("去向无效", self.run_cli("report").stdout)
        self.run_cli("close", p.name, "--no-followup")
        self.assertTrue(p.read_bytes().startswith(previous))
        self.run_cli("run")
        self.assertTrue(p.exists())

    def test_reference_matching_avoids_stem_substrings_and_reads_obsidian_links(self):
        p = self.create("a.md", "short name\n")
        (self.root / "wiki" / "known.md").write_text("A useful note about a subject.\n")
        self.close(p)
        self.run_cli("run")
        self.assertFalse(p.exists())

        q = self.create("obsidian.md")
        self.close(q)
        (self.root / "wiki" / "known.md").write_text("Referenced as [[obsidian|old note]].\n")
        self.run_cli("run")
        self.assertTrue(q.exists())

    def test_url_encoded_reference_is_kept_in_place(self):
        name = "记录.md"
        p = self.create(name)
        self.close(p)
        (self.root / "wiki" / "known.md").write_text("[record](../inbox/%E8%AE%B0%E5%BD%95.md)\n")
        self.run_cli("run")
        self.assertTrue(p.exists())

    def test_symlink_to_source_is_a_direct_reference_without_reading_target_text(self):
        p = self.create("aliased.md")
        self.close(p)
        (self.root / "wiki" / "alias.md").symlink_to(p)
        self.run_cli("run")
        self.assertTrue(p.exists())

    def test_reject_hidden_private_and_symlink_destination(self):
        p = self.create()
        for dest in (".local/secret.md", "missing.md", "../escape.md"):
            r = self.run_cli("close", p.name, "--to", dest, check=False)
            self.assertNotEqual(r.returncode, 0)
        (self.root / "alias.md").symlink_to(self.dest)
        self.assertNotEqual(self.run_cli("close", p.name, "--to", "alias.md", check=False).returncode, 0)
        self.assertEqual(p.read_text(), "note\n")

    def test_reject_non_markdown_temporary_and_script_destinations(self):
        p = self.create()
        (self.root / "wiki" / "script.py").write_text("pass\n")
        for dest in ("wiki/script.py", "inbox/README.md", "InBox/README.md"):
            self.assertNotEqual(self.run_cli("close", p.name, "--to", dest, check=False).returncode, 0)

    def test_empty_markdown_link_does_not_crash(self):
        p = self.create(content="[](   )\n")
        self.close(p)
        self.run_cli("run")
        self.assertFalse(p.exists())

    def test_stale_queue_idempotence_and_clear(self):
        p = self.create("stale.md")
        old = 1_600_000_000
        os.utime(p, (old, old))
        self.run_cli("run")
        queue = self.root / ".local" / "inbox-maintenance" / "next.md"
        self.assertIn("inbox/stale.md", queue.read_text())
        before = queue.stat().st_mtime_ns
        self.run_cli("run")
        self.assertEqual(queue.stat().st_mtime_ns, before)
        self.close(p)
        self.run_cli("run")
        self.assertFalse(queue.exists())

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def test_new_note_has_portable_age_and_tracked_history_wins_over_mtime(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.run_cli("new", "跨机主题")
        p = next((self.root / "inbox").glob("跨机主题-*.md"))
        self.assertRegex(p.read_text(), r"inbox-activity:v1:\d{4}-\d{2}-\d{2}")
        self.git("add", "inbox", "wiki")
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-m", "initial", "--date=2026-10-01T12:00:00Z"], check=True, capture_output=True, env={**os.environ, "GIT_COMMITTER_DATE": "2026-10-01T12:00:00Z"})
        old = 1_600_000_000
        os.utime(p, (old, old))
        report = self.run_cli("report").stdout
        self.assertIn("超过14天待核", report)
        # A real worktree edit retains its own old mtime, rather than aging as today forever.
        with p.open("a") as f:
            f.write("new development\n")
        os.utime(p, (old, old))
        self.assertIn("超过14天待核", self.run_cli("report").stdout)
        self.git("add", p.relative_to(self.root).as_posix())
        self.assertIn("超过14天待核", self.run_cli("report").stdout)
        p.chmod(0o700)
        self.assertIn("超过14天待核", self.run_cli("report").stdout)

    def test_new_marker_note_append_uses_real_mtime_and_new_respects_ignore(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.run_cli("new", "可追加")
        p = next((self.root / "inbox").glob("可追加-*.md"))
        p.write_bytes(p.read_bytes().replace(b"\n", b"\r\n"))
        old = 1_600_000_000
        os.utime(p, (old, old))
        self.assertIn(f"inbox/{p.name}\t开放", self.run_cli("report").stdout)
        with p.open("ab") as f:
            f.write(b"later addition\r\n")
        os.utime(p, (old, old))
        self.assertIn("超过14天待核", self.run_cli("report").stdout)
        (self.root / ".gitignore").write_text("inbox/\n")
        before = set((self.root / "inbox").iterdir())
        self.assertNotEqual(self.run_cli("new", "ignored", check=False).returncode, 0)
        self.assertEqual(set((self.root / "inbox").iterdir()), before)

    def test_new_ignored_topic_uses_shared_filename_but_private_paths_stay_ignored(self):
        self.git("init", "-q")
        (self.root / ".gitignore").write_bytes((SCRIPT.parent.parent / ".gitignore").read_bytes())
        token_path = "inbox/token-refresh-01234567.md"
        private_path = ".local/inbox/sessions/note.md"
        self.git("check-ignore", "--no-index", "-q", "--", token_path)
        self.git("check-ignore", "--no-index", "-q", "--", private_path)

        result = self.run_cli("new", "token-refresh")
        note, = (self.root / "inbox").glob("*.md")
        rel = note.relative_to(self.root).as_posix()
        self.assertRegex(note.name, r"^session-[0-9a-f]{8}\.md$")
        self.assertIn(rel, result.stdout)
        self.assertIn("\n\n# token-refresh\n", note.read_text(encoding="utf-8"))
        ignored = subprocess.run(
            ["git", "-C", str(self.root), "check-ignore", "--no-index", "-q", "--", rel],
            capture_output=True,
        )
        self.assertEqual(ignored.returncode, 1)
        private = self.root / private_path
        private.parent.mkdir(parents=True)
        private.write_text("private\n", encoding="utf-8")
        self.assertEqual(self.run_cli("close", note.name, "--to", private_path, check=False).returncode, 2)
        self.assertEqual(private.read_text(encoding="utf-8"), "private\n")

    def test_clone_keeps_age_for_empty_and_nul_notes_and_literal_names(self):
        self.git("init", "-q")
        self.create("empty.md", "")
        self.create("nul.md", "old\0content\n")
        self.create("session[1].md", "old content\n")
        self.git("add", "inbox")
        earlier = datetime.date.today() - datetime.timedelta(days=30)
        stamp = f"{earlier.isoformat()}T12:00:00+00:00"
        commit = ["git", "-C", str(self.root), "-c", "user.name=Fixture", "-c",
                  "user.email=fixture@example.test", "commit", "-qm"]
        subprocess.run([*commit, "old notes"], check=True, capture_output=True,
                       env={**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp})
        self.create("session1.md", "new content\n")
        self.git("add", "inbox/session1.md")
        subprocess.run([*commit, "new note"], check=True, capture_output=True)
        with tempfile.TemporaryDirectory() as fixture:
            clone = Path(fixture) / "clone"
            self.git("clone", "-q", str(self.root), str(clone))
            command = [sys.executable, str(SCRIPT), "--root", str(clone), "report"]
            report = subprocess.run(command, check=True, capture_output=True, text=True).stdout
            for name in ("empty.md", "nul.md", "session[1].md"):
                self.assertIn(f"inbox/{name}\t超过14天待核", report)
            self.assertIn("inbox/session1.md\t开放", report)
            (clone / "inbox" / "nul.md").write_bytes(b"updated\0content\n")
            report = subprocess.run(command, check=True, capture_output=True, text=True).stdout
            self.assertIn("inbox/nul.md\t开放", report)

    def test_git_eol_normalization_and_mode_only_commit_preserve_content_age(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        (self.root / ".gitattributes").write_text("*.md text eol=crlf\n")
        p = self.create("eol.md", "old content\n")
        self.git("add", ".gitattributes", "inbox/eol.md")
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-m", "content", "--date=2026-10-01T12:00:00Z"], check=True, capture_output=True, env={**os.environ, "GIT_COMMITTER_DATE": "2026-10-01T12:00:00Z"})
        p.write_bytes(p.read_bytes().replace(b"\n", b"\r\n"))
        self.assertIn("超过14天待核", self.run_cli("report").stdout)
        p.chmod(0o755)
        self.git("add", "inbox/eol.md")
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-m", "mode only", "--date=2026-11-27T12:00:00Z"], check=True, capture_output=True, env={**os.environ, "GIT_COMMITTER_DATE": "2026-11-27T12:00:00Z"})
        self.assertIn("超过14天待核", self.run_cli("report").stdout)

    def test_queue_rotates_all_stable_backlog_items_and_is_same_day_idempotent(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        for i in range(9):
            p = self.create(f"n{i}.md", f"<!-- inbox-activity:v1:2020-01-{i+1:02d} -->\n")
            self.git("add", p.relative_to(self.root).as_posix())
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-m", "backlog", "--date=2020-02-01T12:00:00Z")
        queue = self.root / ".local" / "inbox-maintenance" / "next.md"
        rows = [(i + 1, f"n{i}.md", "待核") for i in range(9)]
        MAINTAIN.update_queue(self.root, rows)
        first = queue.read_bytes()
        self.assertIn("`report` 列出顶层会话", first.decode())
        MAINTAIN.update_queue(self.root, rows)
        self.assertEqual(queue.read_bytes(), first)
        recommended = {re.findall(r"`inbox/(n\d+\.md)`", first.decode())[0]}
        for day in range(1, 10):
            class FixedDate(datetime.date):
                @classmethod
                def today(cls):
                    return cls(2026, 1, day)
            with mock.patch.object(MAINTAIN.dt, "date", FixedDate):
                MAINTAIN.update_queue(self.root, rows)
            recommended.add(re.findall(r"`inbox/(n\d+\.md)`", queue.read_text())[0])
        self.assertEqual(recommended, {f"n{i}.md" for i in range(9)})
        self.assertLessEqual(len(re.findall(r"^- `", queue.read_text(), re.M)), 5)

    def test_compact_audit_error_path_and_reason_are_retained_in_private_queue(self):
        archive = self.root / "inbox" / "archive"
        archive.mkdir()
        (archive / "1999-12.zip").write_bytes(b"corrupt")
        result = self.run_cli("run", check=False)
        self.assertEqual(result.returncode, 2)
        queue = self.root / ".local" / "inbox-maintenance" / "next.md"
        text = queue.read_text()
        self.assertIn("inbox/archive/1999-12.zip", text)
        self.assertIn("File is not a zip file", text)
        self.assertIn("待核/异常 1", result.stdout)
        self.assertNotIn("压缩错误 1 项", text)

    def test_compact_audit_state_initialization_failure_stays_in_queue(self):
        (self.root / "inbox" / "archive").mkdir()
        state = self.root / ".local" / "inbox-maintenance" / "archive-audit.json"
        state.parent.mkdir(parents=True)
        state.write_text("bad audit state")
        result = self.run_cli("run", check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("待核/异常 1", result.stdout)
        text = state.with_name("next.md").read_text()
        self.assertIn("`inbox/archive`", text)
        self.assertIn("本机归档审计状态无法读取或保存", text)
        self.assertNotIn("archive-audit.json", text)

    def test_unavailable_maintenance_state_directory_has_an_actionable_run_result(self):
        (self.root / "inbox" / "archive").mkdir()
        local = self.root / ".local"
        local.mkdir()
        (local / "inbox-maintenance").write_text("blocking file")
        result = self.run_cli("run", check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("待核/异常 1", result.stdout)
        self.assertIn("本机待核队列无法刷新，请检查维护状态目录", result.stdout)

    def test_bad_marker_remains_actionable(self):
        p = self.create(content="broken <!-- inbox-maintain:v1:not-json -->\n")
        self.assertIn("待办", self.run_cli("report").stdout)
        self.run_cli("run")
        queue = self.root / ".local" / "inbox-maintenance" / "next.md"
        self.assertTrue(queue.exists())

    def test_reject_symlink_inbox_and_archive(self):
        p = self.create()
        self.close(p)
        outside = self.root.parent / (self.root.name + "-outside")
        outside.mkdir(exist_ok=True)
        try:
            (self.root / "inbox" / "archive").symlink_to(outside, target_is_directory=True)
            self.run_cli("run")
            self.assertTrue(p.exists())
            self.assertEqual(list(outside.iterdir()), [])
            (self.root / "inbox" / "archive").unlink()
        finally:
            outside.rmdir()

    def test_inbox_and_month_symlinks_never_write_outside(self):
        p = self.create()
        self.close(p)
        outside = self.root.parent / (self.root.name + "-month-outside")
        outside.mkdir(exist_ok=True)
        try:
            (self.root / "inbox" / "archive").mkdir()
            receipt = p.read_text()
            month = receipt.split('"closed":"')[1][:7]
            (self.root / "inbox" / "archive" / month).symlink_to(outside, target_is_directory=True)
            self.run_cli("run")
            self.assertTrue(p.exists())
            self.assertEqual(list(outside.iterdir()), [])
        finally:
            (self.root / "inbox" / "archive" / next(iter((self.root / "inbox" / "archive").iterdir())).name).unlink()
            outside.rmdir()

    def test_fixture_compact_module_cannot_override_tool(self):
        p = self.create()
        marker = self.root / "should-not-run"
        (self.root / "inbox" / "compact.py").write_text(f"from pathlib import Path\nPath({str(marker)!r}).write_text('bad')\ndef compact_archives(root): return {{}}\n")
        self.run_cli("run")
        self.assertFalse(marker.exists())

    def test_git_ignored_legacy_private_documents_are_not_scanned_or_destinations(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        (self.root / ".gitignore").write_text("legacy-private/\nwiki/archive/\n")
        private = self.root / "legacy-private"
        private.mkdir()
        (private / "ref.md").write_text("inbox/note.md\n")
        (self.root / "wiki" / "archive").mkdir()
        (self.root / "wiki" / "archive" / "secret.md").write_text("private\n")
        p = self.create()
        self.close(p)
        self.run_cli("run")
        self.assertFalse(p.exists(), "ignored private reference content must not be read")
        self.create("again.md")
        self.assertNotEqual(self.run_cli("close", "again.md", "--to", "wiki/archive/secret.md", check=False).returncode, 0)

    def test_same_name_archive_conflict_never_overwrites(self):
        p = self.create()
        self.close(p)
        data = p.read_bytes()
        month = data.decode().split('"closed":"')[1][:7]
        archive = self.root / "inbox" / "archive" / month
        archive.mkdir(parents=True)
        (archive / p.name).write_bytes(b"existing evidence")
        self.run_cli("run")
        self.assertEqual((archive / p.name).read_bytes(), b"existing evidence")
        self.assertTrue(p.exists())

    def test_concurrent_close_only_appends_one_receipt(self):
        p = self.create()
        procs = [subprocess.Popen([sys.executable, str(SCRIPT), "--root", str(self.root), "close", p.name, "--to", "wiki/known.md"], stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
        codes = [proc.wait() for proc in procs]
        for proc in procs:
            proc.stdout.close()
            proc.stderr.close()
        self.assertEqual(sorted(codes), [0, 2])
        self.assertEqual(p.read_bytes().count(b"inbox-maintain:v1:"), 1)


if __name__ == "__main__":
    unittest.main()
