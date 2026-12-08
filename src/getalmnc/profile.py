"""The clean `almnc` profile: Claude Code is started with the user's own setup minus what `profile` switches off.

Hooks cannot be removed by a settings layer on top (hook lists from every source are added together), and
`--setting-sources` drops a whole source. So the launcher drops the user source and rebuilds it:

- `--setting-sources project,local --settings <ALMNC_HOME>/profile/<account>/settings.json`: the user's settings.json
  with the off plugins set to false and the hooks that match `off_hooks` left out;
- the user's skills (minus `off_skills`), agents and commands come back through `--add-dir <ALMNC_HOME>/profile/<account>`,
  which holds links to them (a copy where no link can be made);
- the user's CLAUDE.md (with its @imports, minus any section about an off plugin) is written as `<ALMNC_HOME>/profile/<account>/CLAUDE.md`,
  which Claude Code reads from the added folder (`CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD`, set in the settings below),
  and `claudeMdExcludes` stops it reading the unfiltered original. A CLAUDE.md reaches sub-agents too; a system prompt
  addition (`--append-system-prompt-file`) reaches the main thread only. The same setting also loads a CLAUDE.md from any
  folder the user adds with `--add-dir` themselves.

Login, plugins that stay on, MCP servers and history are not settings sources and are untouched.
Hooks written into a repository's own `.claude/settings*.json` stay (see `leaks`).
"""
import copy
import filecmp
import hashlib
import tempfile
import json
import os
import re
import shutil
import sys
from pathlib import Path

from importlib import resources

from . import config

MD_FROM_ADDED_DIR = "CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD"  # makes Claude Code read CLAUDE.md of an --add-dir folder
UNSAFE_FLAGS = ("--setting-sources", "--settings", "--bare", "--restricted")  # the user chose their own setup


def user_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def trust(path: Path):
    """Mark the profile folder trusted in this account's Claude Code state, once. Claude Code keeps trust for a folder
    given with --add-dir for one session only, so without this it asks at the start of every session. Only this one
    entry is added; nothing else in the file changes, and a file Claude Code has not made yet is left alone."""
    state = Path(os.environ["CLAUDE_CONFIG_DIR"]) / ".claude.json" if os.environ.get("CLAUDE_CONFIG_DIR") else Path.home() / ".claude.json"
    try:
        data = json.loads(state.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    key = path.resolve().as_posix()
    entry = (data.get("projects") or {}).get(key) or {}
    if entry.get("hasTrustDialogAccepted") is True:
        return
    data.setdefault("projects", {})[key] = {**entry, "hasTrustDialogAccepted": True}
    spare = state.with_name(state.name + ".almnc-tmp")
    spare.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(spare, state)  # whole file at once: Claude Code never reads half of it


def folder() -> Path:
    """This config folder's profile folder. Config folders run at the same time, so each one has its own."""
    key = os.path.normcase(str(user_dir().resolve()))
    return config.home() / "profile" / hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]


def off_names(cfg) -> list:
    """Short names of everything switched off: plugin names (`example-plugin`) and skill names."""
    p = cfg["profile"]
    return sorted({x.split("@")[0] for x in p["off_plugins"]} | set(p["off_skills"]))  # the one list: adding a plugin there covers all of the profile


def is_off_hook(hook, cfg) -> bool:
    target = "\n".join(str(hook.get(k) or "") for k in ("command", "url") if isinstance(hook, dict)).lower()
    return any(pattern.lower() in target for pattern in [*cfg["profile"]["off_hooks"], *off_names(cfg)] if pattern)


def strip_hooks(hooks, cfg):
    """`hooks` of a settings file without the commands that match `off_hooks`; groups and events left empty go too."""
    out = {}
    for event, groups in (hooks or {}).items():
        kept = []
        for group in groups if isinstance(groups, list) else []:
            inner = [h for h in group.get("hooks", []) if not is_off_hook(h, cfg)] if isinstance(group, dict) else []
            if inner:
                kept.append({**group, "hooks": inner})
        if kept:
            out[event] = kept
    return out


