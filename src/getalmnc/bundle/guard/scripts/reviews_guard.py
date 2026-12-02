"""PreToolUse: block writes into the almnc reviews folder; review records are written only by almnc red-check."""
import os
import re
import sys

import guardlib

BLOCKED = "The almnc reviews folder is written only by `almnc red-check SHA`; do not write, edit or redirect output into it."
SHELL_TOOLS = ("Bash", "PowerShell")
FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
SHELL_SPELLINGS = ("$almnc_home/reviews", "${almnc_home}/reviews", "$env:almnc_home/reviews")


def _normal(text):
    return str(text).replace("\\", "/").casefold().rstrip("/")


def _collapse_dots(text):
    while True:
        collapsed = re.sub(r"/(?!\.\.)[^/\s]+/\.\./", "/", text)
        if collapsed == text:
            return text
        text = collapsed


def _reviews_root():
    home = os.environ.get("ALMNC_HOME") or os.path.join(os.path.expanduser("~"), ".almnc")
    return _normal(os.path.abspath(os.path.join(os.path.expanduser(home), "reviews")))


def _target(args, cwd):
    path = str(args.get("file_path") or args.get("notebook_path") or "")
    if not path:
        return ""
    if cwd and not os.path.isabs(path):
        path = os.path.join(cwd, path)
    return _normal(os.path.abspath(path))


def check(tool, args, cwd=None):
    if tool in FILE_TOOLS:
        target = _target(args, cwd)
        root = _reviews_root()
        if target == root or target.startswith(root + "/"):
            return BLOCKED
        return None
    if tool in SHELL_TOOLS:
        command = _collapse_dots(_normal(args.get("command") or ""))
        if _reviews_root() in command or ".almnc/reviews" in command or any(s in command for s in SHELL_SPELLINGS):
            return BLOCKED
    return None


if __name__ == "__main__":
    sys.exit(guardlib.run(check))
