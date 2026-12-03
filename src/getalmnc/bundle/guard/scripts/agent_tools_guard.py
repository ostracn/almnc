"""PreToolUse: a listed agent may use only the tools in its agent_tools.json entry; no sub-agent may run a command listed under never."""
import json
import os
import re
import sys

import guardlib

WRITE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
SHELL_TOOLS = ("Bash", "PowerShell")
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_tools.json")
PREFIX = "almnc:"
NEVER = "Sub-agents do not run this command: it matches a never entry in agent_tools.json; the lead runs it."


def _load():
    with open(os.environ.get("ALMNC_AGENT_TOOLS") or DATA, encoding="utf-8") as handle:
        return json.load(handle)


def _agent_name(payload):
    agent_type = str(payload.get("agent_type") or "").strip().casefold()
    return agent_type[len(PREFIX):] if agent_type.startswith(PREFIX) else agent_type


def _is_sub_agent(payload):
    transcript = str(payload.get("transcript_path") or "").replace("\\", "/")
    return bool(payload.get("agent_id")) or "/subagents/agent-" in transcript


def _forbidden(command, never):
    for line in command.casefold().replace(".exe", "").splitlines():
        words = set(re.findall(r"\w+", line))
        for entry in never:
            wanted = set(re.findall(r"\w+", str(entry).casefold()))
            if wanted and wanted <= words:
                return True
    return False


def check(tool, args, payload):
    data = _load()
    agent_type = _agent_name(payload)
    if agent_type:
        agents = data.get("agents", {})
        if agent_type not in agents:
            return None
        if tool in WRITE_TOOLS and tool not in agents[agent_type].get("tools", []):
            return (f"The almnc:{agent_type} agent may not use {tool}: {tool} is not in its tools list "
                    "in agent_tools.json.")
    elif not _is_sub_agent(payload):
        return None
    if tool in SHELL_TOOLS and _forbidden(str(args.get("command") or ""), data.get("never", [])):
        return NEVER
    return None


if __name__ == "__main__":
    sys.exit(guardlib.run(check, payload=True))