def banner_on(cfg) -> bool:
    """The SessionStart hook that shows the person a memory summary: it needs the memory."""
    mem = cfg.get("memory") or {}
    return bool(mem.get("enabled") and mem.get("banner", True))


def agent_rules_text(cfg) -> str:
    """What a sub-agent is given at start, or "" when switched off."""
    p = cfg["profile"]
    if not (p["enabled"] and p["agent_rules"]):
        return ""
    return p["agent_rules_text"].strip() or resources.files("getalmnc").joinpath("agent_rules.md").read_text(encoding="utf-8").strip()


def curated_settings(user: dict, cfg, md_path: str = "") -> dict:
    """The user's settings with the off plugins, hooks and skills removed. Pure."""
    out = json.loads(json.dumps(user))
    if cfg["memory"]["enabled"] and cfg["memory"]["tools"]:
        from .mcp import listed
        permissions = out.setdefault("permissions", {})
        grants = [f"mcp__almnc__{tool['name']}" for tool in listed(cfg)]
        permissions["allow"] = list(dict.fromkeys([*permissions.get("allow", []), *grants]))
    p = cfg["profile"]
    out["enabledPlugins"] = {**out.get("enabledPlugins", {}), **{name: False for name in p["off_plugins"]}}  # false beats a project's true
    out["skillOverrides"] = {**out.get("skillOverrides", {}), **{name: "off" for name in p["off_skills"]}}
    if p["disable_claudeai_connectors"]:
        out["disableClaudeAiConnectors"] = True
    if "hooks" in out:
        out["hooks"] = strip_hooks(out["hooks"], cfg)
    if cfg["memory"]["enabled"]:  # a systemMessage is shown to the person only, so the prompt bytes are untouched
        show = {"type": "command", "command": f'"{Path(sys.executable).as_posix()}" -m getalmnc memory banner', "timeout": 10}
        out["hooks"] = {**out.get("hooks", {}), "SessionStart": [*out.get("hooks", {}).get("SessionStart", []), {"matcher": "startup|resume|clear|compact", "hooks": [show]}]}
    if cfg["profile"]["agent_rules"]:
        rules = {"type": "command", "command": f'"{Path(sys.executable).as_posix()}" -m getalmnc memory agent-rules', "timeout": 10}
        out["hooks"] = {**out.get("hooks", {}), "SubagentStart": [*out.get("hooks", {}).get("SubagentStart", []), {"hooks": [rules]}]}
    for event, groups in p["hooks"].items():
        out["hooks"] = {**out.get("hooks", {}), event: [*out.get("hooks", {}).get(event, []), *copy.deepcopy(groups)]}
    if md_path:  # the filtered CLAUDE.md is read from the profile folder instead: do not read the original too
        home_md = Path.home() / ".claude" / "CLAUDE.md"
        extra = [] if home_md == user_dir() / "CLAUDE.md" else [home_md.as_posix()]
        out["claudeMdExcludes"] = [*out.get("claudeMdExcludes", []), md_path, *extra]
        out["env"] = {**out.get("env", {}), MD_FROM_ADDED_DIR: "1"}
    return out


