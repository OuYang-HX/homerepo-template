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
        self.target.write_bytes("当时事实\n".encode())
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def closed_payload(self, *, target_hash=True, no_followup=False, body=None, closed=None):
        if body is None:
            body = "可检索的会话证据\n".encode()
        obj = {"sha256": hashlib.sha256(body).hexdigest(), "to": None if no_followup else "wiki/target.md",
               "closed": closed or self.month + "-15", "no_followup": no_followup}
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
        self.target.write_bytes(self.target.read_bytes().replace(b"\n", b"\r\n"))
        self.assertIn("相同\twiki/target.md", self.search())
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
        real_digest = maintain._receipt_target_digests

        def replace_session(root, target):
            new_note.replace(note)
            return real_digest(root, target)

        with patch.object(maintain, "_receipt_target_digests", side_effect=replace_session):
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

    def test_close_preserves_raw_source_and_target_digests_for_lf_and_crlf(self):
        for label, ending in (("lf", b"\n"), ("crlf", b"\r\n")):
            with self.subTest(ending=ending):
                note = self.inbox / f"session-{label}.md"
                body = b"evidence" + ending
                target = b"fact" + ending
                note.write_bytes(body)
                self.target.write_bytes(target)
                maintain.cmd_close(self.root, note.name, "wiki/target.md")
                parsed, error = maintain.parse_receipt(note.read_bytes())
                self.assertIsNone(error)
                obj, parsed_body = parsed
                self.assertEqual(parsed_body, body)
                self.assertEqual(obj["sha256"], hashlib.sha256(body).hexdigest())
                self.assertEqual(obj["target_sha256"], hashlib.sha256(target).hexdigest())
                self.assertNotIn("sha256_lf", obj)
                self.assertNotIn("target_sha256_lf", obj)

    def test_git_checkout_converts_legacy_source_and_target_line_endings(self):
        def git(*args):
            subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

        def cli(script, root, *args):
            return subprocess.check_output([sys.executable, str(Path(__file__).with_name(script)),
                                            "--root", str(root), *args], text=True)

        today = date.today().isoformat()
        for eol, previous, checkout in (("crlf", b"\n", b"\r\n"), ("lf", b"\r\n", b"\n")):
            with self.subTest(eol=eol), tempfile.TemporaryDirectory() as temp:
                git("config", "core.autocrlf", "false")
                (self.root / ".gitattributes").write_bytes(f"*.md text eol={eol}\n".encode())
                self.target.write_bytes(previous.join([b"first fact", b"second fact", b""]))
                body = previous.join([b"checkable receipt", b"second line"])
                pending = self.closed_payload(body=body, closed=today)
                loose = self.closed_payload(body=body + previous)
                (self.inbox / "pending.md").write_bytes(pending)
                (self.month_dir / "loose.md").write_bytes(loose)
                package_name = f"inbox/archive/{self.month}.zip"
                with zipfile.ZipFile(self.root / package_name, "w") as archive:
                    archive.writestr("packed.md", loose)
                git("add", ".")
                git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "fixture")

                clone = Path(temp) / "clone"
                git("clone", "-q", "-c", f"core.autocrlf={'true' if eol == 'crlf' else 'false'}",
                    str(self.root), str(clone))
                pending_checkout = pending.replace(b"\r\n", b"\n").replace(b"\n", checkout)
                loose_checkout = loose.replace(b"\r\n", b"\n").replace(b"\n", checkout)
                self.assertEqual((clone / "inbox/pending.md").read_bytes(), pending_checkout)
                self.assertEqual((clone / "wiki/target.md").read_bytes(),
                                 checkout.join([b"first fact", b"second fact", b""]))
                self.assertIn("inbox/pending.md\t收尾待归档", cli("maintain.py", clone, "report"))
                matches = cli("search_archive.py", clone, "checkable receipt", "--check-target")
                self.assertEqual(matches.count("\t相同\twiki/target.md"), 3)

                cli("maintain.py", clone, "run")
                self.assertEqual((clone / f"inbox/archive/{today[:7]}/pending.md").read_bytes(), pending_checkout)
                with zipfile.ZipFile(clone / package_name) as archive:
                    self.assertEqual(archive.read("packed.md"), loose)
                    self.assertEqual(archive.read("loose.md"), loose_checkout)

                target = clone / "wiki/target.md"
                target.write_bytes(target.read_bytes().replace(b"first fact", b"edited fact"))
                note = clone / f"inbox/archive/{today[:7]}/pending.md"
                note.write_bytes(note.read_bytes().replace(b"second line", b"edited line"))
                matches = cli("search_archive.py", clone, "checkable receipt", "--check-target")
                self.assertEqual(matches.count("\t源回执失效"), 1)
                self.assertEqual(matches.count("\t目标已改请复核具体事实\twiki/target.md"), 2)

    def test_close_preserves_mixed_source_bytes_and_matches_split_crlf_in_target(self):
        body = b"note\r\nsecond line\n"
        note = self.inbox / "session.md"
        note.write_bytes(body)
        target = b"x" * (1024 * 1024 - 1) + b"\r\nsecond fact\n"
        self.target.write_bytes(target)
        maintain.cmd_close(self.root, note.name, "wiki/target.md")

        original = note.read_bytes()
        self.assertTrue(original.startswith(body))
        parsed, error = maintain.parse_receipt(original)
        self.assertIsNone(error)
        obj, parsed_body = parsed
        self.assertEqual(parsed_body, body)
        self.assertEqual(obj["sha256"], hashlib.sha256(body).hexdigest())
        self.assertEqual(obj["target_sha256"], hashlib.sha256(target).hexdigest())
        self.assertEqual(obj["sha256_lf"], hashlib.sha256(body.replace(b"\r\n", b"\n")).hexdigest())
        self.assertEqual(obj["target_sha256_lf"], hashlib.sha256(target.replace(b"\r\n", b"\n")).hexdigest())
        self.target.write_bytes(target.replace(b"\r\n", b"\n"))
        self.assertEqual(search_archive.target_evidence(self.root, original.replace(b"\r\n", b"\n")),
                         ("相同", "wiki/target.md"))
        self.target.write_bytes(target.replace(b"second fact", b"second\rfact"))
        self.assertEqual(search_archive.target_evidence(self.root, original),
                         ("目标已改请复核具体事实", "wiki/target.md"))
        self.assertEqual(maintain.parse_receipt(original.replace(b"second line", b"second\rline")),
                         (None, "content changed after close"))

    def test_nul_and_standalone_cr_require_exact_source_and_target_bytes(self):
        for byte in (b"\0", b"\r"):
            with self.subTest(byte=byte):
                body = b"first\nsecond" + byte + b"fact\n"
                self.target.write_bytes(body)
                payload = self.closed_payload(body=body)
                self.assertEqual(search_archive.target_evidence(self.root, payload),
                                 ("相同", "wiki/target.md"))
                self.target.write_bytes(body.replace(b"\n", b"\r\n"))
                self.assertEqual(search_archive.target_evidence(self.root, payload),
                                 ("目标已改请复核具体事实", "wiki/target.md"))
                self.assertEqual(maintain.parse_receipt(payload.replace(b"\n", b"\r\n")),
                                 (None, "content changed after close"))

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
