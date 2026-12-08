"""Layers as data: layers table, records, sharing, promotion, request_id dedupe, role checks.
Run: python -m unittest discover -s tests"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


import os as _os
_os.environ["ALMNC_DEFAULT_LAYERS"] = "1"  # layers are normally defined by almux; tests use the defaults

class LayerData(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        os.environ["ALMNC_HOME"] = self.home.name
        from getalmnc import layerdata
        from getalmnc.memory import Memory
        from getalmnc.store import Store
        self.ld = layerdata
        self.store = Store(Path(self.home.name) / "almnc.db")
        Memory(self.store)
        layerdata.setup(self.store)

    def tearDown(self):
        self.store.close()
        self.home.cleanup()

    def build(self, **kw):
        a = dict(session="s", lead_session="l", feature="f", attempt=1, project="p", title="t", body="hello world")
        a.update(kw)
        return self.ld.write(self.store, "builder", "build", **a)

    def test_builtin_layers_seeded_and_setup_idempotent(self):
        self.ld.setup(self.store)
        self.assertEqual([x["name"] for x in self.ld.listing(self.store)], ["build", "review", "work"])

    def test_invariant_1_request_id_dedupes(self):
        a, b = self.build(request_id="r1"), self.build(request_id="r1")
        self.assertEqual(a, b)
        self.assertEqual(self.store.run("select count(*) n from records")[0]["n"], 1)

    def test_invariant_2_promotion_once(self):
        rid = self.build()
        first = self.ld.promote(self.store, rid)
        self.assertEqual(self.ld.promote(self.store, rid), first)
        self.assertEqual(self.store.run("select count(*) n from records where layer='work'")[0]["n"], 1)
        self.assertEqual(self.store.run("select status from records where id=?", (rid,))[0]["status"], "passed")

    def test_invariant_3_attempt_required(self):
        with self.assertRaises(self.ld.LayerError):
            self.build(attempt=0)

    def test_invariant_4_reads_filtered_by_role(self):
        rid = self.build(body="secretword")
        self.assertIsNone(self.ld.read(self.store, "reviewer", rid))
        self.assertEqual(self.ld.search(self.store, "reviewer", "secretword"), [])
        self.assertEqual(len(self.ld.search(self.store, "builder", "secretword")), 1)

    def test_invariant_5_write_permission(self):
        with self.assertRaises(self.ld.LayerError):
            self.ld.write(self.store, "reviewer", "build", attempt=1, title="x")
        with self.assertRaises(self.ld.LayerError):
            self.ld.write(self.store, "builder", "work", attempt=1, title="x")
        with self.assertRaises(self.ld.LayerError):
            self.ld.write(self.store, "builder", "review", attempt=1, payload={})

    def test_review_needs_evidence(self):
        ev = {"verdict": "PASS", "sha": "a" * 40, "runs": [], "commits": ["a" * 40], "tests_added": ["t"]}
        self.assertTrue(self.ld.write(self.store, "reviewer", "review", attempt=1, payload=ev))
        del ev["tests_added"]
        with self.assertRaises(self.ld.LayerError):
            self.ld.write(self.store, "reviewer", "review", attempt=1, payload=ev)

    def test_invariant_6_names_whitelisted(self):
        for bad in ("Build", "a b", "x;drop", "", "a" * 33):
            with self.assertRaises(self.ld.LayerError):
                self.ld.define(self.store, bad)
        with self.assertRaises(self.ld.LayerError):
            self.ld.search(self.store, "builder", "x", layer="build'--")

    def test_define_new_layer_shared_with_per_role_write(self):
        self.ld.define(self.store, "notes", readable_by="*", writable_by=["lead"])
        self.assertTrue(self.ld.write(self.store, "lead", "notes", title="note"))
        with self.assertRaises(self.ld.LayerError):
            self.ld.write(self.store, "builder", "notes", title="note")
        self.assertEqual(len(self.ld.search(self.store, "builder", "note", layer="notes")), 1)
        with self.assertRaises(self.ld.LayerError):
            self.ld.define(self.store, "notes", readable_by=["lead"])

    def test_invariant_10_old_id_resolves_to_work_record(self):
        rid = self.build(body="findme")
        new = self.ld.promote(self.store, rid)
        got = self.ld.read(self.store, "reviewer", rid)
        self.assertEqual(got["id"], new)
        self.assertEqual(got["layer"], "work")

    def test_invariant_8_body_capped(self):
        rid = self.build(body="x" * 50000)
        self.assertEqual(len(self.store.run("select body from records where id=?", (rid,))[0]["body"]), 30000)


if __name__ == "__main__":
    unittest.main()
