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


if __name__ == "__main__":
    unittest.main()
