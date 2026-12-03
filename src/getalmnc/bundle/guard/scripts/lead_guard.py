"""PreToolUse: the lead (main thread) does not edit code or tests."""
import os
import re
import sys

import guardlib
import suite_guard

REASON = ("The lead does not edit code or tests. Dispatch almnc:architect (plan/tests/debug), "
          "almnc:builder (one file, from a brief), or almnc:handyman (mechanical edits).")

_heredoc = re.compile(r"(?<!<)<<(?!<)-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?\n[ \t]*\2\b", re.S)
_redirect = re.compile(r"^\d*>>?(.*)$", re.S)
_git_bash_drive = re.compile(r"^/([A-Za-z])(?=/|$)")
_in_place = re.compile(r"-\w*i", re.I)
_short_target = re.compile(r"^-[A-Za-z]*t(.*)$", re.I)
_interpreter = re.compile(r"^(python[\d.]*|py|node|nodejs|deno|bun|ruby|perl|php)(\.exe)?$", re.I)
_inline_code = re.compile(r"^(-[a-z]*[ce]|--eval|--print|-p$)", re.I)
_code_names = re.compile(r"(?<![a-z0-9_])(src|tests)(?![a-z0-9_])", re.I)
_word_breaks = re.compile(r"[\s;|&()<>\"'`]+")
_cmdlet_writers = ("set-content", "add-content", "out-file")
_cmdlet_copiers = ("copy-item", "move-item")
_directory_changers = ("cd", "chdir", "pushd", "set-location", "sl", "push-location")
_path_flags = ("-path", "-filepath", "-literalpath")
_switches = ("-force", "-append", "-nonewline", "-noclobber", "-passthru", "-whatif", "-confirm", "-recurse")


def _drive_path(path):
    if os.name == "nt":
        return _git_bash_drive.sub(lambda m: m.group(1).upper() + ":", path)
    return path


def _protected(path, cwd):
    path = _drive_path(path.strip("\"'"))
    if not path:
        return False
    full = os.path.normpath(os.path.join(cwd or os.getcwd(), os.path.expanduser(path)))
    here = full
    while True:
        if os.path.exists(os.path.join(here, ".git")):
            try:
                rel = os.path.relpath(full, here).replace("\\", "/")
            except ValueError:
                return True
            return rel.split("/")[0].casefold() in ("src", "tests")
        parent = os.path.dirname(here)
        if parent == here:
            return False
        here = parent


def _segments(command):
    """Split on unquoted operators and newlines; each word is (text, starts_quoted). Heredoc bodies are dropped."""
    command = _heredoc.sub(r"\3", command)
    segment, word, quote, started_quoted, quoted = [], "", None, False, False

    def flush():
        nonlocal word, started_quoted, quoted
        if word or quoted:
            segment.append((word, started_quoted))
        word, started_quoted, quoted = "", False, False

    position = 0
    while position < len(command):
        char = command[position]
        position += 1
        if quote:
            if char == quote:
                quote = None
            elif char == "\\" and quote == '"' and command[position:position + 1] == '"':
                word += '"'
                position += 1
            else:
                word += char
        elif char in "\"'":
            quote, quoted = char, True
            started_quoted = started_quoted or not word
        elif char in " \t\r":
            flush()
        elif char in "\n;|&" and not (char == "&" and word.endswith(">")):
            flush()
            yield segment
            segment = []
        elif char == ">" and not (word.isdigit() or word.endswith(">")):
            flush()
            word = char
        else:
            word += char
    flush()
    yield segment


def _cmdlet_targets(name, args):
    positional, flags, index = [], {}, 0
    while index < len(args):
        arg = args[index]
        if not arg.startswith("-"):
            positional.append(arg)
            index += 1
        elif arg.lower() in _switches:
            index += 1
        elif ":" in arg:
            flag, _, value = arg.partition(":")
            flags[flag.lower()] = value
            index += 1
        else:
            flags[arg.lower()] = args[index + 1] if index + 1 < len(args) else ""
            index += 2
    if name in _cmdlet_copiers:
        return [flags["-destination"]] if "-destination" in flags else positional[-1:]
    named = [flags[flag] for flag in _path_flags if flag in flags]
    return named or positional[:1]


def _target_directory(args):
    for index, word in enumerate(args):
        if word.startswith("--"):
            name, eq, value = word.partition("=")
            if len(name) > 2 and "--target-directory".startswith(name):
                return [value] if eq else args[index + 1:index + 2]
        else:
            match = _short_target.match(word)
            if match:
                return [match.group(1)] if match.group(1) else args[index + 1:index + 2]
    return []


def _command_targets(words):
    if words[:2] == ["git", "mv"]:
        words = words[1:]
    name = words[0].lower() if words else ""
    args = [word for word in words[1:] if not word.startswith("-")]
    if name == "tee" or (name in ("sed", "perl") and any(_in_place.match(word) for word in words[1:])):
        return args
    if name in ("cp", "mv"):
        return _target_directory(words[1:]) or args[-1:]
    if name in _cmdlet_writers + _cmdlet_copiers:
        return _cmdlet_targets(name, words[1:])
    return []


def _split_redirects(segment):
    words, targets, remaining = [], [], iter(segment)
    for word, started_quoted in remaining:
        match = None if started_quoted else _redirect.match(word)
        if not match:
            words.append(word)
        elif match.group(1).startswith("&"):
            continue
        elif match.group(1):
            targets.append(match.group(1))
        else:
            targets.append(next(remaining, ("", False))[0])
    return words, targets


def _is_interpreter(word):
    return bool(_interpreter.match(re.split(r"[\\/]", word)[-1]))


def _interpreter_code_names_protected(words):
    if not words or not _is_interpreter(words[0]):
        return False
    if not any(_inline_code.match(word) for word in words[1:]):
        return False
    return bool(_code_names.search(" ".join(words[1:])))


def _heredoc_code_names_protected(command):
    for match in _heredoc.finditer(command):
        start = command.rfind("\n", 0, match.start()) + 1
        header = command[start:command.find("\n", match.start())]
        if any(_is_interpreter(token) for token in _word_breaks.split(header) if token) \
                and _code_names.search(match.group(0)):
            return True
    return False


def _moved_directory(name, args, cwd):
    if name in ("set-location", "sl", "push-location"):
        targets = _cmdlet_targets(name, args)
    else:
        targets = [arg for arg in args if arg == "-" or not arg.startswith("-")]
    target = _drive_path(targets[0]) if targets else "~"
    return os.path.join(cwd or os.getcwd(), os.path.expanduser(target))


def _command_writes_protected(command, cwd):
    if _heredoc_code_names_protected(command):
        return True
    for segment in _segments(command):
        words, targets = _split_redirects(segment)
        words = suite_guard._strip_wrappers(words)
        name = words[0].lower() if words else ""
        if name in _directory_changers:
            cwd = _moved_directory(name, words[1:], cwd)
            continue
        if _interpreter_code_names_protected(words):
            return True
        if any(_protected(target, cwd) for target in targets + _command_targets(words)):
            return True
    return False


def check(tool, args, event):
    if event.get("agent_type"):
        return None
    cwd = event.get("cwd")
    if tool in ("Bash", "PowerShell"):
        return REASON if _command_writes_protected(args.get("command", ""), cwd) else None
    path = args.get("file_path") or args.get("notebook_path")
    if path and _protected(path, cwd):
        return REASON
    return None


if __name__ == "__main__":
    sys.exit(guardlib.run(check, payload=True))
