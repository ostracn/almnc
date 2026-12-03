"""PreToolUse: block commands that skip git hooks or signing, or ask first for commands that destroy work or data."""
import re
import sys

import guardlib

REASON = ("Blocked: this command skips git hooks or commit signing ({what}). Fix what the hook or signing "
          "reports instead of bypassing it. If it really must be skipped, ask the user first.")

DESTRUCTIVE_REASON = ("This command destroys work or data ({what}). Claude Code will ask the user to approve it "
                      "before it runs.")

SEGMENT_BREAK = re.compile(r"[;&|()`\n]")
WORD_BREAK = re.compile(r"[\s'\"`;&|()<>]+")
SHORT_FLAGS = re.compile(r"-[a-z]+")
LINE_DENY_WORDS = ("--no-verify", "--no-gpg-sign", "commit.gpgsign=false")
COMMIT_VALUE_LETTERS = "mcfus"
SQL_CLIENTS = {"sqlite3", "psql", "mysql", "sqlcmd", "duckdb"}
REMOVERS = {"rm", "remove-item", "ri", "rd", "rmdir", "del", "erase"}


def _program(word):
    name = re.split(r"[\\/]", word)[-1]
    return name[:-len(".exe")] if name.endswith(".exe") else name


def _words(segment):
    return [word for word in WORD_BREAK.split(segment) if word]


def _segments(command):
    return [_words(segment) for segment in SEGMENT_BREAK.split(command)]


def _recursive(word):
    return word == "--recursive" or (SHORT_FLAGS.fullmatch(word) is not None and "r" in word
                                     and not word.startswith("-fo"))


def _force(word):
    return word == "--force" or (SHORT_FLAGS.fullmatch(word) is not None and "f" in word)


def _override(words):
    for i, word in enumerate(words[:-1]):
        if word == "-c" and words[i + 1].split("=")[0] == "core.hookspath":
            return "-c " + words[i + 1]
    return ""


def _config(words):
    if "config" not in words or any(word.startswith(("--get", "--unset")) for word in words):
        return ""
    for i, word in enumerate(words[:-1]):
        if word == "core.hookspath":
            return "git config core.hookspath " + words[i + 1]
    return ""


def _short_n(words):
    if "commit" not in words:
        return ""
    for word in words:
        if SHORT_FLAGS.fullmatch(word):
            for letter in word[1:]:
                if letter == "n":
                    return word
                if letter in COMMIT_VALUE_LETTERS:
                    break
    return ""


def _deny(command):
    line = [word.casefold() for word in _words(command)]
    if any(_program(word) == "git" for word in line):
        for word in line:
            if word in LINE_DENY_WORDS:
                return word
    for segment in _segments(command):
        words = [word.casefold() for word in segment]
        if any(_program(word) == "git" for word in words):
            found = _override(words) or _config(words) or _short_n(words)
            if found:
                return found
    return ""


def _sql(words):
    if "drop" in words:
        for noun in ("table", "database", "schema"):
            if noun in words:
                return "drop " + noun
    if {"alter", "table", "drop", "column"} <= set(words):
        return "alter table drop column"
    return ""


def _branch_deletes(words, raw):
    if any(re.fullmatch(r"-[a-zA-Z]+", word) and "D" in word for word in raw):
        return True
    deletes = any(word == "--delete" or (SHORT_FLAGS.fullmatch(word) is not None and "d" in word) for word in words)
    return deletes and any(_force(word) for word in words)


def _git_destroys(words, raw):
    if "reset" in words and "--hard" in words:
        return "git reset --hard"
    if "clean" in words and any(_force(word) for word in words):
        return "git clean -f"
    if "checkout" in words and "." in words:
        return "git checkout ."
    if "restore" in words and {".", ":/"} & set(words):
        staged = "--staged" in words or "-S" in raw
        worktree = "--worktree" in words or "-w" in words
        if not staged or worktree:
            return "git restore"
    if "stash" in words and {"drop", "clear"} & set(words):
        return "git stash drop or clear"
    if "branch" in words and _branch_deletes(words, raw):
        return "git branch -D"
    if "push" in words and any(word in ("--force", "-f") or word.startswith("+") for word in words):
        return "git push --force"
    return ""


def _destroys(segment):
    words = [word.casefold() for word in segment]
    names = {_program(word) for word in words}
    if "git" in names:
        found = _git_destroys(words, segment)
        if found:
            return found
    if names & REMOVERS and any(_recursive(word) for word in words) and any(_force(word) for word in words):
        return "recursive force delete"
    if names & {"rd", "rmdir"} and "/s" in words:
        return "rd /s"
    if "find" in names and "-delete" in words:
        return "find -delete"
    return ""


def _ask(command):
    line = [word.casefold() for word in _words(command)]
    if {_program(word) for word in line} & SQL_CLIENTS:
        found = _sql(line)
        if found:
            return found
    for segment in _segments(command):
        found = _destroys(segment)
        if found:
            return found
    return ""


def check(tool, args):
    if tool not in ("Bash", "PowerShell"):
        return ""
    command = args.get("command", "")
    found = _deny(command)
    if found:
        return REASON.format(what=found)
    found = _ask(command)
    if found:
        return {"ask": DESTRUCTIVE_REASON.format(what=found)}
    return ""


if __name__ == "__main__":
    sys.exit(guardlib.run(check))
