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
TAIL = 300
MIN_BODY = 20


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
    """Remember the Agent calls in the main thread's reply once per call id: subagent_type, the first 2000 characters of the prompt and, for a longer prompt, its last 300 (so prompts sharing a long start still differ)."""
    if state is None or not isinstance(reply, dict):
        return
    new = []
    for block in reply.get("content") or []:
        spec = block.get("input") if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") in SPAWNERS else None
        if isinstance(spec, dict) and key(spec.get("subagent_type")) and _text(spec.get("prompt")):
            full = _text(spec["prompt"])
            new.append({"id": str(block.get("id")), "type": key(spec["subagent_type"]), "prompt": full[:PROMPT], "tail": full[-TAIL:] if len(full) > PROMPT else "", "lane": ""})
    if new:
        state.update(f"agentcalls:{session}", lambda old: ((old or []) + [c for c in new if c["id"] not in {o["id"] for o in old or []}])[-CALLS:])


def _free(old, probe, kind=None) -> list:
    free = [c for c in old or [] if not c["lane"] and len(c["prompt"]) >= MIN_PROMPT and c["prompt"] in probe and c.get("tail", "") in probe and (kind is None or c["type"] == key(kind))]
    longest = max((len(c["prompt"]) + len(c.get("tail", "")) for c in free), default=0)
    return [c for c in free if len(c["prompt"]) + len(c.get("tail", "")) == longest]


def _by_system(system, cwd) -> str:
    """The scanned agent whose definition body is the longest one that starts the request's last system block; "" when none or two tie. Text elsewhere in a block is shared (notes, environment, hooks), never a definition."""
    blocks = [_text(b.get("text")) for b in system if isinstance(b, dict)] if isinstance(system, list) else [_text(system)]
    blocks = [b for b in blocks if b]
    if not blocks:
        return ""
    hits = sorted(((len(body), name) for name, body in bodies(cwd).items() if blocks[-1].startswith(body)), reverse=True)
    return hits[0][1] if hits and (len(hits) == 1 or hits[0][0] > hits[1][0]) else ""


def resolve(state, session, ident, header, first_text, system=None, cwd=None) -> str:
    """The agent type of a sub-agent request, kept per agent id (`ident`; the lane when there is no id), so compaction keeps it.
    A specific header is authoritative, and claims the parent's Agent call it answers so no later generic agent takes that call.
    A generic one ('custom' or empty, which Claude Code sends for every agent defined by the user, a project or a plugin) is
    named from, in order: the scanned agent definition inside the request's system prompt (the parent cannot change a
    sub-agent's system prompt, and the name is only a layer label, never a permission); then the main thread's own Agent
    call whose prompt the first message contains, once per call. "" when neither gives a single answer."""
    probe = _text(first_text)
    if key(header) not in GENERIC:
        if state is not None and probe and state.get(f"agentcalls:{session}"):
            def take(old):
                free = _free(old, probe, key(header))
                if free:
                    free[0]["lane"] = ident
                return old or []
            state.update(f"agentcalls:{session}", take)
        return header
    if state is None or not ident:
        return ""
    slot = f"agentname:{session}:{ident}"
    kept = state.get(slot)
    if kept:
        return "" if kept == DEFAULT else kept
    named = _by_system(system, cwd)
    found = [named]

    def claim(old):
        free = _free(old, probe, named or None)
        if free and (named or len({c["type"] for c in free}) == 1):
            free[0]["lane"] = ident
            found.append(free[0]["type"])
        return old or []
    if probe and state.get(f"agentcalls:{session}"):
        state.update(f"agentcalls:{session}", claim)
    name = next((f for f in found if f), "")
    state.put(slot, name or DEFAULT)
    return name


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


def _files(cwd=None):
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    dirs = [(home / "agents", "")]
    if cwd:
        dirs.append((Path(cwd) / ".claude" / "agents", ""))
    try:
        for folder in (home / "plugins" / "cache").glob("*/*/*/agents"):
            dirs.append((folder, _plugin(folder.parent) + ":"))
    except OSError:
        pass
    for folder, prefix in dirs:
        try:
            for path in folder.glob("*.md"):
                if _name(path):
                    yield prefix + _name(path), path
        except OSError:
            pass


def scan(cwd=None) -> list:
    """The agent names Claude Code gives: the front matter name of each file in ~/.claude/agents and the project's
    .claude/agents, and plugin:name for an installed plugin's agents (plugins/cache/MARKET/PLUGIN/VERSION/agents).
    Marketplace clones and the agents folders inside skills are not installed agents."""
    return sorted({name for name, _ in _files(cwd)})


def bodies(cwd=None) -> dict:
    """name -> the normalised text after the front matter of each scanned agent file (the system prompt Claude Code sends), when long enough to be telling."""
    out = {}
    for name, path in _files(cwd):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        if lines[:1] == ["---"]:
            end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
            lines = lines[end + 1:] if end else lines
        body = _text("\n".join(lines))
        if len(body) >= MIN_BODY:
            out[name] = body
    return out
