import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class ProjectRouteTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        repos = self.root / "repos"
        repos.mkdir()
        self.index = repos / "README.md"
        self.script = repos / "resolve.py"
        shutil.copyfile(Path(__file__).with_name("resolve.py"), self.script)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        subprocess.run(["git", "init", "-q", str(self.root)], env=self.env, check=True)
        self.header = (
            "| 项目 ID | 目标 | 执行机器 | 工作目录 | 类型 | 仓库来源 |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
        )

    def cli(self, *args, **env):
        return subprocess.run(
            [sys.executable, str(self.script), *args], cwd=self.root,
            env={**self.env, **env}, capture_output=True, text=True,
        )

    def test_route_with_optional_outer_pipes(self):
        self.index.write_text(
            self.header
            + "| sample | main | node-a | ~/src/main | git | — |\n"
            + "sample | review | node-b | ~/src/review | git | —\n"
            + "| other | main | node-c | ~/src/other | directory | — |\n"
            + "## Notes | examples\n",
            encoding="utf-8",
        )
        for args, route in [
            (["sample"], "node-a\t~/src/main"),
            (["sample", "--target", "review"], "node-b\t~/src/review"),
            (["other"], "node-c\t~/src/other"),
        ]:
            with self.subTest(args=args):
                result = self.cli(*args, "--route")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.rstrip("\n"), route)

    def test_first_registration_starts_with_an_empty_catalog(self):
        blank = Path(__file__).parent / "examples" / "projects.example.md"
        shutil.copyfile(blank, self.index)
        example = self.cli("example-app", "--route")
        self.assertNotEqual(example.returncode, 0)
        self.assertIn("unknown project ID", example.stderr)
        with self.index.open("a", encoding="utf-8") as catalog:
            catalog.write("| mine | main | node | ~/my-dir | directory | — |\n")
        registered = self.cli("mine", "--route")
        self.assertEqual(registered.returncode, 0, registered.stderr)
        self.assertEqual(registered.stdout, "node\t~/my-dir\n")

    def test_git_check_uses_target_instead_of_callers_repository(self):
        self.index.write_text(
            self.header + "| sample | main | node-a | ~/src/sample | git | — |\n",
            encoding="utf-8",
        )
        target = self.root / "checkout"
        target.mkdir()
        override = self.root / "local" / "project-paths.json"
        override.parent.mkdir()
        override.write_text(json.dumps({"projects": {"sample": {"main": str(target)}}}))
        caller_git = {"GIT_DIR": str(self.root / ".git")}
        nested = self.cli("sample", **caller_git)
        self.assertNotEqual(nested.returncode, 0)
        self.assertIn("nested inside", nested.stderr)
        self.assertEqual(nested.stdout, "")

        subprocess.run(["git", "init", "-q", str(target)], env=self.env, check=True)
        valid = self.cli("sample", **caller_git, GIT_WORK_TREE=str(self.root))
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertEqual(valid.stdout.rstrip("\n"), str(target))


if __name__ == "__main__":
    unittest.main()
