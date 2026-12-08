"""Host pane identity, third review: recording an identity never changes the shared connection's busy timeout under
another thread, a failed recording reaches the error log, and an identity whose session is dropped never breaks the
recording of edits."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

BODY = json.dumps({"model": "claude-sonnet-4-5", "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}]})


import os as _os
_os.environ["ALMNC_DEFAULT_LAYERS"] = "1"  # layers are normally defined by almux; tests use the defaults

def edit(path):
    return [{"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "Edit",
                                               "input": {"file_path": path, "old_string": "a", "new_string": "b"}}]}]


class Watched:
    def __init__(self, db, lock):
        self.db, self.lock, self.unlocked = db, lock, []

    def execute(self, sql, *args):
        if "busy_timeout" in sql.lower() and not self.lock._is_owned():
            self.unlocked.append(sql)
        return self.db.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self.db, name)


class Third(unittest.TestCase):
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

    def test_remember_changes_busy_timeout_only_under_the_store_lock(self):
        from getalmnc import layers
        watched = Watched(self.store.db, self.store.lock)
        self.store.db = watched
        try:
            layers.remember(self.store, {"session": "s", "role": "builder", "feature": "fix", "attempt": 1})
        finally:
            self.store.db = watched.db
        self.assertEqual(watched.unlocked, [])

    def test_failed_identity_recording_reaches_the_error_log(self):
        from getalmnc import config, proxy, report
        from getalmnc.pipeline import Pipeline
        from getalmnc.worker import Worker
        cfg = config.load()
        layers_, memory, store = proxy.build_layers(cfg)
        other = sqlite3.connect(str(Path(self.home.name) / "almnc.db"), isolation_level=None)
        try:
            worker = Worker(Pipeline(cfg, state=memory.state, memory_store=store, layers=layers_))
            other.execute("begin immediate")
            out = worker.handle({"call": "rewrite", "request_id": "r", "headers": {"x-claude-code-session-id": "s"},
                                 "body": BODY, "identity": {"session": "s", "role": "builder", "feature": "fix"}})
        finally:
            if other.in_transaction:
                other.execute("rollback")
            other.close()
            store.close()
        self.assertEqual((out.get("ok"), out.get("body")), (True, BODY), out)
        log = report.Log(Path(self.home.name) / "logs" / "requests.jsonl")
        self.assertTrue(report.recent_errors(log, "1d"), "a failed identity recording left no error record")

    def test_surrogate_session_does_not_break_edit_recording(self):
        from getalmnc import layers
        from getalmnc.worker import identity
        ident = identity(json.loads('{"session": "\ud800", "role": "builder", "feature": "fix"}'))
        layers.record_lead_edits(self.store, "s", "proj", 1, edit("C:/r/a.py"), ident)
        self.assertEqual([r["path"] for r in self.store.run("select path from buildedits")], ["C:/r/a.py"])


if __name__ == "__main__":
    unittest.main()
