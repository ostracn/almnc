"""Protocol 2 hints: a host's measured context_tokens and cold verdict replace almnc's own for that request, and
"layers": "compaction" runs only the compaction layer and trigger. Without hints nothing changes."""
import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401  (sets ALMNC_HOME for this process)

from getalmnc import config, proxy  # noqa: E402
from getalmnc.pipeline import Pipeline  # noqa: E402
from getalmnc.worker import Worker  # noqa: E402

TOOLS = [{"name": "Read", "description": "d", "input_schema": {"type": "object"}}]


def body(*messages):
    return json.dumps({"model": "claude-sonnet-4-5", "max_tokens": 8, "system": "Primary working directory: /w",
                       "tools": TOOLS, "messages": list(messages)})


FIRST = {"role": "user", "content": "hello"}
GROWN = [FIRST, {"role": "assistant", "content": "word " * 2000}, {"role": "user", "content": "go on"}]


class Hints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg = copy.deepcopy(config.load())
        cfg["compaction"]["enabled"], cfg["compaction"]["working_tokens"] = True, 1000
        layers, memory, store = proxy.build_layers(cfg)
        cls.pipeline = Pipeline(cfg, state=memory.state, memory_store=store, layers=layers)
        cls.worker = Worker(cls.pipeline)

    def call(self, session, n, messages, **extra):
        return self.worker.handle({"call": "rewrite", "headers": {"x-claude-code-session-id": session},
                                   "request_id": f"{session}-{n}", "body": body(*messages), **extra})

    def test_hello_advertises_hints(self):
        r = self.worker.handle({"call": "hello"})
        self.assertEqual(r["protocol"], 2)
        self.assertIn("hints", r["capabilities"])

    def test_measured_tokens_trigger_the_refusal_on_a_small_body(self):
        self.call("h-big", 1, [FIRST], context_tokens=500)
        r = self.call("h-big", 2, [FIRST, {"role": "assistant", "content": "ok"}, {"role": "user", "content": "more"}],
                      context_tokens=5000)
        self.assertEqual(r["reply"]["status"], 400, r)
        self.assertIn("5000 tokens", json.loads(r["reply"]["body"])["error"]["message"])

    def test_measured_tokens_hold_back_the_refusal_on_a_large_body(self):
        self.call("h-small", 1, [FIRST], context_tokens=500)
        r = self.call("h-small", 2, GROWN, context_tokens=600)
        self.assertNotIn("reply", r)
        self.assertIn("body", r)

    def test_without_hints_almnc_estimates_as_before(self):
        self.call("h-none", 1, [FIRST])
        self.assertEqual(self.call("h-none", 2, GROWN)["reply"]["status"], 400)

    def test_bad_hints_are_ignored(self):
        self.call("h-bad", 1, [FIRST], context_tokens="9" * 9, cold="yes")
        self.assertEqual(self.call("h-bad", 2, GROWN, context_tokens=True)["reply"]["status"], 400)

    def test_cold_hint_replaces_the_own_verdict(self):
        headers = {"x-claude-code-session-id": "h-cold"}
        ctx = self.pipeline.decide(body(FIRST).encode(), headers, "messages", cold=True)[0]
        self.assertTrue(ctx.cold)
        ctx = self.pipeline.decide(body(FIRST).encode(), headers, "messages", cold=False)[0]
        self.assertFalse(ctx.cold)

    def test_compaction_layers_only_still_refuse(self):
        self.call("h-only", 1, [FIRST], layers="compaction", context_tokens=10)
        r = self.call("h-only", 2, GROWN, layers="compaction", context_tokens=5000)
        self.assertEqual(r["reply"]["status"], 400, r)

    def test_compaction_layers_only_run_the_compaction_layer(self):
        ran = []
        for layer in self.pipeline.layers:
            if hasattr(layer, "transform"):
                original = layer.transform
                layer.transform = (lambda o, name: lambda b, c: (ran.append(name), o(b, c))[1])(original, type(layer).__name__)
        try:
            self.call("h-layers", 1, [FIRST], layers="compaction")
        finally:
            for layer in self.pipeline.layers:
                layer.__dict__.pop("transform", None)
        self.assertEqual(ran, ["ProjectLayer", "CompactLayer"])


if __name__ == "__main__":
    unittest.main()
