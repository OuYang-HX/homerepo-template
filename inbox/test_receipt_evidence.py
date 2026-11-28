import hashlib
import json
from datetime import date, timedelta
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).parent))
import compact
import maintain
import search_archive


class ReceiptEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.inbox = self.root / "inbox"
        self.archive = self.inbox / "archive"
        self.month = (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        self.month_dir = self.archive / self.month
        self.month_dir.mkdir(parents=True)
        (self.root / "wiki").mkdir()
        self.target = self.root / "wiki" / "target.md"
        self.target.write_text("当时事实\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def closed_payload(self, *, target_hash=True, no_followup=False):
        body = "可检索的会话证据\n".encode()
        obj = {"sha256": hashlib.sha256(body).hexdigest(), "to": None if no_followup else "wiki/target.md",
               "closed": self.month + "-15", "no_followup": no_followup}
        if target_hash and not no_followup:
            obj["target_sha256"] = hashlib.sha256(self.target.read_bytes()).hexdigest()
        data = body + b"\n<!-- inbox-maintain:v1:" + json.dumps(obj, sort_keys=True, separators=(",", ":")).encode() + b" -->\n"
        return data

    def search(self, *, zipped=False):
        path = self.month_dir / "evidence.md"
        if zipped:
            with zipfile.ZipFile(self.archive / f"{self.month}.zip", "w") as z:
                z.writestr(path.name, self.closed_payload())
        elif not path.exists():
            path.write_bytes(self.closed_payload())
        return subprocess.check_output([sys.executable, str(Path(__file__).with_name("search_archive.py")),
                                        "会话证据", "--root", str(self.root), "--check-target"], text=True).strip()

    def test_reports_same_then_changed_without_claiming_fact_truth(self):
        out = self.search()
        self.assertIn("相同\twiki/target.md", out)
        self.target.write_text("后续有无关编辑\n", encoding="utf-8")
        out = self.search()
        self.assertIn("目标已改请复核具体事实\twiki/target.md", out)

    def test_missing_shared_target_is_distinct_from_an_ignored_target(self):
        self.search()
        self.target.unlink()
        self.assertIn("缺目标\twiki/target.md", self.search())
        (self.root / ".gitignore").write_text("wiki/target.md\n")
        output = self.search()
        self.assertIn("源回执失效", output)
        self.assertNotIn("wiki/target.md", output)

    def test_search_covers_top_level_loose_and_packed_notes_with_relative_locations(self):
        payload = self.closed_payload()  # All copies have valid evidence.
        (self.inbox / "stationary.md").write_bytes(payload)
        (self.inbox / "hidden.md").write_bytes(payload)
        (self.root / ".gitignore").write_text("inbox/hidden.md\n")
        (self.month_dir / "loose.md").write_bytes(payload)
        with zipfile.ZipFile(self.archive / f"{self.month}.zip", "w") as archive:
            archive.writestr("packed.md", payload)
            archive.writestr("loose.md", payload)
        args = [sys.executable, str(Path(__file__).with_name("search_archive.py")),
                "会话证据", "--root", str(self.root)]
        output = subprocess.check_output(args + ["--check-target"], text=True)
        self.assertEqual(output.splitlines(), [
            "inbox/stationary.md:1\t相同\twiki/target.md",
            f"inbox/archive/{self.month}/loose.md:1\t相同\twiki/target.md",
            f"inbox/archive/{self.month}.zip!packed.md:1\t相同\twiki/target.md",
        ])
        self.assertNotIn("stationary.md", subprocess.check_output(args, text=True))
        self.archive.rename(self.inbox / "archive-unavailable")
        self.assertEqual(subprocess.check_output(args + ["--check-target"], text=True).splitlines(),
                         ["inbox/stationary.md:1\t相同\twiki/target.md"])

    def test_target_replaced_during_digest_is_not_marked_same(self):
        payload = self.closed_payload()
        replacement = self.target.with_name("replacement.md")
        replacement.write_text("目标已变\n")
        original = self.target.stat()
        real_fstat = maintain.os.fstat
        target_reads = 0

        def replace_during_read(fd):
            nonlocal target_reads
            info = real_fstat(fd)
            if (info.st_dev, info.st_ino) == (original.st_dev, original.st_ino):
                target_reads += 1
                if target_reads == 2:
                    replacement.replace(self.target)
            return info

        with patch.object(maintain.os, "fstat", side_effect=replace_during_read):
            self.assertEqual(search_archive.target_evidence(self.root, payload), ("目标无法核对请复核", None))

    def test_close_detects_session_replacement_while_hashing_target(self):
        note = self.inbox / "session.md"
        note.write_text("old note\n")
        new_note = self.inbox / "replacement.md"
        new_note.write_text("new note\n")
        real_digest = maintain._receipt_target_digest

        def replace_session(root, target):
            new_note.replace(note)
            return real_digest(root, target)

        with patch.object(maintain, "_receipt_target_digest", side_effect=replace_session):
            with self.assertRaisesRegex(ValueError, "session changed"):
                maintain.cmd_close(self.root, note.name, "wiki/target.md")
        self.assertEqual(note.read_text(), "new note\n")

    def test_old_receipt_and_zipped_new_receipt_remain_checkable(self):
        self.assertIn("旧回执未保存版本\twiki/target.md", self._search_old())
        out = self.search(zipped=True)
        self.assertIn(f"{self.month}.zip!evidence.md", out)
        self.assertIn("相同\twiki/target.md", out)

    def _search_old(self):
        path = self.month_dir / "old.md"
        body = b"old evidence\n"
        obj = {"sha256": hashlib.sha256(body).hexdigest(), "to": "wiki/target.md", "closed": self.month + "-15"}
        path.write_bytes(body + b"\n<!-- inbox-maintain:v1:" + json.dumps(obj, sort_keys=True, separators=(",", ":")).encode() + b" -->\n")
        return subprocess.check_output([sys.executable, str(Path(__file__).with_name("search_archive.py")),
                                        "old evidence", "--root", str(self.root), "--check-target"], text=True)

    def test_unrelated_target_edit_does_not_block_archive(self):
        path = self.month_dir / "closed.md"
        path.write_bytes(self.closed_payload())
        self.target.write_text("edited\n", encoding="utf-8")
        self.assertEqual(compact.compact_archives(self.root)["packed"], 1)

    def test_cli_close_saves_target_digest_and_legacy_receipt_still_parses(self):
        note = self.inbox / "session.md"
        note.write_text("evidence\n", encoding="utf-8")
        maintain.cmd_close(self.root, note.name, "wiki/target.md")
        parsed, error = maintain.parse_receipt(note.read_bytes())
        self.assertIsNone(error)
        self.assertEqual(parsed[0]["target_sha256"], hashlib.sha256(self.target.read_bytes()).hexdigest())

    def test_symlink_target_is_not_followed_or_disclosed(self):
        outside = Path(self.tmp.name).parent / (Path(self.tmp.name).name + "-private.md")
        outside.write_text("private", encoding="utf-8")
        try:
            (self.root / "wiki" / "linked.md").symlink_to(outside)
            body = b"link evidence\n"
            obj = {"sha256": hashlib.sha256(body).hexdigest(), "to": "wiki/linked.md", "closed": self.month + "-15"}
            (self.month_dir / "link.md").write_bytes(body + b"\n<!-- inbox-maintain:v1:" + json.dumps(obj).encode() + b" -->\n")
            out = subprocess.check_output([sys.executable, str(Path(__file__).with_name("search_archive.py")),
                                           "link evidence", "--root", str(self.root), "--check-target"], text=True)
            self.assertIn("源回执失效", out)
            self.assertNotIn("wiki/linked.md", out)
            self.assertNotIn(str(outside), out)
        finally:
            outside.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
