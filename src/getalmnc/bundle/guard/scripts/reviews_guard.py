"""PreToolUse: block writes into the almnc reviews folder; review records are written only by almnc red-check."""
import os
import re
import sys

import guardlib

BLOCKED = "The almnc reviews folder is written only by `almnc red-check SHA`; do not write, edit or redirect output into it."
SHELL_TOOLS = ("Bash", "PowerShell")
FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
SHELL_SPELLINGS = ("$almnc_home/reviews", "${almnc_home}/reviews", "$env:almnc_home/reviews")
HOME_SPELLINGS = ("~/.almnc", "$home/.almnc", "${home}/.almnc", "%userprofile%/.almnc", "$env:userprofile/.almnc")
CD_PATTERN = re.compile(r"(?:cd|chdir|pushd|set-location|sl)(?:\s+-path)?\s+(.*)$", re.I)


def _normal(text):
    return str(text).replace("\\", "/").casefold().rstrip("/")


def _collapse_dots(text):
    while True:
        collapsed = re.sub(r"/(?!\.\.)[^/\s]+/\.\./", "/", text)
        if collapsed == text:
            return text
        text = collapsed


def _almnc_home():
    return os.environ.get("ALMNC_HOME") or os.path.join(os.path.expanduser("~"), ".almnc")


def _reviews_path():
    return os.path.normcase(os.path.abspath(os.path.join(os.path.expanduser(_almnc_home()), "reviews")))


def _reviews_root():
    return _normal(os.path.abspath(os.path.join(os.path.expanduser(_almnc_home()), "reviews")))


def _target(args, cwd):
    path = str(args.get("file_path") or args.get("notebook_path") or "")
    if not path:
        return ""
    path = os.path.expanduser(path)
    if cwd and not os.path.isabs(path):
        path = os.path.join(cwd, path)
    return os.path.normcase(os.path.abspath(path))


def _enters_almnc_home_then_reviews(command):
    spellings = set(HOME_SPELLINGS) | {_normal(os.path.abspath(os.path.expanduser(_almnc_home())))}
    inside = False
    for segment in re.split(r"&&|\|\||[;|&()`\n]", command):
        text = segment.strip()
        match = CD_PATTERN.match(text)
        if match:
            inside = match.group(1).strip().strip("\"'").rstrip("/") in spellings
            continue
        if inside and "reviews" in text.casefold():
            return True
    return False


def check(tool, args, cwd=None):
    if tool in FILE_TOOLS:
        target = _target(args, cwd)
        root = _reviews_path()
        if target == root or target.startswith(root + os.sep):
            return BLOCKED
        return None
    if tool in SHELL_TOOLS:
        command = _collapse_dots(_normal(args.get("command") or ""))
        if _reviews_root() in command or ".almnc/reviews" in command or any(s in command for s in SHELL_SPELLINGS):
            return BLOCKED
        if _enters_almnc_home_then_reviews(command):
            return BLOCKED
    return None


if __name__ == "__main__":
    sys.exit(guardlib.run(check))
