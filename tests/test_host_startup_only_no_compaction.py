"""With "layers": "startup" compaction does not run (decision 0003), so almnc must not answer for the host with the
compaction trigger's "prompt is too long" refusal; a full-pipeline request still gets it."""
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


class StartupOnlyHasNoCompactionTrigger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg = copy.deepcopy(config.load())
        cfg["compaction"]["enabled"], cfg["compaction"]["working_tokens"] = True, 50  # a small room, so a short body crosses it
        layers, memory, store = proxy.build_layers(cfg)
        cls.worker = Worker(Pipeline(cfg, state=memory.state, memory_store=store, layers=layers))

    def grow(self, session, **extra):
        first = {"role": "user", "content": "hello"}
        call = {"call": "rewrite", "headers": {"x-claude-code-session-id": session}, **extra}
        self.worker.handle({**call, "request_id": session + "-1", "body": body(first)})  # sets the lane's baseline
        grown = [first, {"role": "assistant", "content": "word " * 2000}, {"role": "user", "content": "go on"}]
        return self.worker.handle({**call, "request_id": session + "-2", "body": body(*grown)})

    def test_full_pipeline_still_refuses(self):
        r = self.grow("compact-full")
        self.assertEqual(r.get("reply", {}).get("status"), 400, r)

    def test_startup_only_never_refuses(self):
        r = self.grow("compact-startup", layers="startup")
        self.assertTrue(r["ok"], r)
        self.assertNotIn("reply", r)
        self.assertIn("body", r)


if __name__ == "__main__":
    unittest.main()
