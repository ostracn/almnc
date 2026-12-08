"""Second line of the clean profile: whatever of an off plugin or skill still reaches a request is cut out.

The launcher keeps off plugins and hooks from loading at all (profile.py). This layer covers sessions it did not
start (`almnc serve` with a plain `claude`), and anything a project's own settings switched back on. It only
removes, and decides from the request alone, so a conversation is rewritten to the same bytes every time.
"""
import re

from . import request as rq
from .profile import off_names
from .startup import AGENT_MARK, SKILL_MARK, parse_listing
from .sysprefix import _cuts


def _startup(msg, text) -> bool:
    """Claude Code's startup listings come in a system message or a whole system-reminder block (as startup.startup_blocks)."""
    return msg.get("role") == "system" or (
        msg.get("role") == "user" and text.lstrip().startswith(rq.REMINDER) and text.rstrip().endswith("</system-reminder>"))

PLACEHOLDER = "."  # what a message holds when everything in it was cut: a message is never dropped
_HOOK = re.compile(r"(?:\w+:)?\w+ hook (?:additional context|success): ")
# shortcut: hook text has no closing mark, so it is cut at the next thing Claude Code writes after it. If a
# future version adds a new section type, that section is cut with the hook text until one of these ends it.
_END = re.compile(r"\n\n(?=# Environment|The following (?:skills|tools|deferred|MCP)|You are powered|<system-reminder>)"
                  r"|\n(?=\w+(?::\w+)? hook (?:success|additional context))|</system-reminder>")


def _off(name: str, names) -> bool:
    return any(name == n or name.startswith(n + ":") for n in names)


def _has(needle: str, text: str) -> bool:
    return re.search(re.escape(needle), text, re.I) is not None


def _cut_hooks(text: str, names, markers=(), pairs=()) -> str:
    """The text without the hook output that mentions an off plugin (its first 400 characters decide) or opens with a marker (its first line)."""
    out, at = [], 0
    for m in _HOOK.finditer(text):
        if m.start() < at:
            continue
        end = _END.search(text, m.end())
        stop = end.start() if end else len(text)
        head = text[m.end():min(m.end() + 400, stop)]
        first = next((line for line in head.splitlines() if line.strip()), "")
        pair = next((p for p in pairs if _has(p[0], head)), None)
        if any(_has(n, head) for n in names) or any(_has(k, first) for k in markers) or pair:
            close = re.compile(re.escape(pair[1]), re.I).search(text, m.end()) if pair else None
            if close:
                stop = close.end()
            out.append(text[at:m.start()])
            at = stop
    out.append(text[at:])
    return "".join(out)


def _cut_listing(text: str, mark: str, names) -> str:
    found = parse_listing(text, mark)
    if not found:
        return text
    start, end, entries = found
    kept = [(n, d) for n, d in entries if not _off(n, names)]
    if len(kept) == len(entries):
        return text
    body = text[start:end]
    first = body.find("\n- ")
    head = body[:first + 1] if first >= 0 else body
    return text[:start] + head + "\n".join(f"- {n}: {d}" for n, d in kept) + text[end:]


def _cut_lines(text: str, prefixes) -> str:
    return "".join(line for line in text.splitlines(True) if not line.startswith(prefixes))


def _cut_instructions(text: str, names) -> str:
    """MCP server instructions: the `## plugin:<name>:...` sections of off plugins."""
    for n in names:
        text = re.sub(rf"(?ms)^## plugin:{re.escape(n)}:.*?(?=^## |\Z)", "", text)
    return text


def _cut_advisor(text: str) -> str:
    """The text without its `# Advisor Tool` sections."""
    out, last = [], 0
    for label, start, end in _cuts(text):
        if label == "advisor notes":
            out.append(text[last:start])
            last = end
    out.append(text[last:])
    return "".join(out)


