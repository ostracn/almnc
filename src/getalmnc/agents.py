"""The sub-agent names a user has: ~/.claude/agents, the project's .claude/agents and plugin agents/ folders."""
import json
import os
from pathlib import Path

OWNER = "lead"
DEFAULT = "agent"
NAME_CHARS = 64


def key(name) -> str:
    """A layer name as stored and compared: trimmed, lower case, at most 64 characters, no comma or star (they split and widen read lists)."""
    return str(name or "").strip().lower().replace(",", "-").replace("*", "-")[:NAME_CHARS].strip()


def layer_name(name) -> str:
    """The layer a sub-agent writes to. The owner's name and an empty one are ordinary sub-agents: they share the layer `agent`."""
    found = key(name)
    return found if found and found != OWNER else DEFAULT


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
