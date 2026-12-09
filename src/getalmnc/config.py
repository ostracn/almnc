"""Where Almnc keeps its files, and its settings."""
import copy
import json
import os
import sys
from pathlib import Path

from . import migrate

DEFAULTS = {
    "upstream": "https://api.anthropic.com",
    "port": 8787,  # where `almnc serve` listens, and where `almnc` looks for one to share
    # true runs sessions in HTTPS-proxy mode, which keeps Remote Control available (see tls.py)
    "remote_control": False,
    "code_mode": False,
    # a corporate proxy to reach the upstream through: http://host:port, or http://user:pass@host:port.
    # "" uses HTTPS_PROXY / ALL_PROXY from the environment (NO_PROXY is honoured either way)
    "upstream_proxy": "",
    "upstream_ca": "",  # a CA file to trust for the upstream, for a proxy that re-signs TLS
    "offline": {"hold_minutes": 480},  # how long a model request waits for the network to return; 0 fails at once
    "skills": {
        "enabled": True,
        "stub_chars": 60,  # characters of description kept for a collapsed skill, cut at a word; 0 lists names only (the full text shows when a message matches)
        "max_full": 6,  # most skills shown in full per message on a match
        "always_full": [],  # skill names or plugin prefixes ("almnc:") never collapsed or dropped; on_demand wins
        "skill_window": 3,  # a skill stays listed only if one of the last this-many conversations of the same kind used it; 0 keeps every skill listed
        "on_demand": [],  # skill names or plugin prefixes ("interfaces:") never listed and never counted as used; they load when a message matches
    },
    # What `almnc` loads Claude Code with: the user's own settings minus what is off here (see profile.py)
    "profile": {
        "enabled": True,
        "off_plugins": [],  # plugin ids switched off, such as "example-plugin@market"
        "off_skills": [],  # user skills switched off
        # A user-settings hook is left out when its command contains one of these, or the name of anything in the two
        # lists above (the part of a plugin id before the @), so a new plugin under development is one line in off_plugins.
        "off_hooks": [],
        # Hook text of a plugin that is not off but whose job Almnc now does itself (a mode banner and its rules) is cut
        # from requests when its first line contains one of these (the banner's own name, such as "ZED MODE": never a
        # generic word, which would cut your own hooks too). The plugin stays installed. Empty: nothing is cut this way.
        "off_hook_text": [],
        # Hook text between these [open, close] marker pairs is cut from requests, markers included (e.g. ["<notes>", "</notes>"]).
        "strip_markers": [],
        "disable_claudeai_connectors": False,  # true: sessions start with claude.ai connectors disabled
        # Hooks only `almnc` sessions run, in Claude Code's settings format:
        # {"SessionStart": [{"matcher": "startup", "hooks": [{"type": "command", "command": "..."}]}]}
        "hooks": {},
        "agent_rules": True,  # a SubagentStart hook gives every sub-agent the working rules (agent_rules.md)
        "agent_rules_text": "",  # your own wording instead of the packaged rules ("" keeps them)
    },
    "startup": {
        "agent_chars": 160,  # characters of description kept for a listed agent type (enough to tell when to use it); 0 leaves the agent listing alone
        "force_agents": True,  # the sub-agent tool accepts only the listed specialist agent types (startup.ForceAgentsLayer)
        "strip_spawn_rule": False,  # opt-in: cuts the spawn-rule paragraph some plans send in the Agent description
        "force_agents_skip": ["general-purpose", "claude"],  # agent types it may not pick: the generic ones
        "sub_skill_chars": 0,  # description characters kept per listed skill in a sub-agent thread (0: names only; the full text shows on a match)
        "sub_cold": ["Agent", "Task"],  # tools also deferred in sub-agent threads (none of 5,000 logged sub-agent requests spawned one)
        "sub_ttl": "1h",  # cache life of a sub-agent's tools and system prompt: "1h" costs 2x to write instead of 1.25x but survives a pause; "" keeps the client's 5 minutes
        "system_prefix": False,  # move the stable startup sections to the end of the system prompt so a new conversation can read them from cache (sysprefix.py)
    },
    "tools": {
        "enabled": True,
        # deferred unless the conversation or the project's history calls for them
        "cold": ["Artifact", "ListAgents", "PowerShell", "ReportFindings", "ScheduleWakeup", "SendFeedback"],
        "hot": [],  # tool names never deferred
        "promote_after": 2,  # conversations in the last 30 (of the same kind: main, or one sub-agent type) that used a cold tool before it stays loaded
    },
    "memory": {
        "enabled": True,
        "recall": True,
        "recall_chars": 2400,  # most characters of memory added to a new conversation
        "sub_recall_chars": 800,  # the same for a sub-agent's first message
        "finding_recall_lines": 5,
        "tools": True,  # give Claude Code the memory_search / memory_read tools
        "keep_days": 365,  # conversations untouched for longer are deleted; 0 keeps everything
        "summary_model": "claude-haiku-5-5",  # writes each exchange's title and summary in the background; "" keeps rule-written text
        "daily_calls": 600,  # most summary calls per day
        "always_load": False,  # list the memory tools in every session start instead of behind ToolSearch (adds their schemas, about 1,000 tokens)
        "auto_import": False,  # off: importing is manual (`almnc import`); on: while the proxy runs, import new Claude Code transcripts of stored projects, once an hour, then summarize them and make their vectors (autoimport.py)
        "auto_import_days": 14,  # transcripts older than this are not imported
        "banner": True,  # show the person a short memory summary when a session starts (a SessionStart hook; never enters the prompt)
        "semantic": True,  # search by meaning when the optional packages and model are installed (see semantic.py)
    },
    "library": {
        "enabled": True,  # false: the prompt library tells Claude nothing (ALMNC_DISABLE=library)
        "min_tools": 5,  # every exchange with a tool call leaves an entry in the prompt library (no model call; deleted with its conversation); searches and lists show those with at least this many calls
        "inject": True,  # tell Claude how an earlier, matching prompt was solved (see library.py)
        "threshold": 0.6,  # share (0 to 1) of a stored prompt's words the typed text must contain before that note is shown
        "note_chars": 800,  # most characters of that note
    },
    "compaction": {
        "enabled": True,
        "working_tokens": 120000,  # a main thread that grows this far past its size after its last compaction is told it is too long, so Claude Code compacts
        "target_tokens": 40000,  # most tokens the summary that replaces it may take
        "stub_over_tokens": 1000,
        "stub_after_calls": 3,
        "stub_when_cold": True,  # add a new stub only on a request whose prompt cache is already gone; false: stub as soon as a result qualifies
    },
    # Opt-in prompt-cache keepalive (keepalive.py): while a conversation is paused, a tiny request that reads its
    # cached prefix restarts the cache's life. Costs about a tenth of the prefix per ping, against a full rewrite on return.
    "keepalive": {
        "enabled": False,
        "max_idle_minutes": 25,  # stop pinging a conversation this long after its last real reply
        "max_lanes": 4,  # conversation threads kept alive at once (the least recently active is dropped first)
    },
}


