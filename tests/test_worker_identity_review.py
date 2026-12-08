"""Host pane identity, reviewed: a malformed identity never breaks a rewrite, a verdict keyed on feature and attempt
covers the lead pane's own edits and stays inside its own lead, and forgetting one pane keeps another pane's edits."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

RUN = [{"command": "t", "exit": 0, "output": ""}]
BODY = json.dumps({"model": "claude-sonnet-4-5", "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}]})


import os as _os
_os.environ["ALMNC_DEFAULT_LAYERS"] = "1"  # layers are normally defined by almux; tests use the defaults

def edit(path):
    return [{"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "Edit",
                                               "input": {"file_path": path, "old_string": "a", "new_string": "b"}}]}]


def ident(session, lead, feature="fix", attempt=1):
    return {"role": "builder", "session": session, "lead": lead, "feature": feature, "attempt": attempt}


class Review(unittest.TestCase):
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

    def rewrite(self, identity):
        from getalmnc import config, proxy
        from getalmnc.pipeline import Pipeline
        from getalmnc.worker import Worker
        cfg = config.load()
        layers_, memory, store = proxy.build_layers(cfg)
        try:
            worker = Worker(Pipeline(cfg, state=memory.state, memory_store=store, layers=layers_))
            return worker.handle({"call": "rewrite", "request_id": "r", "headers": {"x-claude-code-session-id": "s"},
                                  "body": BODY, "identity": identity})
        finally:
            store.close()

    def test_non_string_session_does_not_break_rewrite(self):
        out = self.rewrite({"session": 5, "role": "builder", "feature": "fix"})
        self.assertEqual((out.get("ok"), out.get("body")), (True, BODY), out)

    def test_huge_attempt_does_not_break_rewrite(self):
        out = self.rewrite({"session": "s", "feature": "fix", "attempt": 10 ** 20})
        self.assertEqual((out.get("ok"), out.get("body")), (True, BODY), out)

    def test_lead_pane_own_edits_pass_with_feature_verdict(self):
        from getalmnc import layers
        lead = ident("lead-s", "lead-s")
        layers.remember(self.store, lead)
        layers.record_lead_edits(self.store, "lead-s", "proj", 7, edit("C:/r/a.py"), lead)
        layers.record_lead_edits(self.store, "child-s", "proj", 8, edit("C:/r/b.py"), ident("child-s", "lead-s"))
        layers.verdict(self.memory, "lead-s", "proj", "a" * 40, "PASS", [], RUN, ["a.py", "b.py"])
        left = [dict(r) for r in self.store.run("select feature, session from attempts where status = 'open'")]
        self.assertEqual(left, [])

    def test_verdict_stays_inside_its_own_lead(self):
        from getalmnc import layers
        layers.remember(self.store, ident("lead-a", "lead-a"))
        layers.remember(self.store, ident("lead-b", "lead-b"))
        layers.record_lead_edits(self.store, "child-a", "pa", 1, edit("C:/pa/README.md"), ident("child-a", "lead-a"))
        layers.record_lead_edits(self.store, "child-b", "pb", 2, edit("C:/pb/README.md"), ident("child-b", "lead-b"))
        layers.verdict(self.memory, "lead-a", "pa", "a" * 40, "PASS", [], RUN, ["README.md"])
        other = self.store.run("select status from attempts where session = 'lead-b'")
        self.assertEqual([r["status"] for r in other], ["open"])

    def test_forget_one_child_pane_keeps_the_other_panes_edits(self):
        from getalmnc import layers
        layers.record_lead_edits(self.store, "child-a", "proj", 10, edit("C:/r/a.py"), ident("child-a", "lead-s"))
        layers.record_lead_edits(self.store, "child-b", "proj", 11, edit("C:/r/b.py"), ident("child-b", "lead-s"))
        layers.forget(self.store, 10)
        paths = sorted(r["path"] for r in self.store.run("select path from buildedits"))
        self.assertEqual(paths, ["C:/r/b.py"])


if __name__ == "__main__":
    unittest.main()
