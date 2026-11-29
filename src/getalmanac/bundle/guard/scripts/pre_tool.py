"""Run the applicable bundled guards in one interpreter per tool call."""
import sys

import brief_guard
import builder_git_guard
import config_guard
import delegate_guard
import guardlib
import no_verify_guard
import suite_guard


def check(tool, args, event):
    if tool in ("Agent", "Task"):
        return brief_guard.check(tool, args, event)
    if tool in ("Bash", "PowerShell"):
        checks = (lambda: config_guard.check(tool, args), lambda: no_verify_guard.check(tool, args),
                  lambda: suite_guard.check(tool, args, event), lambda: builder_git_guard.check(tool, args, event))
    else:
        checks = (lambda: config_guard.check(tool, args), lambda: delegate_guard.check(tool, args, event))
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
