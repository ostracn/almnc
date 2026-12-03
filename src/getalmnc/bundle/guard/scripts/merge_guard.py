"""PreToolUse: block direct merges and pushes to the default branch; merging goes through almnc."""
import os
import re
import subprocess
import sys
import time

import guardlib
from suite_guard import _segments, _strip_wrappers

BLOCKED = "Merge only through `almnc ci-merge PR SHA`; direct merges and pushes to main/master are blocked."
DEFAULT_BRANCHES = ("main", "master")
PULLS_MERGE = re.compile(r"pulls/\d+/merge")
LINE_SEGMENT_BREAK = re.compile(r"[;&|()`\n]")
LINE_WORD_BREAK = re.compile(r"[\s'\"`;&|()<>:]+")
GIT_VALUE_FLAGS = {"-c", "--git-dir", "--work-tree", "--namespace"}
PUSH_VALUE_FLAGS = {"--repo", "-o", "--push-option", "--receive-pack", "--exec", "--signed"}


GH_VALUE_FLAGS = {"-R", "--repo", "--hostname"}
LOCATION_COMMANDS = {"cd", "sl", "set-location", "push-location", "pushd"}
LOCATION_FLAGS = {"/d", "-path", "-literalpath"}
RAW_LOCATION = re.compile(r"^\s*(?:\w+=\S*\s+)*(?:cd|sl|set-location|push-location|pushd)\s+(?:(?:/d|-path|-literalpath)\s+)?"
                          r"(\"[^\"]*\"|'[^']*'|[^\s;&|]+)", re.I)
RAW_GIT_DIRECTORY = re.compile(r"\bgit\b.*?\s-C\s+(\"[^\"]*\"|'[^']*'|[^\s;&|]+)", re.I)
SEPARATORS = ";&|\n"
QUOTES = re.compile(r"[\"']")


def _program(word):
    name = re.split(r"[\\/]", word)[-1].lower()
    return name[:-len(".exe")] if name.endswith(".exe") else name


def _line_words(segment):
    return [word for word in LINE_WORD_BREAK.split(segment) if word]


def _line_blocked(command):
    segments = [segment for segment in LINE_SEGMENT_BREAK.split(command.casefold())
                if _line_words(segment)[:2] != ["almnc", "ci-merge"]]
    words = [word for segment in segments for word in _line_words(segment)]
    names = {_program(word) for word in words}
    refs = {word.lstrip("+").removeprefix("refs/heads/") for word in words}
    if {"gh", "pr", "merge"} <= names:
        return True
    if {"git", "push"} <= names and refs & set(DEFAULT_BRANCHES):
        return True
    return PULLS_MERGE.search(" ".join(segments)) is not None


def _raw_segments(command):
    segment, quote = [], None
    for char in command:
        if quote:
            quote = None if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char in SEPARATORS:
            yield "".join(segment)
            segment = []
            continue
        segment.append(char)
    yield "".join(segment)


def _raw_argument(pattern, raw_segment):
    match = pattern.search(raw_segment)
    return match.group(1).strip("\"'") if match else None


def _location_target(words):
    if words[:1] and words[0].lower() in LOCATION_COMMANDS:
        for word in words[1:]:
            if word.lower() not in LOCATION_FLAGS:
                return word
    return None


def _gh_positionals(words):
    found, skip = [], False
    for word in words[1:]:
        if skip:
            skip = False
        elif word in GH_VALUE_FLAGS:
            skip = True
        elif not word.startswith("-"):
            found.append(word)
    return found


def _split_git(words):
    """Return (directory given by -C or None, the words after the git global options)."""
    directory = None
    rest = words[1:]
    while rest and rest[0].startswith("-"):
        if "=" in rest[0] and rest[0].partition("=")[0].lower() in GIT_VALUE_FLAGS:
            rest = rest[1:]
            continue
        if rest[0].lower() not in GIT_VALUE_FLAGS or len(rest) < 2:
            break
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
        elif word.lower() in PUSH_VALUE_FLAGS:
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


def _candidate_directories(bases, token, raw, bash_unquoted=False):
    """Where the shell may really be: the token's directory, else unchanged (a failed cd), plus the raw-text directory and, in Bash, the backslash-stripped one."""
    found = []
    unescaped = re.sub(r"\\(.)", r"\1", token) if bash_unquoted else None
    for base in bases:
        paths = (_resolve(base, token) or base, _resolve(base, raw))
        if unescaped is not None:
            paths += (_resolve(base, unescaped) or base,)
        for path in paths:
            if path not in found and (path or base is None):
                found.append(path)
    return found


GIT_TIMEOUT_SECONDS = 4
GIT_BUDGET_SECONDS = 6
_git_spent = [0.0]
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
    timeout = min(GIT_TIMEOUT_SECONDS, GIT_BUDGET_SECONDS - _git_spent[0])
    if timeout <= 0:
        return DEFAULT_BRANCHES[0]
    started = time.monotonic()
    try:
        done = subprocess.run(["git", "-C", directory, "branch", "--show-current"], capture_output=True, text=True,
                              timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        _git_spent[0] += timeout
        return DEFAULT_BRANCHES[0]
    _git_spent[0] += time.monotonic() - started
    return done.stdout.strip() if done.returncode == 0 else DEFAULT_BRANCHES[0]


def _pushes_to_default(args, directory):
    if {"--dry-run", "-n"} & set(args):
        return False
    if {"--all", "--mirror"} & set(args):
        return True
    refspecs = _positionals(args)[1:]
    if any(_destination(spec) in DEFAULT_BRANCHES for spec in refspecs):
        return True
    if not refspecs and "--tags" in args and "--follow-tags" not in args:
        return False
    if refspecs and refspecs != ["HEAD"]:
        return False
    return bool(directory) and _current_branch(directory) in DEFAULT_BRANCHES


def check(tool_name, tool_input, payload):
    if tool_name not in ("Bash", "PowerShell"):
        return None
    command = str(tool_input.get("command") or "")
    if _line_blocked(command):
        return BLOCKED
    _git_spent[0] = 0.0
    directories = [payload.get("cwd") or os.getcwd()]
    for raw_segment in _raw_segments(command):
        bash_unquoted = tool_name == "Bash" and not QUOTES.search(raw_segment)
        for words in _segments(raw_segment):
            words = _strip_wrappers(words)
            if words:
                words = [_program(words[0]), *words[1:]]
            target = _location_target(words)
            if target:
                raw = _raw_argument(RAW_LOCATION, raw_segment)
                directories = _candidate_directories(directories, target, raw, bash_unquoted)
                continue
            if words[:1] == ["gh"]:
                positionals = _gh_positionals(words)
                if positionals[:1] == ["api"] and any("mergePullRequest" in word for word in words[2:]):
                    return BLOCKED
            if words[:1] != ["git"]:
                continue
            given, rest = _split_git(words)
            targets = directories
            if given:
                targets = _candidate_directories(directories, given, _raw_argument(RAW_GIT_DIRECTORY, raw_segment), bash_unquoted)
            if [word.lower() for word in rest[:1]] == ["push"] and any(_pushes_to_default(rest[1:], target) for target in targets):
                return BLOCKED
    return None


if __name__ == "__main__":
    sys.exit(guardlib.run(check, payload=True))
