import copy
import json
import os
import tempfile
import unittest

from helpers import Rig

from getalmnc import compact, startup
from getalmnc.compact import CompactLayer
from getalmnc.memory import Memory, MemoryLayer, ProjectLayer
from getalmnc.store import State, Store

SESSION_TEXT = "# Environment\n - Primary working directory: /nowhere/demo\n"
BASH = {"name": "Bash", "description": "run", "input_schema": {"type": "object"}}
MEMORY_READ = {"name": "mcp__almnc__memory_read", "description": "read", "input_schema": {"type": "object"}}
TOOLS = [BASH, MEMORY_READ]


def human(text, marker=False):
    block = {"type": "text", "text": text}
    if marker:
        block["cache_control"] = {"type": "ephemeral"}
    return {"role": "user", "content": [{"type": "text", "text": "<system-reminder>rules v1</system-reminder>"}, block]}


def turn(n):
    """One finished exchange: a question, a tool call, its result, a final answer."""
    return [human(f"Question {n}: how does part {n} of the importer work?"),
            {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "", "signature": f"sig{n}"},
                {"type": "tool_use", "id": f"t{n}", "name": "Bash", "input": {"command": f"cat part{n}.py"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{n}", "content": f"source of part {n} " * 30}]},
            {"role": "assistant", "content": [{"type": "text", "text": f"Part {n} parses rows and the codeword is zebra{n}."}]}]


def history(turns, last="And what about the exporter?"):
    first = turn(1)
    system = {"role": "system", "content": [
        {"type": "text", "text": SESSION_TEXT},
        {"type": "tool_addition", "tool": {"type": "tool_reference", "name": "extra"}, "cache_control": {"type": "ephemeral"}}]}
    messages = [first[0], system, *first[1:]]
    for n in range(2, turns + 1):
        messages += turn(n)
    return messages + [human(last, marker=True)]


def body(messages, tools=None):
    return {"model": "m", "system": "You are Claude Code", "tools": TOOLS if tools is None else tools, "messages": messages}


class EstimateTest(unittest.TestCase):
    def test_a_late_count_still_counts_the_replies_after_its_own(self):
        from types import SimpleNamespace
        msgs = [{"role": "user", "content": "u" * 300}, {"role": "assistant", "content": "a" * 300},
                {"role": "user", "content": "u" * 300}, {"role": "assistant", "content": "b" * 300},
                {"role": "user", "content": "u" * 300}]
        seen = {"messages": 1, "tokens": 1000}
        got = compact.estimate({"messages": msgs}, SimpleNamespace(state=None), msgs, seen)
        later = sum(len(json.dumps(m)) for m in msgs[2:]) / compact.CHARS_PER_TOKEN
        self.assertEqual(got, int(1000 + later))  # msgs[1] is the counted reply; msgs[2..4] are not in the count

    def test_the_added_part_uses_the_lanes_measured_characters_per_token(self):
        from types import SimpleNamespace
        msgs = [{"role": "user", "content": "u" * 300}, {"role": "assistant", "content": "a" * 300},
                {"role": "user", "content": "u" * 1200}]
        seen = {"messages": 1, "tokens": 1000, "chars": 4000}  # 4.0 characters per token
        got = compact.estimate({"messages": msgs}, SimpleNamespace(state=None), msgs, seen)
        added = len(json.dumps(msgs[2]))
        self.assertEqual(got, int(1000 + added / 4.0))

    def test_a_full_estimate_uses_the_lanes_measured_ratio_when_the_count_is_stale(self):
        from types import SimpleNamespace
        msgs = [{"role": "user", "content": "u" * 1200}]
        seen = {"messages": 99, "tokens": 1000, "chars": 4000}  # describes a longer body, so the whole body is estimated
        got = compact.estimate({"messages": msgs}, SimpleNamespace(state=None), msgs, seen)
        self.assertEqual(got, int((len(json.dumps(msgs[0])) + len('""')) / 4.0))  # the empty system prompt is two characters

    def test_without_a_measured_ratio_the_estimate_falls_back_to_three_characters_per_token(self):
        from types import SimpleNamespace
        msgs = [{"role": "user", "content": "u" * 300}, {"role": "assistant", "content": "a" * 300},
                {"role": "user", "content": "u" * 1200}]
        ctx = SimpleNamespace(state=None)
        self.assertEqual(compact.CHARS_PER_TOKEN, 3.0)
        got = compact.estimate({"messages": msgs}, ctx, msgs, {"messages": 1, "tokens": 1000})  # a record with no chars
        self.assertEqual(got, int(1000 + len(json.dumps(msgs[2])) / 3.0))
        got = compact.estimate({"messages": msgs}, ctx, msgs, None)
        self.assertEqual(got, int((sum(len(json.dumps(m)) for m in msgs) + len('""')) / 3.0))


class LayerCase(unittest.TestCase):
    trigger = 2000

    def setUp(self):
        self.store = Store(os.path.join(tempfile.mkdtemp(prefix="almnc-cmp-"), "a.db"))
        self.state = State(self.store.path.with_name("state.db"))
        self.addCleanup(self.store.close)
        self.memory = Memory(self.store, self.state)
        layers = [ProjectLayer(self.memory), CompactLayer(self.memory), MemoryLayer(self.memory),
                  startup.SkillsLayer(), startup.ToolsLayer()]
        self.rig = Rig(layers=layers, store=self.store, state=self.state,
                       overrides={"compaction.trigger_tokens": self.trigger, "compaction.target_tokens": 1500,
                                  "memory.recall": False, "memory.summary_model": ""})
        self.addCleanup(self.rig.close)

    def send(self, messages):
        self.rig.messages(body(copy.deepcopy(messages)))
        return self.rig.sent()["messages"]


MODEL = "claude-haiku-5-5"


def loop(n, start=0, size=3000, special=None):
    """A tool loop: `n` tool calls and their results, ids u<start>... `special` maps an index to overrides for that result block."""
    out = []
    for i in range(start, start + n):
        block = {"type": "tool_result", "tool_use_id": f"u{i}", "content": f"r{i} " + "x" * size}
        block.update((special or {}).get(i, {}))
        out += [{"role": "assistant", "content": [{"type": "text", "text": f"step {i}"},
                                                  {"type": "tool_use", "id": f"u{i}", "name": "Bash", "input": {"command": f"run {i}"}}]},
                {"role": "user", "content": [block]}]
    return out


def long_turn(n, **kw):
    return history(2, last="Do the long job please") + loop(n, **kw)


def results(messages):
    """The tool results of the tool loop (the ones whose id starts with u)."""
    return [b for m in messages if m.get("role") == "user" for b in compact.rq.blocks(m)
            if b.get("type") == "tool_result" and str(b.get("tool_use_id")).startswith("u")]


def stubbed(messages):
    return [b["tool_use_id"] for b in results(messages) if str(b.get("content")).startswith("[Almnc removed")]


if __name__ == "__main__":
    unittest.main()
