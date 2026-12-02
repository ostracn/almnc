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


def _raw_arguments(command, pattern):
    return [match.strip("\"'") for match in re.findall(pattern, command)]


def _resolve(base, candidate):
    if not candidate:
        return None
    path = os.path.join(base or os.getcwd(), os.path.expanduser(candidate))
    return path if os.path.isdir(path) else None


def _candidate_directories(bases, token, raw):
    """Where the shell may really be: the token's directory, else unchanged (a failed cd), plus the raw-text directory."""
    found = []
    for base in bases:
        for path in (_resolve(base, token) or base, _resolve(base, raw)):
            if path not in found and (path or base is None):
                found.append(path)
    return found


GIT_TIMEOUT_SECONDS = 15
HEAD_REF = "ref: refs/heads/"


def _find_git_entry(directory):
    path = os.path.abspath(directory)
    while True:
        entry = os.path.join(path, ".git")
        if os.path.exists(entry):
            return entry
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent


def _read_head(entry):
    """Branch named by HEAD, "" when detached, None when it cannot be read."""
    try:
        if os.path.isfile(entry):
            with open(entry, encoding="utf-8") as pointer:
                line = pointer.read().strip()
            if not line.startswith("gitdir:"):
                return None
            entry = os.path.join(os.path.dirname(entry), line[len("gitdir:"):].strip())
        with open(os.path.join(entry, "HEAD"), encoding="utf-8") as head:
            content = head.read().strip()
    except OSError:
        return None
    return content[len(HEAD_REF):] if content.startswith(HEAD_REF) else ""


def _current_branch(directory):
    """None only when the directory is not in a git repository; a repo whose branch cannot be read counts as main."""
    entry = _find_git_entry(directory)
    if entry is None:
        return None
    branch = _read_head(entry)
    if branch is not None:
        return branch
    for _ in range(2):
        try:
            done = subprocess.run(["git", "-C", directory, "branch", "--show-current"], capture_output=True, text=True,
                                  timeout=GIT_TIMEOUT_SECONDS)
        except (OSError, subprocess.SubprocessError):
            continue
        if done.returncode == 0:
            return done.stdout.strip()
    return DEFAULT_BRANCHES[0]


def _pushes_to_default(args, directory):
    refspecs = _positionals(args)[1:]
    if any(_destination(spec) in DEFAULT_BRANCHES for spec in refspecs):
        return True
    if refspecs and refspecs != ["HEAD"]:
        return False
    return bool(directory) and _current_branch(directory) in DEFAULT_BRANCHES


RAW_CD = r"cd\s+(?:/d\s+)?(\"[^\"]*\"|'[^']*'|[^;&|\s]+)"
RAW_GIT_C = r"git\s+-C\s+(\"[^\"]*\"|'[^']*'|[^;&|\s]+)"


def check(tool_name, tool_input, payload):
    if tool_name not in ("Bash", "PowerShell"):
        return None
    directories = [payload.get("cwd")]
    command = str(tool_input.get("command") or "")
    raw_cds = iter(_raw_arguments(command, RAW_CD))
    raw_git_dirs = iter(_raw_arguments(command, RAW_GIT_C))
    for words in _segments(command):
        words = _strip_wrappers(words)
        if words[:1] == ["cd"] and len(words) > 1:
            directories = _candidate_directories(directories, words[1], next(raw_cds, None))
            continue
        if words[:3] == ["gh", "pr", "merge"]:
            return BLOCKED
        if words[:2] == ["gh", "api"] and any(MERGE_ENDPOINT.search(word) for word in words[2:]):
            return BLOCKED
        if words[:1] != ["git"]:
            continue
        given, rest = _split_git(words)
        targets = directories
        if given:
            targets = _candidate_directories(directories, given, next(raw_git_dirs, None))
        if rest[:1] == ["push"] and any(_pushes_to_default(rest[1:], target) for target in targets):
            return BLOCKED
    return None


if __name__ == "__main__":
    sys.exit(guardlib.run(check, payload=True))
