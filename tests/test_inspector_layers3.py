"""Third-run inspector regression tests for layers as data. Run: python -m unittest discover -s tests"""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


class InspectorLayers3(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        os.environ["ALMNC_HOME"] = self.home.name
        os.environ.pop("ALMNC_ROLE", None)
        from getalmnc import layerdata, layers
        from getalmnc.store import Store
        self.ld, self.layers, self.Store = layerdata, layers, Store
        self.path = Path(self.home.name) / "almnc.db"
        self.stores = []

    def tearDown(self):
        for s in self.stores:
            s.close()
        self.home.cleanup()

    def open(self, hook_on=None):
        outer = self

        class Racy(self.Store):
            hook = None

            def run(self, sql, args=()):
                out = super().run(sql, args)
                if hook_on and hook_on in sql and self.hook:
                    fire, self.hook = self.hook, None
                    fire()
                return out

        from getalmnc.memory import Memory
        store = Racy(self.path)
        Memory(store)
        self.stores.append(store)
        return store

    def test_second_connection_writing_between_id_pick_and_insert_does_not_break_write(self):
        a, b = self.open("coalesce(max(id), 0) n from records"), self.open()
        self.ld.define(a, "notes", writable_by=["lead"])
        a.hook = lambda: self.ld.write(b, "lead", "notes", title="other process")
        first = self.ld.write(a, "lead", "notes", title="mine")
        ids = [r["id"] for r in a.run("select id from records where layer = 'notes'")]
        self.assertEqual(len(ids), 2)
        self.assertIn(first, ids)

    def test_concurrent_attempt_creation_never_shares_an_attempt_id(self):
        s = self.open("coalesce(max(id), 0) + 1 n from attempts")
        s.hook = lambda: self.layers._attempt(s, "feature two", "s2", 1, "p", time.time())
        self.layers._attempt(s, "feature one", "s1", 1, "p", time.time())
        self.assertEqual(s.run("select count(distinct id) n from attempts")[0]["n"], s.run("select count(*) n from attempts")[0]["n"])

    def test_unreadable_matches_do_not_hide_readable_ones_from_search(self):
        s = self.open()
        self.layers.setup(s)
        self.ld.define(s, "secret", readable_by=["lead"], writable_by=["lead"])
        self.ld.define(s, "open", readable_by="*", writable_by=["lead"])
        for i in range(8):
            self.ld.write(s, "lead", "secret", title="needle", body="needle needle needle")
        self.ld.write(s, "lead", "open", title="notes", body="a long note that mentions the needle once among many other words " * 3)
        hits = self.ld.search(s, "reviewer", "needle", limit=1)
        self.assertEqual([h["layer"] for h in hits], ["open"])


if __name__ == "__main__":
    unittest.main()
