"""PreToolUse: the lead (main thread) does not edit code or tests."""
import os
import re
import shlex
import sys

import config_guard
import guardlib

REASON = ("The lead does not edit code or tests. Dispatch almnc:architect (plan/tests/debug), "
          "almnc:builder (one file, from a brief), or almnc:handyman (mechanical edits).")

_dest = re.compile(r"\b(?:tee|cp|mv)\b|\b(?:sed|perl)\s+-\w*i", re.I)


def _protected(path, cwd):
    path = path.strip("\"'")
    if not path:
        return False
    full = os.path.normpath(os.path.join(cwd or os.getcwd(), os.path.expanduser(path)))
    here = full
    while True:
        if os.path.exists(os.path.join(here, ".git")):
            rel = os.path.relpath(full, here).replace("\\", "/")
            return rel.split("/")[0] in ("src", "tests")
        parent = os.path.dirname(here)
        if parent == here:
            return False
        here = parent


def _targets(part):
    found = list(config_guard._redirect.findall(part))
    if _dest.search(part):
        try:
            words = shlex.split(part, posix=False)
        except ValueError:
            words = part.split()
        words = [w for w in words if not w.startswith("-")]
        if re.search(r"\b(?:cp|mv)\b", part):
            found.append(words[-1])
        else:
            found.extend(words[1:])  # tee and sed/perl -i: every file argument is written
    return found


def check(tool, args, event):
    if event.get("agent_type"):
        return None
    cwd = event.get("cwd")
    if tool in ("Bash", "PowerShell"):
        for part in config_guard._split.split(args.get("command", "")):
            if any(_protected(t, cwd) for t in _targets(part)):
                return REASON
        return None
    path = args.get("file_path") or args.get("notebook_path")
    if path and _protected(path, cwd):
        return REASON
    return None


if __name__ == "__main__":
    sys.exit(guardlib.run(check, payload=True))
