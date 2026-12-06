"""A host may ask for the startup listings only, with its own settings for them (decision 0003)."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401  (sets ALMNC_HOME for this process)

from getalmnc import config, proxy  # noqa: E402
from getalmnc.pipeline import STARTUP_LAYERS, Pipeline  # noqa: E402
from getalmnc.worker import Worker  # noqa: E402

BODY = {"model": "claude-sonnet-4-5", "max_tokens": 8, "system": "Primary working directory: /w",
        "tools": [{"name": "Read", "description": "d", "input_schema": {"type": "object"}}],
        "messages": [{"role": "user", "content": "hello"}]}


class HostStartupOnly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg = config.load()
        layers, memory, store = proxy.build_layers(cfg)
        cls.worker = Worker(Pipeline(cfg, state=memory.state, memory_store=store, layers=layers))

    def run_layers(self, n, **extra):
        ran, seen = [], {}
        originals = {}
        for layer in self.worker.pipeline.layers:
            originals[layer] = layer.transform
            def spy(body, ctx, layer=layer):
                ran.append(type(layer).__name__)
                seen["cfg"] = ctx.cfg
                return originals[layer](body, ctx)
            layer.transform = spy
        try:
            r = self.worker.handle({"call": "rewrite", "request_id": f"r{n}", "headers": {"x-claude-code-session-id": f"s{n}"},
                                    "body": json.dumps(BODY), "profile": "work", "role": "builder", **extra})
        finally:
            for layer, fn in originals.items():
                layer.transform = fn
        self.assertTrue(r["ok"], r)
        return ran, seen.get("cfg")

    def test_startup_only_runs_the_startup_layers_in_order(self):
        ran, _ = self.run_layers(1, layers="startup")
        self.assertEqual(ran, [n for n in STARTUP_LAYERS if n in ran])
        self.assertEqual(set(ran), set(STARTUP_LAYERS) & {type(l).__name__ for l in self.worker.pipeline.layers})
        self.assertNotIn("MemoryLayer", ran)

    def test_without_the_mode_every_layer_runs(self):
        ran, _ = self.run_layers(2)
        self.assertIn("MemoryLayer", ran)
        self.assertIn("StripLayer", ran)

    def test_host_settings_apply_to_this_request_only(self):
        _, cfg = self.run_layers(3, layers="startup", settings={"skills": {"stub_chars": 7}, "memory": {"keep_days": 1}})
        self.assertEqual(cfg["skills"]["stub_chars"], 7)
        self.assertIn("max_full", cfg["skills"])  # the rest of almnc's skills settings stay
        self.assertEqual(cfg["memory"], self.worker.pipeline.cfg["memory"])  # only startup, skills and tools are a host's
        self.assertNotEqual(self.worker.pipeline.cfg["skills"]["stub_chars"], 7)


if __name__ == "__main__":
    unittest.main()
