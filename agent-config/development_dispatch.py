#!/usr/bin/env python3
"""Show the development dispatch decision for a Home Repo session."""

import argparse
import json
from pathlib import Path
import subprocess
import sys


BINDINGS = Path(__file__).resolve().parent / "config/development-dispatch.json"
PREFERENCE_HELPER = "~/.agents/skills/development-executor/scripts/preference.py"


def development_executor_binding(require_orca):
    helper = Path(PREFERENCE_HELPER).expanduser()
    result = subprocess.run(
        [sys.executable, str(helper), "show"], capture_output=True, text=True, timeout=10,
    )
    if result.returncode:
        detail = result.stderr.strip() or f"exit code {result.returncode}"
        raise ValueError(f"development-executor preference check failed: {detail}")

    preference = json.loads(result.stdout)
    if not isinstance(preference, dict) or type(preference.get("enabled")) is not bool:
        raise ValueError("development-executor returned an invalid preference")
    if not preference["enabled"]:
        return {}

    executor = preference["executor"]
    if executor != "codex":
        return {"channel": "orca", "executor": executor}
    return {
        "channel": "orca" if require_orca else "native",
        "executor": executor,
        "model": preference["model"],
        "effort": preference["effort"],
    }


def resolve(agent, *, dispatched=False, require_orca=False):
    agent = agent.strip().lower()
    if agent == "agy":
        agent = "antigravity"
    if not agent:
        raise ValueError("the current agent ID is required")
    if dispatched:
        return {"role": "worker", "executor": agent, "channel": "assigned"}

    decision = {"role": "router", "router": agent, "channel": "direct"}
    bindings = json.loads(BINDINGS.read_text(encoding="utf-8"))
    if not isinstance(bindings, dict):
        raise ValueError("development dispatch bindings must be a JSON object")
    binding = bindings.get(agent, {})
    if binding == {"source": "development-executor"}:
        binding = development_executor_binding(require_orca)
    elif not isinstance(binding, dict) or binding.keys() - {"channel", "executor", "model", "effort"}:
        raise ValueError(f"invalid development dispatch binding for {agent}")
    return {**decision, **binding}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", required=True, help="Agent ID of the current session")
    parser.add_argument("--dispatched", action="store_true", help="Use the existing explicit assignment")
    parser.add_argument("--require-orca", action="store_true", help="The Codex entry requires Orca for this task")
    args = parser.parse_args(argv)
    try:
        decision = resolve(args.agent, dispatched=args.dispatched, require_orca=args.require_orca)
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"Error: {exc}\n")
    print(json.dumps(decision, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
