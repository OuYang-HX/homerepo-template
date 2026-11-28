from datetime import date, timedelta
import hashlib
import sys
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import compact


class CompactArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.inbox = self.root / "inbox"
        self.inbox.mkdir()
        (self.root / "wiki").mkdir()
        (self.root / "wiki" / "known.md").write_text("source of truth\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.month = (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        self.month_dir = self.inbox / "archive" / self.month
        self.month_dir.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def closed_note(self, name="note.md", body=b"original bytes\r\n", no_followup=False):
        import json
        data = body
        payload = {
            "sha256": hashlib.sha256(data).hexdigest(),
            "to": None if no_followup else "wiki/known.md",
            "closed": self.month + "-15",
            "no_followup": no_followup,
        }
        receipt = b"\n<!-- inbox-maintain:v1:" + json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode() + b" -->\n"
        path = self.month_dir / name
        path.write_bytes(data + receipt)
        return path, data + receipt

    def run_compact(self):
        return compact.compact_archives(self.root)

    def test_search_can_find_the_same_evidence_after_monthly_compaction(self):
        self.closed_note("续办证据.md", "核实工作树后接手\n".encode())
        command = [sys.executable, str(Path(__file__).with_name("search_archive.py")),
                   "工作树", "--root", str(self.root)]
        before = subprocess.check_output(command, text=True).strip()
        self.assertEqual(before, f"inbox/archive/{self.month}/续办证据.md:1")
        self.assertEqual(self.run_compact()["packed"], 1)
        after = subprocess.check_output(command, text=True).strip()
        self.assertEqual(after, f"inbox/archive/{self.month}.zip!续办证据.md:1")

    def test_packs_exact_bytes_and_repeat_run_is_idempotent(self):
        source, original = self.closed_note("closed.md", b"raw\x00content\r\n")
        counts = self.run_compact()
        monthly_zip = self.inbox / "archive" / f"{self.month}.zip"
        self.assertEqual(counts["packed"], 1)
        self.assertEqual(counts["removed"], 1)
        self.assertFalse(source.exists())
        self.assertFalse(self.month_dir.exists())
        with zipfile.ZipFile(monthly_zip) as archive:
            self.assertEqual(archive.namelist(), ["closed.md"])
            self.assertEqual(archive.read("closed.md"), original)
            self.assertIsNone(archive.testzip())
        again = self.run_compact()
        self.assertEqual(again["packed"], 0)
        self.assertEqual(again["removed"], 0)
        with zipfile.ZipFile(monthly_zip) as archive:
            self.assertEqual(len(archive.namelist()), 1)

    def test_explicit_no_followup_receipt_is_eligible(self):
        source, original = self.closed_note("no-followup.md", no_followup=True)
        counts = self.run_compact()
        self.assertEqual(counts["packed"], 1)
        self.assertEqual(counts["removed"], 1)
        with zipfile.ZipFile(self.inbox / "archive" / f"{self.month}.zip") as archive:
            self.assertEqual(archive.read("no-followup.md"), original)
        self.assertFalse(source.exists())

    def test_published_zip_with_original_leftover_resumes_without_duplicate(self):
        source, original = self.closed_note("resume.md")
        monthly_zip = self.inbox / "archive" / f"{self.month}.zip"
        with zipfile.ZipFile(monthly_zip, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(source.name, original)
        counts = self.run_compact()
        self.assertEqual(counts["packed"], 0)
        self.assertEqual(counts["removed"], 1)
        self.assertFalse(source.exists())
        with zipfile.ZipFile(monthly_zip) as archive:
            self.assertEqual(archive.namelist(), ["resume.md"])
            self.assertEqual(archive.read("resume.md"), original)

    def test_different_same_name_zip_member_never_overwrites_or_removes_source(self):
        source, original = self.closed_note("conflict.md")
        monthly_zip = self.inbox / "archive" / f"{self.month}.zip"
        with zipfile.ZipFile(monthly_zip, "w") as archive:
            archive.writestr("conflict.md", b"different evidence")
        counts = self.run_compact()
        self.assertEqual(counts["packed"], 0)
        self.assertEqual(counts["removed"], 0)
        self.assertGreaterEqual(counts["skipped"], 1)
        self.assertEqual(source.read_bytes(), original)
        with zipfile.ZipFile(monthly_zip) as archive:
            self.assertEqual(archive.read("conflict.md"), b"different evidence")

    def test_bad_zip_keeps_original(self):
        source, original = self.closed_note("safe.md")
        monthly_zip = self.inbox / "archive" / f"{self.month}.zip"
        monthly_zip.write_bytes(b"not a zip archive")
        counts = self.run_compact()
        self.assertEqual(counts["errors"], 1)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(monthly_zip.read_bytes(), b"not a zip archive")

    def test_crc_corrupt_zip_keeps_original(self):
        source, original = self.closed_note("crc-safe.md")
        monthly_zip = self.inbox / "archive" / f"{self.month}.zip"
        with zipfile.ZipFile(monthly_zip, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("existing.md", b"payload")
        with zipfile.ZipFile(monthly_zip) as archive:
            info = archive.getinfo("existing.md")
        raw = bytearray(monthly_zip.read_bytes())
        offset = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
        raw[offset] ^= 0x01
        monthly_zip.write_bytes(raw)
        counts = self.run_compact()
        self.assertEqual(counts["errors"], 1)
        self.assertEqual(source.read_bytes(), original)

    def test_uncertified_referenced_linked_and_mismatched_month_stay(self):
        raw = self.month_dir / "open.md"
        raw.write_text("no receipt\n", encoding="utf-8")
        linked, _ = self.closed_note("linked.md", b"[other](../wiki/known.md)\n")
        referenced, _ = self.closed_note("referenced.md")
        (self.root / "wiki" / "index.md").write_text("see inbox/archive/" + self.month + "/referenced.md\n", encoding="utf-8")
        mismatch, _ = self.closed_note("wrong-month.md")
        data = mismatch.read_bytes().replace((self.month + "-15").encode(), b"1999-01-15")
        mismatch.write_bytes(data)
        counts = self.run_compact()
        self.assertGreaterEqual(counts["skipped"], 2)
        self.assertGreaterEqual(counts["errors"], 2)
        for path in (raw, linked, referenced, mismatch):
            self.assertTrue(path.exists(), path.name)
        monthly_zip = self.inbox / "archive" / f"{self.month}.zip"
        self.assertFalse(monthly_zip.exists())

    def test_symlink_is_never_packed_and_only_past_valid_month_is_scanned(self):
        target, _ = self.closed_note("target.md")
        alias = self.month_dir / "alias.md"
        alias.symlink_to(target)
        current = date.today().strftime("%Y-%m")
        current_dir = self.inbox / "archive" / current
        current_dir.mkdir()
        current_file = current_dir / "current.md"
        current_file.write_bytes(target.read_bytes())
        invalid_dir = self.inbox / "archive" / "2026-13"
        invalid_dir.mkdir()
        counts = self.run_compact()
        self.assertEqual(counts["packed"], 0)
        self.assertTrue(target.exists())  # The symlink remains a live reference.
        self.assertTrue(alias.is_symlink())
        self.assertTrue(current_file.exists())
        self.assertTrue(invalid_dir.exists())

    def test_zip_path_symlink_is_not_followed(self):
        source, original = self.closed_note("symlinked-zip.md")
        outside = self.root / "outside.bin"
        outside.write_bytes(b"keep this")
        monthly_zip = self.inbox / "archive" / f"{self.month}.zip"
        monthly_zip.symlink_to(outside)
        counts = self.run_compact()
        self.assertEqual(counts["errors"], 1)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(outside.read_bytes(), b"keep this")

    def test_ignored_monthly_zip_keeps_all_sources(self):
        source, original = self.closed_note("ignored-target.md")
        (self.root / ".gitignore").write_text("inbox/archive/*.zip\n", encoding="utf-8")
        counts = self.run_compact()
        self.assertGreaterEqual(counts["errors"], 1)
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse((self.inbox / "archive" / f"{self.month}.zip").exists())

    def test_package_module_run_uses_compact_module(self):
        result = subprocess.run(
            [sys.executable, "-m", "inbox.maintain", "--root", str(self.root), "run"],
            cwd=Path(__file__).parent.parent,
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("归档合并", result.stdout)

    def test_concurrent_zip_replacement_is_not_overwritten(self):
        source, original = self.closed_note("concurrent.md")
        monthly_zip = self.inbox / "archive" / f"{self.month}.zip"
        with zipfile.ZipFile(monthly_zip, "w") as archive:
            archive.writestr("old.md", b"original archive")
        real_verify = compact._verify_zip

        def replace_after_temp_check(path, expected):
            result = real_verify(path, expected)
            if path.name.endswith(".tmp.zip"):
                with zipfile.ZipFile(monthly_zip, "w") as archive:
                    archive.writestr("concurrent.md", b"new concurrent archive")
            return result

        with patch.object(compact, "_verify_zip", side_effect=replace_after_temp_check):
            counts = self.run_compact()
        self.assertGreaterEqual(counts["errors"], 1)
        self.assertTrue(source.exists())
        with zipfile.ZipFile(monthly_zip) as archive:
            self.assertEqual(archive.namelist(), ["concurrent.md"])
            self.assertEqual(archive.read("concurrent.md"), b"new concurrent archive")

    def test_late_source_change_is_left_as_duplicate_evidence(self):
        source, original = self.closed_note("late-change.md")
        real_snapshot = compact._zip_snapshot
        late = original + b"late append\n"

        def change_after_publish(path):
            result = real_snapshot(path)
            if path.name == f"{self.month}.zip":
                source.write_bytes(late)
            return result

        with patch.object(compact, "_zip_snapshot", side_effect=change_after_publish):
            counts = self.run_compact()
        self.assertEqual(counts["removed"], 0)
        self.assertGreaterEqual(counts["errors"], 1)
        self.assertEqual(source.read_bytes(), late)
        with zipfile.ZipFile(self.inbox / "archive" / f"{self.month}.zip") as archive:
            self.assertEqual(archive.read("late-change.md"), original)

    def test_daily_rotation_audits_zip_only_months_without_writes(self):
        archive_root = self.inbox / "archive"
        months = ["2000-01", "2000-02", "2000-03"]
        for month in months:
            with zipfile.ZipFile(archive_root / f"{month}.zip", "w") as archive:
                archive.writestr("old.md", month.encode())
        before = {p.name: p.read_bytes() for p in archive_root.glob("*.zip")}
        base = date(2026, 11, 28)
        seen = []
        real_snapshot = compact._audit_zip

        class ClockDate(date):
            current = base

            @classmethod
            def today(cls):
                return cls.current

        def record_snapshot(path):
            seen.append(path.name)
            return real_snapshot(path)

        with patch.object(compact, "date", ClockDate), patch.object(compact, "_audit_zip", side_effect=record_snapshot):
            for offset in (0, 9, 16):
                ClockDate.current = base + timedelta(days=offset)
                counts = self.run_compact()
                self.assertEqual(counts["audited"], 1)
                self.assertEqual(counts["errors"], 0)
            ClockDate.current = base + timedelta(days=16)
            counts = self.run_compact()
            self.assertEqual(counts["audited"], 0)
        self.assertEqual(set(seen), {month + ".zip" for month in months})
        self.assertEqual(len(seen), 3)
        self.assertEqual(before, {p.name: p.read_bytes() for p in archive_root.glob("*.zip")})

    def test_rotating_audit_reports_corrupt_zip_path(self):
        archive_root = self.inbox / "archive"
        bad = archive_root / "1999-12.zip"
        bad.write_bytes(b"not a zip")
        with patch.object(compact, "date") as clock:
            clock.today.return_value = date(2026, 11, 28)
            clock.fromisoformat = date.fromisoformat
            counts = self.run_compact()
        self.assertEqual(counts["errors"], 1)
        self.assertEqual(counts["audit_errors"], ["inbox/archive/1999-12.zip: File is not a zip file"])

    def test_known_bad_zip_stays_reported_until_later_successful_verification(self):
        bad = self.inbox / "archive" / "1999-12.zip"
        bad.write_bytes(b"broken")
        base = date(2026, 11, 28)

        class ClockDate(date):
            current = base

            @classmethod
            def today(cls):
                return cls.current

        with patch.object(compact, "date", ClockDate):
            first = self.run_compact()
            self.assertEqual(first["errors"], 1)
            self.assertEqual(len(first["audit_errors"]), 1)
            state = self.root / compact.AUDIT_STATE_REL
            first_state = state.read_bytes()
            same_day = self.run_compact()
            self.assertEqual(same_day["errors"], 1)
            self.assertEqual(same_day["audit_errors"], first["audit_errors"])
            self.assertEqual(state.read_bytes(), first_state)
            ClockDate.current = base + timedelta(days=11)
            again = self.run_compact()
            self.assertEqual(again["errors"], 1)
            self.assertEqual(again["audit_errors"], first["audit_errors"])
            with zipfile.ZipFile(bad, "w") as archive:
                archive.writestr("restored.md", b"ok")
            ClockDate.current = base + timedelta(days=25)
            recovered = self.run_compact()
            self.assertEqual(recovered["errors"], 0)
            self.assertEqual(recovered["audit_errors"], [])

    def test_disappeared_bad_zip_remains_actionable_and_archive_removal_does_not_clear_it(self):
        bad = self.inbox / "archive" / "1999-12.zip"
        bad.write_bytes(b"broken")
        self.run_compact()
        bad.unlink()
        state = self.root / compact.AUDIT_STATE_REL
        before = state.read_bytes()
        checked, errors = compact.verify_all_archives(self.root)
        self.assertEqual(checked, 0)
        self.assertEqual(errors, [f"inbox/archive/1999-12.zip: {compact.MISSING_ARCHIVE_REASON}"])
        self.assertEqual(state.read_bytes(), before)
        counts = self.run_compact()
        self.assertEqual(counts["errors"], 1)
        self.assertIn("月包已不存在", counts["audit_errors"][0])
        (self.inbox / "archive").rename(self.inbox / "archive.moved")
        counts = self.run_compact()
        self.assertEqual(counts["errors"], 1)
        self.assertIn("inbox/archive/1999-12.zip", counts["audit_errors"][0])
        self.assertEqual(compact.verify_all_archives(self.root), (checked, errors))

    def test_manual_verification_on_new_checkout_without_archive_is_read_only(self):
        self.month_dir.rmdir()
        self.month_dir.parent.rmdir()
        self.assertEqual(compact.verify_all_archives(self.root), (0, []))
        self.assertFalse((self.root / ".local").exists())

    def test_missing_tracked_pack_is_reported_without_replacing_it_with_loose_notes(self):
        source, original = self.closed_note()
        pack = self.month_dir.with_suffix(".zip")
        with zipfile.ZipFile(pack, "w") as archive:
            archive.writestr("old.md", b"already sealed")
        rel = pack.relative_to(self.root).as_posix()
        subprocess.run(["git", "-C", str(self.root), "add", "--", rel], check=True)
        pack.unlink()
        expected = [f"{rel}: {compact.MISSING_ARCHIVE_REASON}"]
        self.assertEqual(compact.verify_all_archives(self.root), (0, expected))
        self.assertFalse((self.root / ".local").exists())
        counts = self.run_compact()
        self.assertEqual(counts["errors"], 1)
        self.assertEqual(counts["audit_errors"], expected)
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse(pack.exists())

    def test_unmerged_monthly_pack_keeps_worktree_and_loose_notes_until_resolved(self):
        pack = self.month_dir.with_suffix(".zip")
        rel = pack.relative_to(self.root).as_posix()
        # Both sides of the Git index contain valid, different monthly ZIPs.
        stages = []
        for stage, name in ((3, "peer.md"), (2, "local.md")):
            with zipfile.ZipFile(pack, "w") as archive:
                archive.writestr(name, name.encode())
            oid = subprocess.check_output(["git", "-C", str(self.root), "hash-object", "-w", str(pack)]).strip()
            stages.append(b"100644 " + oid + f" {stage}\t{rel}\n".encode())
        subprocess.run(["git", "-C", str(self.root), "update-index", "--index-info"],
                       input=b"".join(reversed(stages)), check=True)
        worktree = pack.read_bytes()
        source, original = self.closed_note()
        other = self.month_dir.parent / "1999-12.zip"
        with zipfile.ZipFile(other, "w") as archive:
            archive.writestr("unaffected.md", b"ok")

        checked, errors = compact.verify_all_archives(self.root)
        self.assertEqual(checked, 2)
        self.assertEqual(len(errors), 1)
        self.assertIn(rel, errors[0])
        self.assertIn("Git", errors[0])
        counts = self.run_compact()
        self.assertEqual(counts["audit_errors"], errors)
        self.assertEqual(counts["errors"], 1)
        self.assertEqual(counts["audited"], 1)
        self.assertEqual(pack.read_bytes(), worktree)
        self.assertEqual(source.read_bytes(), original)

        with zipfile.ZipFile(pack, "a") as archive:
            archive.writestr("peer.md", b"peer.md")
        subprocess.run(["git", "-C", str(self.root), "add", "--", rel], check=True)
        counts = self.run_compact()
        self.assertEqual(counts["errors"], 0)
        self.assertEqual(counts["removed"], 1)
        with zipfile.ZipFile(pack) as archive:
            self.assertEqual(archive.namelist(), ["local.md", "peer.md", source.name])
            self.assertEqual(archive.read(source.name), original)

    def test_missing_restricted_or_unreadable_pack_does_not_disclose_path_as_missing(self):
        pack = self.month_dir.with_suffix(".zip")
        pack.write_bytes(b"indexed fixture")
        rel = pack.relative_to(self.root).as_posix()
        subprocess.run(["git", "-C", str(self.root), "add", "--", rel], check=True)
        pack.unlink()
        (self.root / ".gitignore").write_text(rel + "\n")
        self.assertEqual(compact.verify_all_archives(self.root), (0, []))
        self.assertEqual(self.run_compact()["audit_errors"], [])
        (self.root / ".gitignore").unlink()
        original_lstat = Path.lstat
        resolved_pack = pack.resolve()

        def prohibit_lstat(path):
            if path == resolved_pack:
                raise PermissionError("unavailable")
            return original_lstat(path)

        with patch.object(Path, "lstat", prohibit_lstat):
            self.assertEqual(compact.verify_all_archives(self.root),
                             (0, ["inbox/archive: 无法核对已知月包是否缺失"]))
            self.assertEqual(self.run_compact()["audit_errors"],
                             ["inbox/archive: 无法核对已知月包是否缺失"])

    def test_manual_full_verification_is_read_only_and_reports_all_corrupt_paths(self):
        one = self.inbox / "archive" / "1999-11.zip"
        two = self.inbox / "archive" / "1999-12.zip"
        one.write_bytes(b"bad one")
        two.write_bytes(b"bad two")
        before = (one.read_bytes(), two.read_bytes())
        checked, errors = compact.verify_all_archives(self.root)
        self.assertEqual(checked, 2)
        self.assertEqual(len(errors), 2)
        self.assertEqual(before, (one.read_bytes(), two.read_bytes()))
        self.assertFalse((self.root / compact.AUDIT_STATE_REL).exists())

    def test_damaged_or_symlinked_private_state_fails_closed(self):
        zip_path = self.inbox / "archive" / "1999-12.zip"
        zip_path.write_bytes(b"broken")
        state = self.root / compact.AUDIT_STATE_REL
        state.parent.mkdir(parents=True)
        state.write_text('{"version":1,"errors":[{"path":"../../outside.zip","reason":"x"}]}', encoding="utf-8")
        damaged = state.read_bytes()
        counts = self.run_compact()
        self.assertEqual(counts["errors"], 1)
        self.assertIn("状态无法安全读取", counts["audit_errors"][0])
        self.assertEqual(state.read_bytes(), damaged)

        state.unlink()
        outside = self.root / "outside.json"
        outside.write_text('{"version":1,"last_day":null,"last_month":null,"errors":[]}', encoding="utf-8")
        state.symlink_to(outside)
        counts = self.run_compact()
        self.assertEqual(counts["errors"], 1)
        self.assertIn("状态无法安全读取", counts["audit_errors"][0])
        self.assertEqual(outside.read_text(encoding="utf-8"), '{"version":1,"last_day":null,"last_month":null,"errors":[]}')

    def test_pinned_only_month_still_gets_audit(self):
        month_dir = self.inbox / "archive" / "1999-12"
        month_dir.mkdir()
        (month_dir / "pinned.md").write_text("unclosed", encoding="utf-8")
        zip_path = self.inbox / "archive" / "1999-12.zip"
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.writestr("old.md", b"valid")
        with patch.object(compact, "_audit_zip") as audit:
            counts = self.run_compact()
        self.assertEqual(counts["audited"], 1)
        audit.assert_called_once_with(zip_path.resolve())

    def test_verify_all_command_reports_paths(self):
        bad = self.inbox / "archive" / "1999-12.zip"
        bad.write_bytes(b"broken")
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("compact.py")), "--root", str(self.root), "--verify-all"],
            cwd=Path(__file__).parent.parent, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("inbox/archive/1999-12.zip", result.stdout)
        self.assertFalse((self.root / compact.AUDIT_STATE_REL).exists())


if __name__ == "__main__":
    unittest.main()