def _names_word(names, text): return any(re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", text, re.I) for n in names)


def drop_sections(text: str, names) -> str:
    """Markdown without the sections whose heading names one of `names` (up to the next heading of the same or a higher level)."""
    out, skip = [], 0
    for line in text.splitlines():
        if re.match(r"\s*<!--.*-->\s*$", line) and _names_word(names, line):
            continue  # a marker such as <!-- example:start -->
        head = re.match(r"(#+)\s+(.*)", line)
        if head:
            level = len(head.group(1))
            if skip and level <= skip:
                skip = 0
            if not skip and _names_word(names, head.group(2)):
                skip = level
        if not skip:
            out.append(line)
    return "\n".join(out).rstrip() + "\n"


WORKING_RULES = ("# Working in this repository\n\nUse the project instructions and the owner's acceptance criteria. For a design change, gather the relevant code and memory, resolve open decisions, and record the agreed plan. Implement the change in a dedicated worktree. Trace the affected callers and exercise the normal entry point before reporting the outcome.\n\nRecover a removed tool result with memory_read. Sub-agent work stays out of memory, as unproven, until the inspector runs it and passes its commit: commit builder work on a branch and send it to the inspector before you call it done.", "## Skills and agents\n\nThe skills and agents in your list are part of how you work here, not extras. Use\nthem on your own judgment, the moment the work calls for one. The owner never\nhas to type a slash command or name a skill: read the request, decide which\napply, and load them before you start. Say in one line which you used.\n\n- Your own adopted skills and agents are listed with the others: use one when\n  its description fits the request.\n- Hand a self-contained piece of work to an agent when one fits it; the\n  agent's file sets its model. At once: any number of Haiku agents, at most\n  two Sonnet and one Opus.\n- A skill that changes a lot without supervision (a clean-up of a whole\n  codebase, unattended improvements on a branch): start it only when the owner\n  has asked for that outcome in words, and on a clean branch.")


def claude_md(folder: Path, cfg) -> str:
    """The user's CLAUDE.md with each `@file` line replaced by that file's text, minus the off plugins' sections."""
    try:
        text = (folder / "CLAUDE.md").read_text(encoding="utf-8")
    except OSError:
        text = ""

    def include(match):
        try:
            return (folder / match.group(1)).read_text(encoding="utf-8")
        except OSError:
            return match.group(0)

    text = re.sub(r"(?m)^@(\S+)\s*$", include, text)
    return "\n\n".join(p for p in (drop_sections(text, off_names(cfg)).strip(), *WORKING_RULES) if p) + "\n"


def _remove(path: Path):
    if path.is_symlink():
        path.unlink()
        return
    try:
        os.rmdir(path)  # a junction is removed, never its target; a real folder with files fails
    except OSError:
        shutil.rmtree(path) if path.is_dir() else path.unlink()


def _link(src: Path, dst: Path):
    """A link to a folder where one can be made (a junction on Windows needs no rights), else a copy."""
    if src.is_dir():
        try:
            os.symlink(src, dst, target_is_directory=True)
            return
        except OSError:
            pass
        if os.name == "nt":
            import _winapi

            # CreateJunction can leave an empty directory on access denied.
            # Keep that partial result private so the copy fallback can run.
            with tempfile.TemporaryDirectory(dir=dst.parent, suffix=".tmp") as folder:
                junction = Path(folder) / "link"
                try:
                    _winapi.CreateJunction(str(src.resolve()), str(junction))
                except OSError:
                    pass
                else:
                    junction.rename(dst)
                    return
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)


def _tmp(path: Path) -> Path:
    """A temp name of this process: two launches at once never write the same one."""
    return path.with_name(f"{path.name}.{os.getpid()}.tmp")


def _put(path: Path, text: str):
    """Write `text` to `path` only when it differs, and by replacing the file whole: a running session never reads half of it."""
    try:
        if path.read_text(encoding="utf-8") == text:
            return
    except OSError:
        pass
    tmp = _tmp(path)
    tmp.write_text(text, encoding="utf-8")
    try:
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        try:
            if path.read_text(encoding="utf-8") == text:  # another launch won the race with the same text
                return
        except OSError:
            pass
        raise


def _same_tree(a: Path, b: Path) -> bool:
    d = filecmp.dircmp(a, b)
    return not (d.left_only or d.right_only or d.diff_files or d.funny_files) and all(_same_tree(a / n, b / n) for n in d.common_dirs)


def _current(src: Path, dst: Path) -> bool:
    """True when `dst` already is what `_link(src, dst)` makes: a link to the folder, a copy of it, or a file with the same bytes."""
    try:
        if src.is_dir():
            if dst.is_symlink() or getattr(os.path, "isjunction", lambda _: False)(dst):
                return os.path.samefile(src, dst)
            return dst.is_dir() and _same_tree(src, dst)  # the copy made where no link can be made
        return dst.is_file() and not dst.is_symlink() and filecmp.cmp(src, dst, shallow=False)
    except OSError:  # a link whose target is gone
        return False


