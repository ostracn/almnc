"""PreToolUse: run only the test modules that cover a change."""
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import guardlib

FULL_SUITE = "Run only the test modules that cover the change; CI runs the full suite."
BACKGROUND = "Run tests in the background (run_in_background: true); you are notified when they finish."
LEAD = "Dispatch the almnc:verifier agent for tests and red-check; the lead does not run them."


UNREVIEWED = "Run the almnc:verifier on this commit (`almnc red-check BASE`) before opening the pull request: no red record for HEAD."

OPERATORS = {"&&", "||", ";", "|", "&"}
PYTHON_NAMES = ("python", "python3", "py")


def _segments(command):
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.escape = ""
    try:
        tokens = list(lexer)
    except ValueError:
        tokens = command.split()
    segment = []
    for token in tokens:
        if token in OPERATORS:
            yield segment
            segment = []
        else:
            segment.append(token)
    yield segment


ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# Options that take a separate value argument (e.g. `env -u NAME`, `timeout -s KILL`).
ENV_VALUE_FLAGS = {"-u", "-c", "-s"}
TIMEOUT_VALUE_FLAGS = {"-s", "-k"}
PYTEST_VALUE_FLAGS = {"-n", "--maxfail", "-p", "-W", "-c", "--rootdir"}


def _strip_wrappers(words):
    """Drop leading NAME=value words and wrapper commands (env, timeout, rtk [bypass]), repeatedly."""
    while words:
        head = words[0]
        if ASSIGNMENT.match(head):
            words = words[1:]
        elif _name(head) == "rtk":
            words = words[1:]
            if words[:1] and words[0].lower() == "bypass":
                words = words[1:]
        elif _name(head) == "env":
            words = words[1:]
            while words and (ASSIGNMENT.match(words[0]) or words[0].startswith("-")):
                takes_value = words[0].lower() in ENV_VALUE_FLAGS
                words = words[2:] if takes_value else words[1:]
        elif _name(head) == "timeout":
            words = words[1:]
            while words and words[0].startswith("-"):
                takes_value = words[0].lower() in TIMEOUT_VALUE_FLAGS
                words = words[2:] if takes_value else words[1:]
            words = words[1:]  # the duration
        else:
            break
    return words


def _name(word):
    base = re.split(r"[\\/]", word)[-1].lower()
    return base[:-4] if base.endswith(".exe") else base


def _runner_args(words, module):
    if words and _name(words[0]) == module:
        return words[1:]
    if len(words) >= 3 and _name(words[0]) in PYTHON_NAMES and words[1].lower() == "-m" and words[2].lower() == module:
        return words[3:]
    return None


def _selects_pytest_tests(args):
    i = 0
    while i < len(args):
        word = args[i]
        if word.split("=")[0] in ("-k", "-m") or not word.startswith("-"):
            return True
        i += 2 if word in PYTEST_VALUE_FLAGS else 1
    return False


def _runs_whole_suite(words):
    unittest_args = _runner_args(words, "unittest")
    if unittest_args is not None:
        paths = [word for i, word in enumerate(unittest_args)
                 if not word.startswith("-") and (i == 0 or unittest_args[i - 1] != "-k")]
        return not paths or paths[0].lower() == "discover"
    pytest_args = _runner_args(words, "pytest")
    if pytest_args is not None:
        return not _selects_pytest_tests(pytest_args)
    return False


def _runs_tests(words):
    return _runner_args(words, "unittest") is not None or _runner_args(words, "pytest") is not None


def _unreviewed(cwd):
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=cwd or None, capture_output=True, text=True, timeout=5)
    if head.returncode:
        return False
    home = Path(os.environ.get("ALMNC_HOME") or Path.home() / ".almnc")
    return not (home / "reviews" / (head.stdout.strip() + ".red")).is_file()


def check(tool_name, tool_input, payload):
    if tool_name not in ("Bash", "PowerShell"):
        return None
    main_thread = not payload.get("agent_type")
    cwd = payload.get("cwd")
    for words in _segments(str(tool_input.get("command") or "")):
        words = _strip_wrappers(words)
        if words[:1] and words[0].lower() == "cd" and len(words) > 1:
            cwd = os.path.join(cwd or os.getcwd(), os.path.expanduser(words[1]))
            continue
        if _runs_whole_suite(words):
            return FULL_SUITE
        if main_thread and (_runs_tests(words) or words[:2] == ["almnc", "red-check"]):
            return LEAD
        if _runs_tests(words) and tool_input.get("run_in_background") is not True:
            return BACKGROUND
        if not main_thread:
            continue
        if words[:3] == ["gh", "pr", "create"] and _unreviewed(cwd):
            return UNREVIEWED
    return None


if __name__ == "__main__":
    sys.exit(guardlib.run(check, payload=True))
