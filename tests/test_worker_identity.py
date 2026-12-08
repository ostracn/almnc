"""A host pane's identity: a child pane's edits link to the lead's feature and attempt, a verdict from a session with
an identity keys on feature and attempt, and a rewrite without identity behaves as before."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

RUN = [{"command": "t", "exit": 1, "output": ""}]


import os as _os
_os.environ["ALMNC_DEFAULT_LAYERS"] = "1"  # layers are normally defined by almux; tests use the defaults

def edit(path):
    return [{"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "Edit",
                                               "input": {"file_path": path, "old_string": "a", "new_string": "b"}}]}]


class Identity(unittest.TestCase):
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

    def ident(self, session, role, attempt=1, feature="login-pool"):
        return {"role": role, "session": session, "lead": "lead-s", "feature": feature, "attempt": attempt}

    def test_child_pane_edits_link_to_lead_feature_and_attempt(self):
        from getalmnc import layers
        layers.record_lead_edits(self.store, "child-s", "proj", 0, edit("C:/r/a.py"), self.ident("child-s", "builder", 2))
        row = dict(self.store.run("select feature, session, try from attempts")[0])
        self.assertEqual(row, {"feature": "login-pool", "session": "lead-s", "try": 2})

    def test_lead_pane_and_no_identity_keep_lead_edits(self):
        from getalmnc import layers
        layers.record_lead_edits(self.store, "lead-s", "proj", 0, edit("C:/r/a.py"), self.ident("lead-s", "lead"))
        layers.record_lead_edits(self.store, "other", "proj", 0, edit("C:/r/b.py"))
        self.assertEqual([r["feature"] for r in self.store.run("select feature from attempts")], ["lead edits", "lead edits"])

    def test_verdict_keys_on_feature_and_attempt(self):
        from getalmnc import layers
        layers.record_lead_edits(self.store, "child-s", "proj", 0, edit("C:/r/a.py"), self.ident("child-s", "builder", 1))
        layers.record_lead_edits(self.store, "child-t", "proj", 0, edit("C:/r/a.py"), self.ident("child-t", "builder", 2))
        layers.remember(self.store, self.ident("review-s", "reviewer", 2))
        out = layers.verdict(self.memory, "review-s", "proj", "a" * 40, "FAIL", [], RUN, ["a.py"])
        hit = self.store.run("select try from attempts where id = ?", (out["attempts"][0],))[0]["try"]
        self.assertEqual((len(out["attempts"]), hit), (1, 2))

    def test_worker_records_identity_and_ignores_bad_shapes(self):
        from getalmnc import config, proxy
        from getalmnc.pipeline import Pipeline
        from getalmnc.worker import Worker, identity
        self.assertIsNone(identity(None))
        self.assertIsNone(identity({"role": "x"}))
        self.assertEqual(identity({"session": "s", "attempt": "2", "feature": 5}), {"session": "s"})
        cfg = config.load()
        layers_, memory, store = proxy.build_layers(cfg)
        worker = Worker(Pipeline(cfg, state=memory.state, memory_store=store, layers=layers_))
        body = json.dumps({"model": "claude-sonnet-4-5", "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}]})
        plain = worker.handle({"call": "rewrite", "request_id": "a", "headers": {"x-claude-code-session-id": "s"}, "body": body})
        with_id = worker.handle({"call": "rewrite", "request_id": "b", "headers": {"x-claude-code-session-id": "s"}, "body": body,
                                 "identity": {**self.ident("s", "builder"), "config_home": "C:/h"}})
        self.assertEqual(plain["body"], with_id["body"])
        self.assertNotIn("identity", worker.open["a"][0].stats)
        self.assertEqual(worker.open["b"][0].stats["identity"]["feature"], "login-pool")
        self.assertEqual(store.run("select feature, try from identity where session = 's'")[0]["try"], 1)
        store.close()


if __name__ == "__main__":
    unittest.main()
