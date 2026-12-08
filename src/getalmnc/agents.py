"""The sub-agent names a user has: ~/.claude/agents, the project's .claude/agents and plugin agents/ folders."""
import os
from pathlib import Path


def scan(cwd=None) -> list:
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    dirs = [home / "agents"]
    if cwd:
        dirs.append(Path(cwd) / ".claude" / "agents")
    plugins = home / "plugins"
    if plugins.is_dir():
        dirs += [p for p in plugins.glob("**/agents") if p.is_dir()]
    names = set()
    for d in dirs:
        try:
            names.update(p.stem for p in d.glob("*.md"))
        except OSError:
            pass
    return sorted(names)
