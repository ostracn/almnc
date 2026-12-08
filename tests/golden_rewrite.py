"""Golden check for the layer pipeline: `rewrite` must give the same bytes for the same request.

    python tests/golden_rewrite.py record   write tests/golden/rewrite.json from the current code
    python tests/golden_rewrite.py check    compare the current code with it (exit 1 on any difference)
"""
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
GOLDEN = HERE / "golden" / "rewrite.json"
os.environ["ALMNC_HOME"] = tempfile.mkdtemp(prefix="almnc-golden-")
sys.path.insert(0, str(HERE.parent / "src"))

from getalmnc import config  # noqa: E402


SPAWN_PARAGRAPH = ("**Do not spawn agents unless the user asks.** Each spawn starts cold and re-derives context you already have "
                   "— it's the expensive path on this plan. A task with \"multiple angles,\" \"thorough,\" or several parts is not a "
                   "request to spawn; handle it inline with your own tools. Only use this tool when the user explicitly says to use a "
                   "subagent, or names one of the available agent types.")


def bodies():
    big = "x " * 3000
    tools = [{"name": n, "description": "d " * 20, "input_schema": {"type": "object", "properties": {}}}
             for n in ("Read", "Bash", "Agent", "Skill")]
    system = [{"type": "text", "text": "You are Claude Code.\ncwd: C:/work/demo\n"}, {"type": "text", "text": "Rules " * 50}]
    msgs = [{"role": "user", "content": "fix the bug in parser.py"}]
    for i in range(6):
        msgs.append({"role": "assistant", "content": [{"type": "text", "text": f"step {i}"},
                                                      {"type": "tool_use", "id": f"t{i}", "name": "Read", "input": {"p": i}}]})
        msgs.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{i}", "content": big + str(i)}]})
    yield "main_long", {"model": "claude-sonnet-4-5", "system": system, "tools": tools, "messages": msgs, "max_tokens": 1024}
    yield "main_first", {"model": "claude-sonnet-4-5", "system": system, "tools": tools, "messages": msgs[:1], "max_tokens": 1024}
    yield "title_no_tools", {"model": "claude-haiku-4-5", "system": "title", "messages": msgs[:1], "max_tokens": 64}
    yield "string_system", {"model": "claude-opus-4-5", "system": "plain", "tools": tools, "messages": msgs[:3], "max_tokens": 8}
    for name, desc in (("agent_with_spawn_rule", "Launch a new agent.\n\n" + SPAWN_PARAGRAPH + "\n\nUsage notes."),
                       ("agent_without_spawn_rule", "Launch a new agent.\n\nUsage notes.")):
        agent = [{"name": "Agent", "description": desc, "input_schema": {"type": "object", "properties": {}}}]
        yield name, {"model": "claude-sonnet-4-5", "system": system, "tools": agent, "messages": msgs[:1], "max_tokens": 1024}
    yield "empty_messages", {"model": "claude-sonnet-4-5", "messages": []}


def run():
    from getalmnc import proxy
    cfg = config.load()
    cfg["upstream"] = "http://127.0.0.1:9"
    cfg["startup"]["strip_spawn_rule"] = True
    p = proxy.build(cfg)
    out = {}
    for name, body in bodies():
        raw = json.dumps(body).encode()
        ctx = proxy.Ctx(p, {"x-claude-code-session-id": "sess-1"}, "messages")
        sent, _ = p.rewrite(raw, ctx)
        out[name] = {"sha256": hashlib.sha256(sent).hexdigest(), "bytes": len(sent), "changed": sent != raw,
                     "lane": ctx.lane, "thread": ctx.thread, "stats": json.loads(json.dumps(ctx.stats, sort_keys=True, default=str))}
    return out


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    got = run()
    if mode == "record":
        GOLDEN.write_text(json.dumps(got, indent=1, sort_keys=True), encoding="utf-8")
        print("recorded", len(got), "cases")
    else:
        want = json.loads(GOLDEN.read_text(encoding="utf-8"))
        bad = [k for k in want if got.get(k) != want[k]]
        for k in bad:
            print("DIFF", k, "\n  want", want[k], "\n  got ", got.get(k))
        print("ok" if not bad else f"{len(bad)} differ")
        sys.exit(1 if bad else 0)
