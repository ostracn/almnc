"""The sub-agent names a user has: ~/.claude/agents, the project's .claude/agents and plugin agents/ folders."""
import json
import os
from pathlib import Path

OWNER = "lead"
DEFAULT = "agent"
NAME_CHARS = 64
GENERIC = {"", "custom"}
SPAWNERS = ("Agent", "Task")
PROMPT = 2000
MIN_PROMPT = 12
CALLS = 64


def key(name) -> str:
    """A layer name as stored and compared: trimmed, lower case, at most 64 characters, no comma or star (they split and widen read lists)."""
    return str(name or "").strip().lower().replace(",", "-").replace("*", "-")[:NAME_CHARS].strip()


def layer_name(name) -> str:
    """The layer a sub-agent writes to. The owner's name and an empty one are ordinary sub-agents: they share the layer `agent`."""
    found = key(name)
    return found if found and found != OWNER else DEFAULT


def _text(value) -> str:
    return " ".join(str(value or "").split())


def note_calls(state, session, reply) -> None:
    """Remember the Agent calls in the main thread's reply (subagent_type and the start of the prompt), once per call id."""
    if state is None or not isinstance(reply, dict):
        return
    new = []
    for block in reply.get("content") or []:
        spec = block.get("input") if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") in SPAWNERS else None
        if isinstance(spec, dict) and key(spec.get("subagent_type")) and _text(spec.get("prompt"))[:PROMPT]:
            new.append({"id": str(block.get("id")), "type": key(spec["subagent_type"]), "prompt": _text(spec["prompt"])[:PROMPT], "lane": ""})
    if new:
        state.update(f"agentcalls:{session}", lambda old: ((old or []) + [c for c in new if c["id"] not in {o["id"] for o in old or []}])[-CALLS:])


def resolve(state, session, lane, header, first_text) -> str:
    """The agent type of a sub-agent request. A specific header is authoritative. A generic one ('custom' or empty, which
    Claude Code sends for every agent defined by the user, a project or a plugin) takes the subagent_type of the main
    thread's own Agent call whose prompt the first message contains (it may carry text before or after), once per call; "" when no single call matches."""
    if key(header) not in GENERIC:
        return header
    if state is None or not lane:
        return ""
    kept = state.get(f"agentname:{lane}")
    if kept:
        return kept
    probe, found = _text(first_text), []

    def claim(old):
        free = [c for c in old or [] if not c["lane"] and len(c["prompt"]) >= MIN_PROMPT and c["prompt"] in probe]
        longest = max((len(c["prompt"]) for c in free), default=0)
        free = [c for c in free if len(c["prompt"]) == longest]
        if free and len({c["type"] for c in free}) == 1:
            free[0]["lane"] = lane
            found.append(free[0]["type"])
        return old or []
    if probe and state.get(f"agentcalls:{session}"):
        state.update(f"agentcalls:{session}", claim)
    if found:
        state.put(f"agentname:{lane}", found[0])
    return found[0] if found else ""


def _name(path) -> str:
    """The name in an agent file's front matter, else the file's name without .md."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    if lines[:1] == ["---"]:
        for line in lines[1:]:
            if line.strip() == "---":
                break
            if line.startswith("name:"):
                return line[5:].strip().strip("\"'") or path.stem
    return path.stem


def _plugin(version_dir) -> str:
    try:
        name = json.loads((version_dir / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")).get("name")
    except (OSError, ValueError, AttributeError):
        name = None
    return name if isinstance(name, str) and name.strip() else version_dir.parent.name


def scan(cwd=None) -> list:
    """The agent names Claude Code gives: the front matter name of each file in ~/.claude/agents and the project's
    .claude/agents, and plugin:name for an installed plugin's agents (plugins/cache/MARKET/PLUGIN/VERSION/agents).
    Marketplace clones and the agents folders inside skills are not installed agents."""
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    dirs = [(home / "agents", "")]
    if cwd:
        dirs.append((Path(cwd) / ".claude" / "agents", ""))
    try:
        for folder in (home / "plugins" / "cache").glob("*/*/*/agents"):
            dirs.append((folder, _plugin(folder.parent) + ":"))
    except OSError:
        pass
    names = set()
    for folder, prefix in dirs:
        try:
            names.update(prefix + _name(p) for p in folder.glob("*.md") if _name(p))
        except OSError:
            pass
    return sorted(names)
