"""Host pane identity, second review: an identity the store cannot take never breaks a rewrite, and a feature verdict
without an attempt finds the pane's attempt for that feature, not every open attempt of the project."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

RUN = [{"command": "t", "exit": 1, "output": ""}]
BODY = json.dumps({"model": "claude-sonnet-4-5", "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}]})


import os as _os
_os.environ["ALMNC_DEFAULT_LAYERS"] = "1"  # layers are normally defined by almux; tests use the defaults

def edit(path):
    return [{"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "Edit",
                                               "input": {"file_path": path, "old_string": "a", "new_string": "b"}}]}]


class Inspect(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        os.environ["ALMNC_HOME"] = self.home.name
        os.environ.pop("ALMNC_ROLE", None)
        from getalmnc.memory import Memory
        from getalmnc.store import Store
        self.store = Store(Path(self.home.name) / "almnc.db")
        self.memory = Memory(self.store)

    def tearDown(self):
        self.store.close()
        self.home.cleanup()

    def rewrite(self, identity, hold=False):
        from getalmnc import config, proxy
        from getalmnc.pipeline import Pipeline
        from getalmnc.worker import Worker
        cfg = config.load()
        layers_, memory, store = proxy.build_layers(cfg)
        other = sqlite3.connect(str(Path(self.home.name) / "almnc.db"), isolation_level=None)
        try:
            worker = Worker(Pipeline(cfg, state=memory.state, memory_store=store, layers=layers_))
            if hold:
                other.execute("begin immediate")
            return worker.handle({"call": "rewrite", "request_id": "r", "headers": {"x-claude-code-session-id": "s"},
                                  "body": BODY, "identity": identity})
        finally:
            if hold:
                other.execute("rollback")
            other.close()
            store.close()

    def test_surrogate_in_identity_does_not_break_rewrite(self):
        out = self.rewrite(json.loads('{"session": "s", "role": "builder", "feature": "\ud800"}'))
        self.assertEqual((out.get("ok"), out.get("body")), (True, BODY), out)

    def test_identity_while_store_is_write_locked_does_not_break_rewrite(self):
        out = self.rewrite({"session": "s", "role": "builder", "feature": "fix", "attempt": 1}, hold=True)
        self.assertEqual((out.get("ok"), out.get("body")), (True, BODY), out)

    def test_feature_verdict_without_attempt_keys_on_the_feature(self):
        from getalmnc import layers
        layers.record_lead_edits(self.store, "child-s", "proj", 1, edit("C:/r/README.md"),
                                 {"session": "child-s", "lead": "lead-s", "feature": "fix"})
        layers.record_lead_edits(self.store, "other-s", "proj", 2, edit("C:/r/README.md"))
        mine = self.store.run("select id from attempts where feature = 'fix'")[0]["id"]
        layers.remember(self.store, {"session": "review-s", "lead": "lead-s", "feature": "fix", "role": "reviewer"})
        out = layers.verdict(self.memory, "review-s", "proj", "a" * 40, "FAIL", [], RUN, ["README.md"])
        self.assertEqual(out["attempts"], [mine])


if __name__ == "__main__":
    unittest.main()