def _swap(src: Path, dst: Path):
    """Put a fresh link or copy of `src` where `dst` is, under a temp name first, so `dst` is missing only for one rename.

    shortcut: the rename is not atomic with the removal of the old `dst`; a reader can miss it for that instant."""
    tmp = _tmp(dst)
    if os.path.lexists(tmp):
        _remove(tmp)
    if src.is_dir():
        _link(src, tmp)
        _remove(dst)
        os.replace(tmp, dst)
    else:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)


def mirror(source: Path, dest: Path, cfg):
    """Make `dest/.claude/{skills,agents,commands}` hold links to the user's, without the off skills.

    Only what differs is touched, so a session that is running from this folder never finds it emptied."""
    skip = set(cfg["profile"]["off_skills"])
    for kind in ("skills", "agents", "commands"):
        folder = dest / ".claude" / kind
        folder.mkdir(parents=True, exist_ok=True)
        want = {}
        if (source / kind).is_dir():
            for item in sorted((source / kind).iterdir()):
                stem = item.name[:-3] if item.name.endswith(".md") else item.name
                if not (item.name.startswith(".") or (kind == "skills" and stem in skip)):
                    want[item.name] = item
        for old in folder.iterdir():
            if old.name not in want and not old.name.endswith(".tmp"):  # a .tmp is another launch at work
                _remove(old)
        for name, item in want.items():
            target = folder / name
            if os.path.lexists(target):
                if not _current(item, target):
                    _swap(item, target)
                continue
            try:
                _link(item, target)
            except FileExistsError:  # another launch linked it between our check and our link
                if not _current(item, target):
                    raise


def leaks(cwd, cfg) -> list:
    """Repository settings files that would still run an off hook or turn an off plugin on."""
    found = []
    for name in ("settings.json", "settings.local.json"):
        path = Path(cwd) / ".claude" / name
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        hooks = [h for groups in (data.get("hooks") or {}).values() if isinstance(groups, list)
                 for g in groups if isinstance(g, dict) for h in g.get("hooks", []) if is_off_hook(h, cfg)]
        if hooks:
            found.append(str(path))
    return found


def prepare(cfg, args, cwd=None):
    """(Claude Code arguments to put first, notes to print). Writes the files under ALMNC_HOME/profile/<account>."""
    if not cfg["profile"]["enabled"]:
        return [], []
    if any(a == f or a.startswith(f + "=") for a in args for f in UNSAFE_FLAGS):
        return [], ["the clean profile is off for this run: the command line sets its own settings"]
    source = user_dir()
    try:
        user = json.loads((source / "settings.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        user = {}
    except (OSError, ValueError) as exc:
        return [], [f"the clean profile is off for this run: {source / 'settings.json'} was not read ({exc})"]
    mine = folder()
    mine.mkdir(parents=True, exist_ok=True)
    md = source / "CLAUDE.md"
    _put(mine / "CLAUDE.md", claude_md(source, cfg))
    _put(mine / "settings.json", json.dumps(curated_settings(user, cfg, md.as_posix()), indent=2))
    mirror(source, mine, cfg)
    notes = []
    try:
        trust(mine)
    except (OSError, ValueError) as exc:  # unreadable or odd state: Claude Code just asks, as before
        notes.append(f"could not mark {mine} trusted ({exc}); Claude Code will ask about it")
    # --add-dir and --mcp-config take every value up to the next flag, so they are given as --flag=value and cannot swallow the user's own words
    flags = [f"--add-dir={mine}", "--setting-sources", "project,local", "--settings", str(mine / "settings.json")]
    notes += [f"{path} runs a hook this profile leaves out; it will still run here" for path in leaks(cwd or os.getcwd(), cfg)]
    return flags, notes
