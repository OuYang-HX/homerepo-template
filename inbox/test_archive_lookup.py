from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile


class ArchiveLookupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.month = self.root / "inbox/archive/2020-01"
        self.month.mkdir(parents=True)

    def write_zip(self, rows):
        with zipfile.ZipFile(self.month.with_suffix(".zip"), "w") as archive:
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", message="Duplicate name:", category=UserWarning)
                for name, content in rows:
                    archive.writestr(name, content)

    def search(self, query, *options, status=0):
        command = [sys.executable, str(Path(__file__).with_name("search_archive.py")),
                   query, "--root", str(self.root), *options]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, status, result.stderr)
        return result

    def set_text_conflict(self, rel, current, other):
        git = ["git", "-C", str(self.root)]
        stages = []
        for stage, text in ((2, current), (3, other)):
            oid = subprocess.check_output(git + ["hash-object", "-w", "--stdin"], input=text.encode()).strip()
            stages.append(b"100644 " + oid + f" {stage}\t{rel}\n".encode())
        subprocess.run(git + ["update-index", "--index-info"], input=b"".join(stages), check=True)
        (self.root / rel).write_text(current, encoding="utf-8")

    def test_same_name_variants_are_discoverable_in_both_search_modes(self):
        (self.month / "case.md").write_text("T7 preview\n", encoding="utf-8")
        self.write_zip([("case.md", "T7 approved\n"), ("case.md", "T7 withdrawn\n"),
                        ("case.md", "T7 withdrawn\n")])
        locations = ["inbox/archive/2020-01/case.md", "inbox/archive/2020-01.zip[条目 1]!case.md",
                     "inbox/archive/2020-01.zip[条目 2]!case.md"]
        for options in ((), ("--check-target",)):
            with self.subTest(options=options):
                suffix = ":1\t源回执无" if options else ":1"
                common = self.search("T7", *options)
                self.assertEqual(common.stdout.splitlines(), [path + suffix for path in locations])
                specific = self.search("withdrawn", *options)
                self.assertEqual(specific.stdout.splitlines(), [locations[2] + suffix])
                for result in (common, specific):
                    self.assertIn("同名记录内容不同", result.stderr)
                    for location in locations:
                        self.assertIn(location, result.stderr)
                    self.assertNotIn("条目 3", result.stderr)
                absent = self.search("missing", *options)
                self.assertEqual((absent.stdout, absent.stderr), ("", ""))

    def test_identical_copy_is_deduplicated_only_within_its_name_and_month(self):
        content = "same evidence\n"
        (self.month / "case.md").write_text(content, encoding="utf-8")
        self.write_zip([("case.md", content), ("case.md", content), ("other.md", content)])
        later = self.month.with_name("2020-02")
        later.mkdir()
        (later / "case.md").write_text(content, encoding="utf-8")
        result = self.search("same evidence")
        self.assertEqual(result.stdout.splitlines(),
                         ["inbox/archive/2020-01/case.md:1", "inbox/archive/2020-01.zip!other.md:1",
                          "inbox/archive/2020-02/case.md:1"])
        self.assertEqual(result.stderr, "")

    def test_incomplete_git_index_preserves_visible_matches_and_reports_unavailable_versions(self):
        git = ["git", "-C", str(self.root)]
        subprocess.run(git + ["init", "-q"], check=True)
        affected = "inbox/archive/2020-01.zip"
        stages = []
        for stage, state in ((2, "hidden side"), (3, "visible side")):
            self.write_zip([("case.md", "T7 " + state)])
            oid = subprocess.check_output(git + ["hash-object", "-w", affected], text=True).strip()
            stages.append(f"100644 {oid} {stage}\t{affected}\n")
        subprocess.run(git + ["update-index", "--index-info"], input="".join(stages), text=True, check=True)
        missing = self.month.with_name("2020-02.zip")
        with zipfile.ZipFile(missing, "w") as archive:
            archive.writestr("missing.md", "T7 missing side")
        subprocess.run(git + ["add", "--", str(missing)], check=True)
        missing.unlink()
        with zipfile.ZipFile(self.month.with_name("2020-03.zip"), "w") as archive:
            archive.writestr("healthy.md", "T7 healthy source")

        for query, expected_hits in (("T7", 2), ("hidden side", 0)):
            with self.subTest(query=query):
                result = self.search(query, "--check-target", status=1)
                self.assertEqual(len(result.stdout.splitlines()), expected_hits)
                if expected_hits:
                    self.assertIn("2020-03.zip!healthy.md", result.stdout)
                    self.assertIn("2020-01.zip!case.md", result.stdout)
                self.assertIn(affected, result.stderr)
                self.assertIn("Git", result.stderr)
                self.assertIn("inbox/archive/2020-02.zip", result.stderr)
        subprocess.run(git + ["add", "--", affected], check=True)
        (self.root / ".gitignore").write_text("inbox/archive/2020-02.zip\n", encoding="utf-8")
        clean = self.search("T7")
        self.assertEqual(len(clean.stdout.splitlines()), 2)
        self.assertEqual(clean.stderr, "")
        self.assertFalse((self.root / ".local").exists())

    def test_missing_entire_archive_directory_still_invalidates_an_empty_search(self):
        git = ["git", "-C", str(self.root)]
        subprocess.run(git + ["init", "-q"], check=True)
        self.write_zip([("case.md", "known receipt")])
        package = self.month.with_suffix(".zip")
        subprocess.run(git + ["add", "--", str(package)], check=True)
        package.unlink()
        self.month.rmdir()
        self.month.parent.rmdir()
        result = self.search("known receipt", status=1)
        self.assertEqual(result.stdout, "")
        self.assertIn("inbox/archive/2020-01.zip", result.stderr)
        self.assertFalse((self.root / ".local").exists())

    def test_receipts_in_an_unmerged_zip_are_reported_as_single_side_evidence(self):
        git = ["git", "-C", str(self.root)]
        subprocess.run(git + ["init", "-q"], check=True)
        destination = self.root / "wiki/answer.md"
        destination.parent.mkdir()
        destination.write_text("confirmed\n", encoding="utf-8")
        receipts = {}
        for name, options in (("stable.md", ["--to", "wiki/answer.md"]), ("done.md", ["--no-followup"])):
            note = self.root / "inbox" / name
            note.write_text("T7 receipt\n", encoding="utf-8")
            subprocess.run([sys.executable, str(Path(__file__).with_name("maintain.py")), "--root", str(self.root),
                            "close", name, *options], capture_output=True, check=True)
            receipts[name] = note.read_bytes()
            note.unlink()
        affected = "inbox/archive/2020-01.zip"
        stages = []
        for stage, rows in ((2, [("reopened.md", "T7 reopened")]), (3, list(receipts.items()))):
            self.write_zip(rows)
            oid = subprocess.check_output(git + ["hash-object", "-w", affected], text=True).strip()
            stages.append(f"100644 {oid} {stage}\t{affected}\n")
        subprocess.run(git + ["update-index", "--index-info"], input="".join(stages), text=True, check=True)
        (self.month / "loose.md").write_bytes(receipts["done.md"])
        with zipfile.ZipFile(self.month.with_name("2020-03.zip"), "w") as healthy:
            healthy.writestr("stable.md", receipts["stable.md"])
        partial = self.search("T7", "--check-target", status=1)
        for name in receipts:
            self.assertIn(f"{affected}!{name}:1\tGit 月包冲突", partial.stdout)
        self.assertIn("2020-01/loose.md:1\t当时无后续", partial.stdout)
        self.assertIn("2020-03.zip!stable.md:1\t相同\twiki/answer.md", partial.stdout)
        subprocess.run(git + ["add", "--", affected], check=True)
        resolved = self.search("T7", "--check-target")
        self.assertIn(f"{affected}!stable.md:1\t相同\twiki/answer.md", resolved.stdout)
        self.assertIn(f"{affected}!done.md:1\t当时无后续", resolved.stdout)

    def test_conflicted_markdown_sources_follow_each_search_scope_and_keep_healthy_hits(self):
        git = ["git", "-C", str(self.root)]
        subprocess.run(git + ["init", "-q"], check=True)
        loose = "inbox/archive/2020-01/step.md"
        top = "inbox/review.md"
        ignored = "inbox/archive/2020-01/hidden.md"
        for rel in (loose, top, ignored, "inbox/README.md"):
            self.set_text_conflict(rel, "T7 preview", "revoked")
        (self.root / ".gitignore").write_text(ignored + "\n", encoding="utf-8")
        self.write_zip([("healthy.md", "T7 confirmed")])
        partial = self.search("revoked", status=1)
        self.assertEqual(partial.stdout.strip(), loose + "[Git 阶段 3]:1")
        self.assertIn(loose, partial.stderr)
        for rel in (top, ignored, "inbox/README.md"):
            self.assertNotIn(rel, partial.stderr)
        extended = self.search("T7", "--check-target", status=1)
        self.assertIn("2020-01.zip!healthy.md:1\t源回执无", extended.stdout)
        for rel in (loose, top):
            self.assertIn(rel + "[工作树、Git 阶段 2]:1\t源文件有未合并的 Git 版本", extended.stdout)
            self.assertIn(rel, extended.stderr)
        self.assertNotIn(ignored, extended.stdout + extended.stderr)
        (self.root / loose).write_text("working draft", encoding="utf-8")
        self.assertEqual(self.search("working draft", status=1).stdout.strip(), loose + "[工作树]:1")
        (self.root / loose).unlink()
        self.assertEqual(self.search("preview", status=1).stdout.strip(), loose + "[Git 阶段 2]:1")
        self.assertIn(loose, self.search("absent", status=1).stderr)
        subprocess.run(git + ["add", "-u", "--", loose, top], check=True)
        self.assertEqual(self.search("absent", "--check-target").stderr, "")

    def test_missing_month_can_search_identical_merge_sides_without_certifying_their_receipt(self):
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        note = self.root / "inbox/one.md"
        note.write_text("T7 corrected\n", encoding="utf-8")
        subprocess.run([sys.executable, str(Path(__file__).with_name("maintain.py")), "--root", str(self.root),
                        "close", note.name, "--no-followup"], capture_output=True, check=True)
        payload = note.read_text(encoding="utf-8")
        note.unlink()
        rel = "inbox/archive/2020-01/case[1].md"
        self.set_text_conflict(rel, payload, payload)
        (self.root / rel).unlink()
        self.month.rmdir()
        self.month.parent.rmdir()
        result = self.search("T7", "--check-target", status=1)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertIn(rel + "[Git 阶段 2、Git 阶段 3]:1\t源文件有未合并", result.stdout)
        self.assertNotIn("当时无后续", result.stdout)

    def test_git_symlink_stage_and_hidden_sources_are_not_searched(self):
        git = ["git", "-C", str(self.root)]
        subprocess.run(git + ["init", "-q"], check=True)
        rel = "inbox/archive/2020-01/mixed.md"
        self.set_text_conflict(rel, "external link target", "regular correction")
        symlink_oid = subprocess.check_output(git + ["hash-object", "-w", "--stdin"], input=b"private-only").strip()
        subprocess.run(git + ["update-index", "--index-info"],
                       input=b"120000 " + symlink_oid + f" 2\t{rel}\n".encode(), check=True)
        (self.root / rel).unlink()
        for restricted in ("inbox/.hidden.md", "inbox/alias.md"):
            self.set_text_conflict(restricted, "private-only", "private-only")
        alias = self.root / "inbox/alias.md"
        alias.unlink()
        alias.symlink_to(self.root / "inbox/.hidden.md")

        hidden = self.search("private-only", "--check-target", status=1)
        self.assertEqual(hidden.stdout, "")
        self.assertNotIn(".hidden.md", hidden.stderr)
        self.assertNotIn("alias.md", hidden.stderr)
        safe = self.search("regular correction", status=1)
        self.assertEqual(safe.stdout.strip(), rel + "[Git 阶段 3]:1")

    def test_unavailable_git_blob_keeps_readable_versions_and_reports_partial_search(self):
        git = ["git", "-C", str(self.root)]
        subprocess.run(git + ["init", "-q"], check=True)
        rel = "inbox/archive/2020-01/note.md"
        missing_oid = subprocess.check_output(git + ["hash-object", "--stdin"], input=b"unwritten blob").strip()
        for missing, readable in ((2, 3), (3, 2)):
            with self.subTest(missing_stage=missing):
                self.set_text_conflict(rel, "T7 first side", "T7 second side")
                (self.root / rel).unlink()
                subprocess.run(git + ["update-index", "--index-info"],
                               input=b"100644 " + missing_oid + f" {missing}\t{rel}\n".encode(), check=True)
                partial = self.search("T7", status=1)
                self.assertEqual(partial.stdout.strip(), rel + f"[Git 阶段 {readable}]:1")
                self.assertIn("检索范围不完整", partial.stderr)
                self.assertIn("Git 冲突侧无法完整读取", partial.stderr)

    def test_target_matching_one_side_of_unresolved_git_merge_is_not_certified(self):
        git = ["git", "-C", str(self.root)]
        subprocess.run(git + ["init", "-q"], check=True)
        (self.root / "wiki").mkdir()
        target = "wiki/answer[1].md"
        (self.root / target).write_text("state A", encoding="utf-8")
        source = self.root / "inbox/note.md"
        source.write_text("T7 source", encoding="utf-8")
        close = [sys.executable, str(Path(__file__).with_name("maintain.py")), "--root", str(self.root),
                 "close", source.name, "--to", target]
        subprocess.run(close, capture_output=True, check=True)
        self.write_zip([(source.name, source.read_bytes())])
        source.unlink()
        self.set_text_conflict(target, "state A", "state B")
        self.assertEqual(self.search("unrelated", "--check-target").stderr, "")
        self.assertEqual(self.search("T7").stderr, "")
        partial = self.search("T7", "--check-target", status=1)
        self.assertIn("目标有未合并的 Git 版本", partial.stdout)
        self.assertIn(target, partial.stderr)
        self.assertNotIn("相同", partial.stdout)
        (self.root / target).unlink()
        removed = self.search("T7", "--check-target", status=1)
        self.assertIn("目标有未合并的 Git 版本", removed.stdout)
        (self.root / target).write_text("state A", encoding="utf-8")
        subprocess.run(git + ["--literal-pathspecs", "add", "--", target], check=True)
        resolved = self.search("T7", "--check-target")
        self.assertIn("相同\t" + target, resolved.stdout)
        self.assertEqual(resolved.stderr, "")

    def test_damaged_member_does_not_hide_readable_members_later_in_the_same_zip(self):
        self.write_zip([("broken.md", "damage this body"), ("healthy.md", "T7 confirmed")])
        package = self.month.with_suffix(".zip")
        original = package.read_bytes()
        self.assertEqual(original.count(b"damage this body"), 1)
        package.write_bytes(original.replace(b"damage this body", b"Damage this body"))
        result = self.search("T7", status=1)
        self.assertEqual(result.stdout.strip(), "inbox/archive/2020-01.zip!healthy.md:1")
        self.assertIn("inbox/archive/2020-01.zip!broken.md", result.stderr)
        package.write_bytes(original)
        self.assertEqual(self.search("T7").stderr, "")


if __name__ == "__main__":
    unittest.main()