# ALMNC_DISABLE name -> the (section, key, off value) settings that switch it off
_OFF = {
    "skills": [("skills", "enabled", False)],
    "agents": [("startup", "agent_chars", 0), ("startup", "force_agents", False), ("startup", "strip_spawn_rule", False)],
    "tools": [("tools", "enabled", False)],
    "memory": [("memory", "enabled", False)],
    "compaction": [("compaction", "enabled", False)],
    "library": [("library", "enabled", False)],
    "profile": [("profile", "enabled", False)],
    "keepalive": [("keepalive", "enabled", False)],
    "startup": [("startup", "agent_chars", 0), ("startup", "force_agents", False), ("startup", "strip_spawn_rule", False), ("startup", "system_prefix", False), ("startup", "sub_ttl", "")],
}

POSIX = os.name != "nt"


def private(path, mode: int):
    """Limit a file or folder to this user. Does nothing on Windows, where the profile folder is already private."""
    if POSIX:
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def home() -> Path:
    custom = os.environ.get("ALMNC_HOME")
    if not custom:
        migrate.move_legacy(Path.home() / ".almnc")
    path = Path(custom or Path.home() / ".almnc")
    path.mkdir(parents=True, exist_ok=True)
    private(path, 0o700)  # holds the stored conversations, so no other user may list it
    return path


