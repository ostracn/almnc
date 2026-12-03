"""Run the applicable bundled guards in one interpreter per tool call."""
import re
import sys

import agent_tools_guard
import config_guard
import guardlib
import lead_guard
import merge_guard
import no_verify_guard
import reviews_guard
import suite_guard


def _merge_check(tool, args, event):
    try:
        return merge_guard.check(tool, args, event)
    except Exception:
        command = args.get("command") if isinstance(args, dict) else args
        if re.search("push|merge", str(command), re.I):
            return merge_guard.BLOCKED  # A crash must not let a push or merge through.
        raise


def check(tool, args, event):
    if tool in ("Bash", "PowerShell"):
        checks = (lambda: config_guard.check(tool, args), lambda: no_verify_guard.check(tool, args),
                  lambda: _merge_check(tool, args, event), lambda: suite_guard.check(tool, args, event),
                  lambda: reviews_guard.check(tool, args, event.get("cwd")),
                  lambda: lead_guard.check(tool, args, event), lambda: agent_tools_guard.check(tool, args, event))
    else:
        checks = (lambda: config_guard.check(tool, args), lambda: reviews_guard.check(tool, args, event.get("cwd")),
                  lambda: lead_guard.check(tool, args, event), lambda: agent_tools_guard.check(tool, args, event))
    ask = None
    for guard in checks:
        try:
            reason = guard()
        except Exception:
            continue  # A malformed payload for one guard cannot disable the others.
        if isinstance(reason, str) and reason:
            return reason
        if reason:
            ask = reason
    return ask


if __name__ == "__main__":
    sys.exit(guardlib.run(check, payload=True))