def _advisor(body, ctx):
    """A sub-agent cannot call the advisor: its tool and the section that describes it go, so it cannot hand its transcript
    up. Its messages stay as they are, and a cache mark stays on the block it was on."""
    if ctx.thread != "sub":
        return
    tools = body.get("tools")
    if isinstance(tools, list):
        body["tools"] = [t for t in tools if not (isinstance(t, dict) and str(t.get("type", "")).startswith("advisor_"))]
    system = body.get("system")
    if isinstance(system, str) and _cut_advisor(system) != system:
        body["system"] = _cut_advisor(system) or PLACEHOLDER
    elif isinstance(system, list):
        kept = []
        for block in system:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                was = block["text"]
                cut = _cut_advisor(was)
                if cut != was:
                    if cut.strip():
                        block["text"] = cut
                    elif "cache_control" in block:
                        block["text"] = PLACEHOLDER
                    else:
                        continue
            kept.append(block)
        body["system"] = kept


class StripLayer:
    def transform(self, body, ctx):
        _advisor(body, ctx)
        if not ctx.cfg["profile"]["enabled"]:
            return
        names = off_names(ctx.cfg)
        pairs = tuple(tuple(p) for p in ctx.cfg["profile"].get("strip_markers") or ())
        markers = tuple(ctx.cfg["profile"].get("off_hook_text") or ())
        if not names and not pairs and not markers:
            return
        tool_prefix = tuple(f"mcp__plugin_{n}_" for n in names)
        if isinstance(body.get("tools"), list):
            body["tools"] = [t for t in body["tools"]
                             if not (isinstance(t, dict) and str(t.get("name", "")).startswith(tool_prefix))]
        system = body.get("system")
        for block in system if isinstance(system, list) else []:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                block["text"] = _cut_instructions(block["text"], names)
        if isinstance(system, str):
            body["system"] = _cut_instructions(system, names)
        # A text block the cut left empty goes, because upstream refuses an empty one (and the proxy then sends the
        # request unstripped). Its cache mark moves to the next text or tool_result block of the message; with none
        # left, a placeholder carries it. A message is never dropped: that could put two of one role in a row, or
        # end the request on an assistant turn.
        for msg in body.get("messages") or []:
            if not isinstance(msg, dict):
                continue
            if isinstance(msg.get("content"), str):
                was = msg["content"]
                msg["content"] = self._text(was, names, tool_prefix, markers, _startup(msg, was), pairs) if was.strip() else was
                if was.strip() and not msg["content"].strip():
                    msg["content"] = PLACEHOLDER
                continue
            kept, mark = [], None
            for block in rq.blocks(msg):
                if block.get("type") == "text" and isinstance(block.get("text"), str):
                    was = block["text"]
                    block["text"] = self._text(was, names, tool_prefix, markers, _startup(msg, was), pairs)
                    if was.strip() and not block["text"].strip():
                        mark = mark or block.get("cache_control")
                        continue
                elif block.get("type") == "tool_addition":
                    tool = block.get("tool") or {}
                    name = (tool.get("definition") or {}).get("name") or tool.get("name") or ""
                    if str(name).startswith(tool_prefix):
                        continue
                if mark and block.get("type") in ("text", "tool_result"):
                    if "cache_control" not in block:
                        block["cache_control"] = mark
                    mark = None
                kept.append(block)
            if isinstance(msg.get("content"), list):
                if msg["content"] and (not kept or mark):
                    kept.append({"type": "text", "text": PLACEHOLDER, **({"cache_control": mark} if mark else {})})
                msg["content"] = kept

    @staticmethod
    def _text(text, names, tool_prefix, markers, startup, pairs=()):
        text = _cut_hooks(text, names, markers, pairs)
        if not startup:  # a listing quoted in what a person or the model wrote is left as written
            return text
        text = _cut_listing(text, SKILL_MARK, names)
        text = _cut_listing(text, AGENT_MARK, names)
        return _cut_lines(text, tool_prefix) if "mcp__plugin_" in text else text
