"""PreToolUse: a builder brief names one file and one test, with one or more change steps."""
import sys

import guardlib

REASON = ("A builder brief must follow one builder per file per behaviour: exactly one line `FILE: <one path>`, "
          "exactly one line `TEST: <test name>`, and one or more lines `CHANGE: <step>`. "
          "CHANGE can repeat while FILE and TEST appear exactly once. "
          "FILE must hold a single path with no comma and no whitespace.")


def _file_ok(value):
    value = value.strip()
    return bool(value) and "," not in value and not any(c.isspace() for c in value)


def _valid(prompt):
    lines = prompt.splitlines()
    files = [line[len("FILE: "):] for line in lines if line.startswith("FILE: ")]
    tests = [line for line in lines if line.startswith("TEST: ")]
    changes = [line for line in lines if line.startswith("CHANGE: ")]
    return len(files) == 1 and len(tests) == 1 and len(changes) >= 1 and _file_ok(files[0])


def check(tool_name, tool_input, payload):
    if tool_name != "Agent" or not isinstance(tool_input, dict):
        return None
    subagent_type = tool_input.get("subagent_type")
    if not isinstance(subagent_type, str):
        return None
    if not (subagent_type == "builder" or subagent_type.endswith(":builder")):
        return None
    prompt = tool_input.get("prompt")
    if not isinstance(prompt, str):
        return None
    return None if _valid(prompt) else REASON


if __name__ == "__main__":
    sys.exit(guardlib.run(check, payload=True))
