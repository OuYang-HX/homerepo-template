import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class UnmergedSessionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.git("init", "-q")
        (self.root / "inbox").mkdir()
        (self.root / "wiki").mkdir()

    def git(self, *args, data=None):
        return subprocess.run(
            ["git", "-C", str(self.root), *args], env=self.env, input=data,
            check=True, capture_output=True,
        ).stdout

    def cli(self, *args, check=True):
        return subprocess.run(
            [sys.executable, "-B", str(Path(__file__).with_name("maintain.py")),
             "--root", str(self.root), *args],
            env=self.env, check=check, capture_output=True, text=True,
        )

    def conflict(self, path, stages):
        rel = path.relative_to(self.root).as_posix()
        entries = []
        for stage, body in sorted(stages.items()):
            oid = self.git("hash-object", "-w", "--stdin", data=body).strip()
            entries.append(b"100644 " + oid + f" {stage}\t{rel}\n".encode())
        self.git("update-index", "--index-info", data=b"".join(entries))
        self.assertEqual(len(self.git("ls-files", "-u", "--", rel).splitlines()), len(stages))

    def note(self, name):
        path = self.root / "inbox" / name
        path.write_bytes(b"fixture note\n")
        return path

    def close(self, path, *args):
        self.cli("close", path.name, *args)
        original = path.read_bytes()
        receipt = json.loads(original.split(b"<!-- inbox-maintain:v1:")[-1].split(b" -->")[0])
        archive = path.parent / "archive" / receipt["closed"][:7] / path.name
        return original, archive

    def test_report_and_close_respect_conflicts_even_when_source_is_absent(self):
        source = self.note("open.md")
        original = source.read_bytes()
        self.conflict(source, {2: original, 3: b"peer note\n"})
        refused = self.cli("close", source.name, "--no-followup", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(source.read_bytes(), original)
        for on_disk in (True, False):
            with self.subTest(on_disk=on_disk):
                if not on_disk:
                    source.unlink()
                report = self.cli("report").stdout
                prefix = f"{source.relative_to(self.root)}\t"
                row = next((line for line in report.splitlines() if line.startswith(prefix)), "")
                self.assertIn("冲突", row)
                self.assertEqual(source.exists(), on_disk)
        pending = self.cli("run", check=False)
        self.assertNotEqual(pending.returncode, 0)
        self.assertIn(source.name, pending.stdout)
        self.assertFalse(source.exists())
        self.git("checkout", "--ours", "--", "inbox/open.md")
        self.git("add", "--", "inbox/open.md")
        self.close(source, "--no-followup")

        draft = self.note("draft.md")
        target = self.root / "wiki" / "target.md"
        target.write_bytes(b"local destination\n")
        self.conflict(target, {2: target.read_bytes(), 3: b"peer destination\n"})
        before = draft.read_bytes()
        refused = self.cli("close", draft.name, "--to", "wiki/target.md", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(draft.read_bytes(), before)
        self.git("add", "--", "wiki/target.md")
        self.close(draft, "--to", "wiki/target.md")

    def test_run_holds_only_conflicted_sources_destinations_and_archive_paths(self):
        target = self.root / "wiki" / "target.md"
        target.write_bytes(b"local destination\n")
        notes = []
        for name, args in [
            ("source.md", ["--no-followup"]), ("bound.md", ["--to", "wiki/target.md"]),
            ("archive-path.md", ["--no-followup"]), ("ready.md", ["--no-followup"]),
        ]:
            path = self.note(name)
            original, archive = self.close(path, *args)
            notes.append((path, original, archive))
        source, body, _ = notes[0]
        missing_archive = notes[2][2]
        self.conflict(source, {2: body, 3: b"peer source\n"})
        self.conflict(target, {2: target.read_bytes(), 3: b"peer target\n"})
        target.unlink()
        self.conflict(missing_archive, {1: b"prior archive\n", 3: b"peer archive\n"})
        self.assertFalse(missing_archive.exists())

        result = self.cli("run", check=False)
        self.assertNotEqual(result.returncode, 0)
        for path, original, archive in notes[:3]:
            self.assertEqual(path.read_bytes(), original)
            self.assertFalse(archive.exists())
        ready, ready_body, ready_archive = notes[3]
        self.assertFalse(ready.exists())
        self.assertEqual(ready_archive.read_bytes(), ready_body)
        self.assertFalse(target.exists())

        self.git("checkout", "--ours", "--", "wiki/target.md")
        self.git("add", "--", "inbox/source.md", "wiki/target.md")
        self.git("add", "-u", "--", missing_archive.relative_to(self.root).as_posix())
        self.assertFalse(self.git("ls-files", "-u"))
        self.cli("run")
        for path, original, archive in notes[:3]:
            self.assertFalse(path.exists())
            self.assertEqual(archive.read_bytes(), original)

    def test_link_only_in_peer_stage_keeps_original_target(self):
        held = self.note("held.md")
        held_body, held_archive = self.close(held, "--no-followup")
        ready = self.note("ready.md")
        ready_body, ready_archive = self.close(ready, "--no-followup")
        page = self.root / "wiki" / "reference.md"
        self.conflict(page, {2: b"local text\n", 3: b"[source](../inbox/held.md)\n"})
        self.git("checkout", "--ours", "--", "wiki/reference.md")
        self.assertNotIn(b"held.md", page.read_bytes())
        self.cli("run", check=False)
        self.assertTrue(held.is_file(), "the peer's referenced target was moved")
        self.assertEqual(held.read_bytes(), held_body)
        self.assertFalse(held_archive.exists())
        self.assertFalse(ready.exists())
        self.assertEqual(ready_archive.read_bytes(), ready_body)

        self.git("checkout", "--theirs", "--", "wiki/reference.md")
        self.git("add", "--", "wiki/reference.md")
        self.cli("run")
        self.assertIn(b"../inbox/held.md", page.read_bytes())
        self.assertEqual(held.read_bytes(), held_body)
        page.write_bytes(b"resolved without the reference\n")
        self.git("add", "--", "wiki/reference.md")
        self.cli("run")
        self.assertFalse(held.exists())
        self.assertEqual(held_archive.read_bytes(), held_body)


if __name__ == "__main__":
    unittest.main()
