"""PreToolUse: block direct merges and pushes to the default branch; merging goes through almnc."""
import os
import re
import subprocess
import sys

import guardlib
from suite_guard import _segments, _strip_wrappers

BLOCKED = "Merge only through `almnc ci-merge PR SHA` or `almnc inspect-merge OWNER/REPO#N`; direct merges and pushes to main/master are blocked."
DEFAULT_BRANCHES = ("main", "master")
MERGE_ENDPOINT = re.compile(r"/pulls/\d+/merge/?(\?.*)?$")
GIT_VALUE_FLAGS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
PUSH_VALUE_FLAGS = {"--repo", "-o", "--push-option", "--receive-pack", "--exec", "--signed"}


def _split_git(words):
    """Return (directory given by -C or None, the words after the git global options)."""
    directory = None
    rest = words[1:]
    while rest and rest[0].startswith("-") and rest[0] in GIT_VALUE_FLAGS and len(rest) > 1:
        if rest[0] == "-C":
            directory = rest[1] if directory is None else os.path.join(directory, rest[1])
        rest = rest[2:]
    return directory, rest


def _positionals(args):
    found = []
    skip = False
    for word in args:
        if skip:
            skip = False
        elif word in PUSH_VALUE_FLAGS:
            skip = True
        elif not word.startswith("-"):
            found.append(word)
    return found


def _destination(refspec):
    return refspec.lstrip("+").rsplit(":", 1)[-1].removeprefix("refs/heads/")


def _current_branch(directory):
    try:
        done = subprocess.run(["git", "-C", directory, "branch", "--show-current"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _pushes_to_default(args, directory):
    refspecs = _positionals(args)[1:]
    if any(_destination(spec) in DEFAULT_BRANCHES for spec in refspecs):
        return True
    if refspecs and refspecs != ["HEAD"]:
        return False
    return bool(directory) and _current_branch(directory) in DEFAULT_BRANCHES


def check(tool_name, tool_input, payload):
    if tool_name not in ("Bash", "PowerShell"):
        return None
    cwd = payload.get("cwd")
    for words in _segments(str(tool_input.get("command") or "")):
        words = _strip_wrappers(words)
        if words[:1] == ["cd"] and len(words) > 1:
            cwd = os.path.join(cwd or os.getcwd(), os.path.expanduser(words[1]))
            continue
        if words[:3] == ["gh", "pr", "merge"]:
            return BLOCKED
        if words[:2] == ["gh", "api"] and any(MERGE_ENDPOINT.search(word) for word in words[2:]):
            return BLOCKED
        if words[:1] != ["git"]:
            continue
        directory, rest = _split_git(words)
        if rest[:1] != ["push"]:
            continue
        if directory and cwd:
            directory = os.path.join(cwd, directory)
        if _pushes_to_default(rest[1:], directory or cwd):
            return BLOCKED
    return None


if __name__ == "__main__":
    sys.exit(guardlib.run(check, payload=True))
