import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class GitWorkspaceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.target = base / "target"
        self.caller = base / "caller"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        for repo in (self.target, self.caller):
            repo.mkdir()
            self.git(repo, "init", "-q")
            (repo / "inbox" / "archive").mkdir(parents=True)
        for name in ("compact.py", "maintain.py"):
            shutil.copyfile(Path(__file__).with_name(name), self.target / "inbox" / name)

    def git(self, repo, *args, **env):
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            env={**self.env, **env}, check=True, capture_output=True,
        )

    def cli(self, name, action, *, explicit_root=True, **env):
        args = ["--root", str(self.target)] if explicit_root else []
        return subprocess.run(
            [sys.executable, "-B", str(self.target / "inbox" / name), *args, action],
            cwd=self.caller if explicit_root else self.target, env={**self.env, **env},
            capture_output=True, text=True,
        )

    def test_verify_all_uses_only_target_index(self):
        wanted = "inbox/archive/2000-01.zip"
        path = self.target / wanted
        path.write_bytes(b"tracked target fixture")
        self.git(self.target, "add", "--", wanted)
        path.unlink()
        foreign = {"GIT_INDEX_FILE": str(self.caller / ".git" / "index")}
        missing = self.cli("compact.py", "--verify-all", **foreign)
        self.assertEqual(missing.returncode, 1, missing.stdout)
        self.assertIn(wanted, missing.stdout)

        other = "inbox/archive/2001-03.zip"
        (self.caller / other).write_bytes(b"caller fixture")
        self.git(self.caller, "add", "--", other)
        checked = self.cli("compact.py", "--verify-all", explicit_root=False,
                           GIT_DIR=str(self.caller / ".git"), **foreign)
        self.assertEqual(checked.returncode, 1, checked.stdout)
        self.assertIn(wanted, checked.stdout)
        self.assertNotIn(other, checked.stdout)

    def test_report_uses_target_content_history(self):
        rel = "inbox/note.md"
        (self.target / rel).write_text("target history\n", encoding="utf-8")
        self.git(self.target, "add", "--", rel)
        date = "2000-01-01T12:00:00Z"
        self.git(self.target, "-c", "user.name=Fixture", "-c",
                 "user.email=fixture@example.invalid", "commit", "-qm", "note",
                 GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
        for env in [
            {},
            {"GIT_DIR": str(self.caller / ".git")},
            {"GIT_INDEX_FILE": str(self.caller / ".git" / "index")},
            {"GIT_OBJECT_DIRECTORY": str(self.caller / ".git" / "objects")},
        ]:
            with self.subTest(environment=list(env)):
                checked = self.cli("maintain.py", "report", **env)
                self.assertEqual(checked.returncode, 0, checked.stderr)
                self.assertIn(rel + "\t超过14天待核", checked.stdout)

    def test_report_keeps_global_excludes(self):
        (self.target / "inbox" / "hidden.md").write_text("fixture\n", encoding="utf-8")
        (self.target / "inbox" / "open.md").write_text("fixture\n", encoding="utf-8")
        excludes = self.target.parent / "excludes"
        excludes.write_text("inbox/hidden.md\n", encoding="utf-8")
        config = self.target.parent / "global-config"
        self.git(self.target, "config", "--file", str(config), "core.excludesFile", str(excludes))
        report = self.cli("maintain.py", "report", explicit_root=False,
                          GIT_CONFIG_GLOBAL=str(config), GIT_DIR=str(self.caller / ".git"))
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertIn("inbox/open.md", report.stdout)
        self.assertNotIn("inbox/hidden.md", report.stdout)


if __name__ == "__main__":
    unittest.main()
