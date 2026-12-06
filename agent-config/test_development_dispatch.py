import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "development_dispatch", Path(__file__).with_name("development_dispatch.py"),
)
development_dispatch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(development_dispatch)


class DevelopmentDispatchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        bindings = Path(directory.name) / "bindings.json"
        bindings.write_text(json.dumps({
            "codex": {"source": "development-executor"},
            "antigravity": {"channel": "orca", "executor": "sample-worker"},
        }), encoding="utf-8")
        binding_patch = patch.object(development_dispatch, "BINDINGS", bindings)
        binding_patch.start()
        self.addCleanup(binding_patch.stop)

    def mock_preference(self, **preference):
        check = patch.object(development_dispatch.subprocess, "run")
        self.addCleanup(check.stop)
        run = check.start()
        run.return_value = subprocess.CompletedProcess([], 0, json.dumps(preference), "")
        return run

    def test_direct_antigravity_uses_its_orca_binding(self):
        bindings = json.loads(development_dispatch.BINDINGS.read_text(encoding="utf-8"))
        with patch.object(development_dispatch.subprocess, "run") as run:
            decision = development_dispatch.resolve("antigravity")
        run.assert_not_called()
        self.assertEqual(decision, {
            "role": "router", "router": "antigravity", **bindings["antigravity"],
        })

    def test_direct_codex_keeps_the_readback_model_on_either_channel(self):
        run = self.mock_preference(enabled=True, executor="codex", model="sample-model", effort="low")
        decision = development_dispatch.resolve("codex")
        self.assertEqual(decision, {
            "role": "router", "router": "codex", "channel": "native",
            "executor": "codex", "model": "sample-model", "effort": "low",
        })
        helper = Path(development_dispatch.PREFERENCE_HELPER).expanduser()
        self.assertEqual(run.call_args.args[0], [sys.executable, str(helper), "show"])
        self.assertEqual(development_dispatch.resolve("codex", require_orca=True), {**decision, "channel": "orca"})

    def test_dispatched_codex_executes_without_consulting_router_settings(self):
        with patch.object(development_dispatch, "BINDINGS", None):
            decision = development_dispatch.resolve("codex", dispatched=True, require_orca=True)
        self.assertEqual(decision, {"role": "worker", "executor": "codex", "channel": "assigned"})

    def test_unbound_entry_stays_direct(self):
        with patch.object(development_dispatch.subprocess, "run") as run:
            decision = development_dispatch.resolve("claude")
        run.assert_not_called()
        self.assertEqual(decision, {"role": "router", "router": "claude", "channel": "direct"})

    def test_codex_with_disabled_or_unconfigured_preference_stays_direct(self):
        run = self.mock_preference(enabled=False, executor="codex", status="disabled")
        direct = {"role": "router", "router": "codex", "channel": "direct"}
        self.assertEqual(development_dispatch.resolve("codex"), direct)
        run.return_value.stdout = json.dumps({"enabled": False, "executor": None, "status": "unconfigured"})
        self.assertEqual(development_dispatch.resolve("codex"), direct)

    def test_codex_applies_a_non_codex_executor_through_orca(self):
        self.mock_preference(enabled=True, executor="antigravity")
        self.assertEqual(development_dispatch.resolve("codex"), {
            "role": "router", "router": "codex", "channel": "orca", "executor": "antigravity",
        })

    def test_failed_preference_readback_surfaces_the_error(self):
        run = self.mock_preference()
        run.return_value = subprocess.CompletedProcess([], 1, "", "Malformed JSON")
        with self.assertRaisesRegex(ValueError, "development-executor preference check failed: Malformed JSON"):
            development_dispatch.resolve("codex")


if __name__ == "__main__":
    unittest.main()
