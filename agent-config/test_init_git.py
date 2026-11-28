import codecs
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class InitGitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.home.mkdir()
        self.xdg = self.home / ".config"
        (self.xdg / "git").mkdir(parents=True)
        self.repo = Path(tmp.name) / "checkout"
        config = self.repo / "agent-config"
        (config / "config").mkdir(parents=True)
        source = Path(__file__).resolve().parent
        for name in ("init_git.py", "config/gitignore-global"):
            shutil.copyfile(source / name, config / name)
        self.env = {k: os.environ[k] for k in ("PATH", "SystemRoot") if k in os.environ}
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home),
                        XDG_CONFIG_HOME=str(self.xdg), GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q")

    def command(self, *args, check=True):
        return subprocess.run(args, cwd=self.repo, env=self.env, check=check,
                              text=True, capture_output=True)

    def git(self, *args, check=True):
        return self.command("git", *args, check=check)

    def init(self, mode, check=True):
        return self.command(sys.executable, "agent-config/init_git.py", mode, check=check)

    def test_reads_both_global_files_and_includes(self):
        self.git("config", "--file", str(self.xdg / "git/config"), "include.path", "team")
        team = self.xdg / "git/team"
        self.git("config", "--file", str(team), "rerere.enabled", "false")
        self.git("config", "--file", str(team), "core.excludesFile", "~/team.ignore")
        personal = self.home / ".gitconfig"
        self.git("config", "--file", str(personal), "user.name", "Fixture")
        initial = personal.read_bytes()
        ignore = self.home / "team.ignore"

        self.init("--check")
        self.assertFalse(ignore.exists())
        self.assertEqual(personal.read_bytes(), initial)
        self.init("--apply")
        self.assertEqual(self.git("config", "--get", "rerere.enabled").stdout.strip(), "false")
        self.assertEqual(self.git("config", "--get", "rerere.autoupdate").stdout.strip(), "true")
        self.git("check-ignore", "--quiet", ".notes/memo")
        self.assertFalse((self.xdg / "git/ignore").exists())
        first = (ignore.read_bytes(), personal.read_bytes())
        self.init("--apply")
        self.assertEqual((ignore.read_bytes(), personal.read_bytes()), first)

    def test_home_global_wins_over_xdg_and_local_settings_do_not_steer_writes(self):
        for path, ignore in ((self.xdg / "git/config", "xdg.ignore"),
                             (self.home / ".gitconfig", "home.ignore")):
            self.git("config", "--file", str(path), "core.excludesFile", "~/" + ignore)
        self.git("config", "--local", "core.excludesFile", "~/repo.ignore")
        self.git("config", "--local", "rerere.enabled", "false")
        self.init("--apply")
        self.assertTrue((self.home / "home.ignore").is_file())
        self.assertFalse((self.home / "xdg.ignore").exists())
        self.assertFalse((self.home / "repo.ignore").exists())
        self.assertEqual(self.git("config", "--global", "rerere.enabled").stdout.strip(), "true")
        self.assertEqual(self.git("config", "rerere.enabled").stdout.strip(), "false")

    def test_preview_reports_git_config_conflict_with_global_writes(self):
        personal = self.home / ".gitconfig"
        self.git("config", "--file", str(personal), "rerere.enabled", "false")
        first = personal.read_bytes()
        self.env["GIT_CONFIG"] = str(self.home / "other.config")
        for mode in ("--check", "--apply"):
            result = self.init(mode, check=False)
            self.assertEqual(result.returncode, 1)
            self.assertIn("GIT_CONFIG", result.stderr)
        self.assertEqual(personal.read_bytes(), first)
        self.assertFalse((self.xdg / "git/ignore").exists())

    @unittest.skipIf(os.name == "nt", "requires POSIX filename bytes")
    def test_configured_path_preserves_raw_filename_bytes(self):
        ignore = self.home / "ignore\rfile"
        self.git("config", "--global", "core.excludesFile", "~/ignore\rfile")
        self.git("config", "--local", "core.excludesFile", os.fsdecode(b"~/repo\xffignore"))
        self.init("--apply")
        self.assertTrue(ignore.is_file())
        self.assertFalse((self.home / "ignore\nfile").exists())
        self.git("config", "--local", "--unset", "core.excludesFile")
        self.git("check-ignore", "--quiet", "other.pyc")
        self.assertIn("already present", self.init("--check").stdout)

    def test_only_the_selected_global_ignore_path_needs_expansion(self):
        ignore = self.home / "global.ignore"
        self.git("config", "--global", "core.excludesFile", "~/global.ignore")
        self.git("config", "--local", "core.excludesFile", "~no-such-home-init-user/unused")
        self.init("--apply")
        self.assertTrue(ignore.is_file())
        self.git("config", "--local", "--unset", "core.excludesFile")
        self.git("check-ignore", "--quiet", "other.pyc")

    def test_bom_and_existing_rule_priority_survive_prepend_and_repeat(self):
        ignore = self.xdg / "git/ignore"
        original_rules = b"user-only.log\r\n!keep.pyc\r\n"
        ignore.write_bytes(codecs.BOM_UTF8 + original_rules)
        self.git("check-ignore", "--quiet", "user-only.log")
        self.init("--apply")
        self.git("check-ignore", "--quiet", "user-only.log")
        self.git("check-ignore", "--quiet", "other.pyc")
        self.assertEqual(self.git("check-ignore", "--quiet", "keep.pyc", check=False).returncode, 1)
        first = ignore.read_bytes()
        self.assertTrue(first.startswith(codecs.BOM_UTF8))
        self.assertTrue(first.endswith(original_rules))
        self.init("--apply")
        self.assertEqual(ignore.read_bytes(), first)

    def test_bare_cr_and_escaped_rules_remain_literal(self):
        ignore = self.xdg / "git/ignore"
        original = b"unrelated\r*.pyc\r\n\\#user\r\n\\!user\r\n!keep.pyc"
        ignore.write_bytes(original)
        self.assertEqual(self.git("check-ignore", "--quiet", "other.pyc", check=False).returncode, 1)
        self.init("--apply")
        self.git("check-ignore", "--quiet", "other.pyc")
        for name in ("#user", "!user"):
            self.git("check-ignore", "--quiet", name)
        self.assertEqual(self.git("check-ignore", "--quiet", "keep.pyc", check=False).returncode, 1)
        first = ignore.read_bytes()
        self.assertTrue(first.endswith(original))
        self.assertNotIn(b"\n", first.replace(b"\r\n", b""))
        self.init("--apply")
        self.assertEqual(ignore.read_bytes(), first)

    def test_template_bom_and_trailing_spaces_do_not_create_duplicate_rules(self):
        template = self.repo / "agent-config/config/gitignore-global"
        template.write_bytes(codecs.BOM_UTF8 + b"# defaults\r\n*.pyc\r\n*.pyo\r\n")
        ignore = self.xdg / "git/ignore"
        original = b"*.pyc   \r\n*.pyo\\ \r\n"
        ignore.write_bytes(original)
        self.git("check-ignore", "--quiet", "file.pyc")
        self.git("check-ignore", "--quiet", "file.pyo ")
        self.assertEqual(self.git("check-ignore", "--quiet", "file.pyo", check=False).returncode, 1)
        self.assertIn("add 1 missing rule", self.init("--check").stdout)
        self.assertEqual(ignore.read_bytes(), original)
        self.init("--apply")
        self.git("check-ignore", "--quiet", "file.pyo")
        self.assertEqual(ignore.read_bytes(), b"*.pyo\r\n" + original)
        self.assertIn("already present", self.init("--apply").stdout)
        self.assertEqual(ignore.read_bytes(), b"*.pyo\r\n" + original)

    def test_dangling_ignore_link_is_reported_before_writing_any_defaults(self):
        ignore = self.xdg / "git/ignore"
        try:
            ignore.symlink_to(self.home / "missing")
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")
        for mode in ("--check", "--apply"):
            result = self.init(mode, check=False)
            self.assertEqual(result.returncode, 1)
            self.assertIn("dangling", result.stderr)
        self.assertTrue(ignore.is_symlink())
        self.assertFalse((self.home / ".gitconfig").exists())
        self.assertFalse((self.xdg / "git/config").exists())


if __name__ == "__main__":
    unittest.main()
