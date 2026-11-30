"""PreToolUse: run only the test modules that cover a change; merge through the inspector."""
import sys

import guardlib

FULL_SUITE = "Run only the test modules that cover the change; CI runs the full suite."
MERGE = "Run the almanac:reviewer skill before merging. Use `almanac inspect-merge` when the inspector has passed so the reviewed head and CI are checked."


def _targets_test(tokens):
    return any(t.endswith(".py") or "tests/" in t or "::" in t for t in tokens)


def check(tool_name, tool_input, payload):
    if tool_name not in ("Bash", "PowerShell") or payload.get("agent_type"):
        return None
    command = str(tool_input.get("command") or "")
    tokens = command.split()
    if "unittest discover" in command:
        return FULL_SUITE
    if "pytest" in tokens and not _targets_test(tokens):
        return FULL_SUITE
    if "gh pr merge" in command:
        return {"ask": MERGE}
    return None


if __name__ == "__main__":
    sys.exit(guardlib.run(check, payload=True))
