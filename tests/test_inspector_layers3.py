"""Third-run inspector regression tests for layers as data. Run: python -m unittest discover -s tests"""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


import os as _os
_os.environ["ALMNC_DEFAULT_LAYERS"] = "1"  # layers are normally defined by almux; tests use the defaults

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

    def test_second_connection_writes_never_break_write(self):
        import threading
        a, b = self.open(), self.open()
        self.ld.define(a, "notes", writable_by=["lead"])
        errs = []

        def go(s, tag):
            try:
                for i in range(25):
                    self.ld.write(s, "lead", "notes", title=f"{tag}{i}")
            except Exception as e:
                errs.append(e)
        ts = [threading.Thread(target=go, args=(s, n)) for s, n in ((a, "a"), (b, "b"))]
        [x.start() for x in ts]
        [x.join() for x in ts]
        self.assertEqual(errs, [])
        self.assertEqual(a.run("select count(*) n from records where layer = 'notes'")[0]["n"], 50)

    def test_concurrent_attempt_creation_never_shares_an_attempt_id(self):
        import threading
        a, b = self.open(), self.open()
        errs = []

        def go(s, tag):
            try:
                for i in range(20):
                    self.layers._attempt(s, f"{tag}{i}", f"{tag}{i}", 1, "p", time.time())
            except Exception as e:
                errs.append(e)
        ts = [threading.Thread(target=go, args=(s, n)) for s, n in ((a, "a"), (b, "b"))]
        [x.start() for x in ts]
        [x.join() for x in ts]
        self.assertEqual(errs, [])
        self.assertEqual(a.run("select count(distinct id) n from attempts")[0]["n"], a.run("select count(*) n from attempts")[0]["n"])
        self.assertEqual(a.run("select count(*) n from attempts")[0]["n"], 40)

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
