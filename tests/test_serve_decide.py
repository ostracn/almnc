"""What `almnc serve` does through Pipeline.decide/finish (moved from the worker and host tests): the same bytes as the
golden recording, the compaction trigger, the cold verdict, every layer running, and the memory it files."""
import copy
import hashlib
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402  (sets ALMNC_HOME for this process)

from getalmnc import config, proxy  # noqa: E402
from getalmnc.pipeline import Pipeline  # noqa: E402
from getalmnc.startup import _daily  # noqa: E402

TOOLS = [{"name": "Read", "description": "d", "input_schema": {"type": "object"}}]
FIRST = {"role": "user", "content": "hello"}
GROWN = [FIRST, {"role": "assistant", "content": "word " * 2000}, {"role": "user", "content": "go on"}]
STOP = 'event: message_stop\ndata: {"type":"message_stop"}\n\n'


def body(*messages, cwd="/w"):
    return json.dumps({"model": "claude-sonnet-4-5", "max_tokens": 8, "system": f"Primary working directory: {cwd}",
                       "tools": TOOLS, "messages": list(messages)}).encode()


def pipeline(**compaction):
    cfg = copy.deepcopy(config.load())
    cfg["compaction"].update(compaction)
    layers, memory, store = proxy.build_layers(cfg)
    return Pipeline(cfg, state=memory.state, memory_store=store, layers=layers), store


def head(session):
    return {"x-claude-code-session-id": session}


class SameBytesAsRecorded(unittest.TestCase):
    def test_decide_matches_the_golden_recording(self):
        cfg = config.load()
        cfg["startup"]["strip_spawn_rule"] = True
        layers, memory, store = proxy.build_layers(cfg)
        pipe = Pipeline(cfg, state=memory.state, memory_store=store, layers=layers)
        want = json.loads(golden_rewrite.GOLDEN.read_text(encoding="utf-8"))
        for name, data in golden_rewrite.bodies():
            raw = json.dumps(data).encode()
            ctx, sent, orig, refusal = pipe.decide(raw, head("sess-1"), "messages")
            self.assertIsNone(refusal, name)
            self.assertEqual(hashlib.sha256(sent).hexdigest(), want[name]["sha256"], name)
            pipe.finish(ctx, orig, raw, sent, 200, STOP.encode(), time.time())

    def test_non_claude_request_is_returned_untouched(self):
        pipe, _ = pipeline()
        raw = body(FIRST)
        ctx, sent, orig, refusal = pipe.decide(raw, {}, "messages")
        self.assertEqual((ctx, sent, orig, refusal), (None, raw, None, None))

    def test_raw_utf8_survives(self):
        pipe, _ = pipeline()
        raw = json.dumps({"model": "x", "messages": [{"role": "user", "content": "café 你好 😀"}]}, ensure_ascii=False).encode()
        self.assertEqual(pipe.decide(raw, {}, "messages")[1], raw)


class CompactionTrigger(unittest.TestCase):
    def grow(self, pipe, session, messages=GROWN):
        pipe.decide(body(FIRST), head(session), "messages")  # sets the lane's baseline
        return pipe.decide(body(*messages), head(session), "messages")

    def test_a_grown_main_thread_is_refused_with_prompt_too_long(self):
        pipe, _ = pipeline(enabled=True, working_tokens=1000)
        refusal = self.grow(pipe, "grow")[3]
        self.assertEqual(refusal[0], 400)
        self.assertIn("prompt is too long", refusal[1]["error"]["message"])

    def test_a_small_room_refuses_a_short_body(self):
        pipe, _ = pipeline(enabled=True, working_tokens=50)
        self.assertEqual(self.grow(pipe, "room")[3][0], 400)

    def test_below_the_room_nothing_is_refused(self):
        pipe, _ = pipeline(enabled=True, working_tokens=10_000_000)
        self.assertIsNone(self.grow(pipe, "roomy")[3])

    def test_disabled_never_refuses(self):
        pipe, _ = pipeline(enabled=False, working_tokens=100)
        self.assertIsNone(self.grow(pipe, "off")[3])


class ColdAndLayers(unittest.TestCase):
    def test_a_new_lane_is_cold_and_a_repeat_within_the_ttl_is_not(self):
        pipe, _ = pipeline()
        raw = body(FIRST)
        ctx, sent, orig, _ = pipe.decide(raw, head("cold-1"), "messages")
        self.assertTrue(ctx.cold)
        pipe.finish(ctx, orig, raw, sent, 200, STOP.encode(), time.time())
        self.assertFalse(pipe.decide(raw, head("cold-1"), "messages")[0].cold)

    def test_every_layer_runs(self):
        pipe, _ = pipeline()
        ran = []
        for layer in pipe.layers:
            original = layer.transform
            layer.transform = (lambda o, n: lambda b, c: (ran.append(n), o(b, c))[1])(original, type(layer).__name__)
        pipe.decide(body(FIRST), head("all-layers"), "messages")
        self.assertEqual(ran, [type(layer).__name__ for layer in pipe.layers])
        self.assertIn("MemoryLayer", ran)
        self.assertIn("StripLayer", ran)


class MemoryFiling(unittest.TestCase):
    def test_a_finished_exchange_is_filed_under_its_project(self):
        cfg = copy.deepcopy(config.load())
        cfg["memory"]["summary_model"] = ""
        layers, memory, store = proxy.build_layers(cfg)
        pipe = Pipeline(cfg, state=memory.state, memory_store=store, layers=layers)
        raw = json.dumps({"model": "claude-sonnet-4-5", "max_tokens": 8, "tools": TOOLS,
                          "system": "Primary working directory: C:/work/serve-observe",
                          "messages": [{"role": "user", "content": "please fix the login bug in serve observe"}]}).encode()
        ctx, sent, orig, _ = pipe.decide(raw, head("serve-observe"), "messages")
        reply = json.dumps({"type": "message", "model": "claude-sonnet-4-5", "content": [{"type": "text", "text": "done"}],
                            "stop_reason": "end_turn", "usage": {"input_tokens": 50, "output_tokens": 5}})
        pipe.finish(ctx, orig, raw, sent, 200, reply.encode(), time.time())
        pipe.drain()
        projects = [row["project"] for row in store.run("select project from convo where lane = ?", (ctx.lane,))]
        self.assertTrue(projects)
        self.assertNotIn("", projects)


class DailySnapshotKey(unittest.TestCase):
    def test_key_has_no_host_suffix(self):
        keys = []
        state = SimpleNamespace(frozen=lambda key, compute: (keys.append(key), compute())[1])
        ctx = lambda thread, agent_type: SimpleNamespace(state=state, thread=thread, agent_type=agent_type, project="dir:p", cwd="/p")
        today = time.strftime("%Y-%m-%d")
        _daily(ctx("main", ""), "skills", lambda: [])
        _daily(ctx("sub", "zed"), "skills", lambda: [])
        self.assertEqual(keys, [f"skills-day:dir:p:{today}", f"skills:zed-day:dir:p:{today}"])


if __name__ == "__main__":
    unittest.main()