def config_path() -> Path:
    return home() / "config.json"


def _merge(base, over):
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def _file() -> dict:
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


_HOOK_NEEDS = {"command": ("command", "file"), "prompt": ("prompt",), "agent": ("prompt",), "http": ("url",),
               "mcp_tool": ("server", "tool")}


def _hook_ok(h) -> bool:
    need = _HOOK_NEEDS.get(h.get("type")) if isinstance(h, dict) else None
    if not need:
        return False
    given = [isinstance(h.get(k), str) and bool(h[k]) for k in need]
    return any(given) if h["type"] == "command" else all(given)


def _hooks_ok(value) -> bool:
    return isinstance(value, dict) and all(
        isinstance(event, str) and isinstance(groups, list) and all(
            isinstance(g, dict) and isinstance(g.get("hooks"), list) and isinstance(g.get("matcher", ""), str)
            and all(_hook_ok(h) for h in g["hooks"])
            for g in groups)
        for event, groups in value.items())


def _markers_ok(value) -> bool:
    return isinstance(value, list) and all(
        isinstance(p, list) and len(p) == 2 and all(isinstance(s, str) and s for s in p) for p in value)


_CHECKS = {"hooks": (_hooks_ok, "an object of events to lists of hook groups, each with an optional matcher string and a hooks list of command, prompt, agent, http or mcp_tool hooks"),
           "strip_markers": (_markers_ok, "a list of [open, close] pairs of non-empty strings")}


def load() -> dict:
    cfg = _merge(copy.deepcopy(DEFAULTS), _file())
    for key, (ok, want) in _CHECKS.items():
        if not ok(cfg["profile"][key]):
            print(f"Almnc: profile.{key} in config.json is ignored: it must be {want}", file=sys.stderr)
            cfg["profile"][key] = copy.deepcopy(DEFAULTS["profile"][key])
    if os.environ.get("ALMNC_UPSTREAM"):
        cfg["upstream"] = os.environ["ALMNC_UPSTREAM"]
    # ALMNC_DISABLE=skills,agents,... turns those off for one run; "all" is every name in _OFF
    names = list(filter(None, (os.environ.get("ALMNC_DISABLE") or "").replace(" ", "").split(",")))
    for name in _OFF if "all" in names else names:
        for section, key, off in _OFF.get(name, ()):
            cfg[section][key] = copy.deepcopy(off)
    return cfg


def set_value(dotted: str, raw: str) -> object:
    """Set `a.b` in config.json. The value is JSON when it parses, else a string."""
    node = DEFAULTS
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise KeyError(dotted)
        node = node[part]
    try:
        value = json.loads(raw)
    except ValueError:
        value = {"on": True, "off": False}.get(raw.lower(), raw) if isinstance(node, bool) else raw
    if type(value) is not type(node) and not (isinstance(node, (int, float)) and isinstance(value, (int, float))):
        raise TypeError(f"{dotted} expects {type(node).__name__}")
    check = _CHECKS.get(dotted.split(".")[-1]) if dotted.startswith("profile.") else None
    if check and not check[0](value):
        raise TypeError(f"{dotted} must be {check[1]}")
    data = _file()
    target = data
    parts = dotted.split(".")
    for part in parts[:-1]:
        target = target.setdefault(part, {})
    target[parts[-1]] = value
    config_path().write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return value
