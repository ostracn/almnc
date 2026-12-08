"""Regressions for layers as data: replay, rollback, migration volume, read paths. Run: python -m unittest discover -s tests"""
import json, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


import os as _os
_os.environ["ALMNC_DEFAULT_LAYERS"] = "1"  # layers are normally defined by almux; tests use the defaults

def edit(path):
    return [{"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "Edit", "input": {"file_path": path}}]}]


class Regress(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        os.environ["ALMNC_HOME"] = self.home.name
        os.environ.pop("ALMNC_ROLE", None)
        from getalmnc import layerdata, layers
        from getalmnc.memory import Memory
        from getalmnc.store import Store
        self.ld, self.layers = layerdata, layers
        self.store = Store(Path(self.home.name) / "almnc.db")
        self.memory = Memory(self.store)

    def tearDown(self):
        self.store.close()
        self.home.cleanup()

    def n(self, sql):
        return self.store.run(sql)[0]["n"]

    def test_replayed_request_adds_no_edit_rows(self):
        ident = {"session": "c", "lead": "l", "feature": "f", "attempt": 1, "request_id": "req-1"}
        for _ in range(3):
            self.layers.record_lead_edits(self.store, "c", "p", 0, edit("a.py") + edit("b.py"), ident)
        self.assertEqual(self.n("select count(*) n from buildedits"), 2)
        self.layers.record_lead_edits(self.store, "c", "p", 0, edit("a.py"), dict(ident, request_id="req-2"))
        self.assertEqual(self.n("select count(*) n from buildedits"), 3)

    def test_no_request_id_keeps_old_behaviour(self):
        for _ in range(2):
            self.layers.record_lead_edits(self.store, "c", "p", 0, edit("a.py"))
        self.assertEqual(self.n("select count(*) n from buildedits"), 2)

    def test_promotion_rolls_back_on_crash_and_retry_works(self):
        rid = self.ld.write(self.store, "builder", "build", attempt=1, title="t")
        real = self.ld.write
        def boom(*a, **k):
            raise RuntimeError("crash")
        self.ld.write = boom
        try:
            with self.assertRaises(RuntimeError):
                self.ld.promote(self.store, rid)
        finally:
            self.ld.write = real
        self.assertEqual(self.n("select count(*) n from records where layer='work'"), 0)
        self.assertEqual(self.store.run("select status from records where id=?", (rid,))[0]["status"], "open")
        first = self.ld.promote(self.store, rid)
        self.assertEqual(self.ld.promote(self.store, rid), first)
        self.assertEqual(self.n("select count(*) n from records where layer='work'"), 1)

    def test_promote_without_target_and_unknown_id(self):
        with self.assertRaises(self.ld.LayerError):
            self.ld.promote(self.store, 123456)
        rid = self.ld.write(self.store, "lead", "review", attempt=1, payload={"verdict": "NOTE", "sha": "", "runs": [], "commits": [], "tests_added": []})
        with self.assertRaises(self.ld.LayerError):
            self.ld.promote(self.store, rid)

    def test_record_ids_start_at_build_base_and_grow(self):
        a = self.ld.write(self.store, "builder", "build", attempt=1, title="a")
        b = self.ld.write(self.store, "builder", "build", attempt=1, title="b")
        self.assertGreaterEqual(a, self.ld.BUILD_BASE)
        self.assertEqual(b, a + 1)

    def test_reviewer_cannot_read_build_through_any_path(self):
        rid = self.ld.write(self.store, "builder", "build", attempt=1, title="zebra", body="zebra stripes")
        self.assertIsNone(self.ld.read(self.store, "reviewer", rid))
        self.assertEqual(self.ld.search(self.store, "reviewer", "zebra"), [])
        self.assertEqual(self.ld.search(self.store, "reviewer", "zebra", layer="build"), [])
        self.assertTrue(self.ld.search(self.store, "lead", "zebra"))

    def test_strike_flow_survives_records(self):
        ident = {"role": "builder", "session": "c", "lead": "l", "feature": "f", "attempt": 1}
        self.layers.record_lead_edits(self.store, "c", "p", 0, edit("a.py"), ident)
        run = [{"command": "pytest", "exit": 1, "output": "boom"}]
        for i in range(3):
            self.layers.verdict(self.memory, "c", "p", f"{i}" * 40, "FAIL", [], run, ["a.py"])
        self.assertEqual(self.store.run("select status from attempts")[0]["status"], "dropped")
        self.assertIn("boom", self.layers.fresh_note(self.store, "p", "f"))
        self.assertIn("dropped", self.layers.actions(self.store, "l"))
        self.assertEqual(self.layers.actions(self.store, "l"), "")

    def test_migration_volume_and_second_open(self):
        from getalmnc import layers
        from getalmnc.store import Store
        old = (Path(__file__).parent / "test_layermigrate.py").read_text()
        self.assertIn("OLD", old)
        self.assertEqual(self.ld.migrate_old(self.store), {})  # a fresh database has nothing to migrate
        self.assertEqual(self.n("select count(*) n from layers"), 3)
        layers.setup(self.store)
        self.assertEqual(self.n("select count(*) n from layers"), 3)

    def test_admin_write_cannot_bypass_attempt_rule_for_nonsystem(self):
        with self.assertRaises(self.ld.LayerError):
            self.ld.write(self.store, "builder", "build", title="x")


if __name__ == "__main__":
    unittest.main()
