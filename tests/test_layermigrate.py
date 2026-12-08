"""Migration of the 0.3 build, review and work tables into records. Run: python -m unittest discover -s tests"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


class Migrate(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        os.environ["ALMNC_HOME"] = self.home.name
        from getalmnc import layerdata, layers
        from getalmnc.memory import Memory
        from getalmnc.store import Store
        self.ld = layerdata
        self.store = Store(Path(self.home.name) / "almnc.db")
        Memory(self.store)
        s = self.store
        s.db.executescript(layers.SCHEMA)  # the 0.3 tables
        s.run("insert into attempt (id, feature, session, lead, project, status, strikes, started, updated, agent_type, told, try) "
              "values (1,'feat a','S1',5,'p','open',1,10,11,'builder',0,2), (2,'feat b','S1',5,'p','passed',0,12,13,'builder',1,1)")
        s.run("insert into buildconvo (id, lane, session, project, title, lead, agent_type, attempt, started, updated, turns) "
              "values (1,'lane1','S1','p','t',5,'builder',1,10,11,2)")
        for i, txt in ((1000000001, "alpha text"), (1000000002, "beta text")):
            s.run("insert into buildnode (id, convo, project, seq, ts, title, text, mark) values (?,1,'p',?,20,'title '||?,?, 'm')",
                  (i, i % 10, i, txt))
            s.run("insert into buildnode_fts (rowid, title, text) values (?,?,?)", (i, "title", txt))
            s.run("insert into builddetail (node, text, search) values (?,?,?)", (i, "detail " + txt, "search " + txt))
        s.run("insert into buildedit (id, attempt, node, path, tool, ts, lead) values (1,1,1000000001,'a.py','Edit',21,5)")
        s.run("insert into workedit (id, attempt, convo, node, path, tool, ts) values (1,2,9,77,'b.py','Write',22)")
        s.run("insert into review (id, attempt, verdict, sha, findings, ts) values (1,2,'PASS','abc','ok',23), (2,1,'FAIL','def','bad',24)")
        s.run("insert into reviewrun (review, command, exit, output) values (1,'pytest',0,'ok'), (2,'pytest',1,'boom'), (2,'ruff',0,'')")
        s.run("insert into moved (old, new) values (1000000009, 77)")

    def tearDown(self):
        self.store.close()
        self.home.cleanup()

    def test_counts_content_and_old_tables_dropped(self):
        got = self.ld.migrate_old(self.store)
        self.assertEqual(got, {"attempt": 2, "exchange": 2, "build_edit": 1, "work_edit": 1, "review": 2, "run": 3, "ref": 1})
        self.assertTrue(os.path.exists(str(self.store.path) + ".pre-0.4.0"))
        for t in self.ld.OLD_TABLES:
            self.assertFalse(self.ld._has(self.store, t), t)
        r = self.ld.read(self.store, "builder", 1000000001)
        self.assertEqual((r["body"], r["layer"], r["feature"], r["attempt"]), ("alpha text", "build", "feat a", 1))
        self.assertIn("detail alpha text", r["payload"])
        self.assertEqual(self.ld.search(self.store, "builder", "beta")[0]["id"], 1000000002)
        att = self.store.run("select status, strikes from records where json_extract(payload,'$.kind')='attempt' and attempt = 1")[0]
        self.assertEqual((att["status"], att["strikes"]), ("open", 1))

    def test_old_id_resolves_to_work_ref(self):
        self.ld.migrate_old(self.store)
        got = self.ld.read(self.store, "reviewer", 1000000009)
        self.assertEqual((got["layer"], got["promoted_from"]), ("work", 1000000009))

    def test_runs_kept_in_review_payload(self):
        self.ld.migrate_old(self.store)
        import json
        p = json.loads(self.store.run("select payload from records where layer='review' and title='FAIL'")[0]["payload"])
        self.assertEqual([x["command"] for x in p["runs"]], ["pytest", "ruff"])
        self.assertEqual(p["runs"][0]["output"], "boom")

    def test_second_run_is_a_noop(self):
        self.ld.migrate_old(self.store)
        before = self.store.run("select count(*) n from records")[0]["n"]
        self.assertEqual(self.ld.migrate_old(self.store), {})
        self.assertEqual(self.store.run("select count(*) n from records")[0]["n"], before)

    def test_count_mismatch_rolls_back_and_keeps_old_tables(self):
        self.ld.setup(self.store)
        self.store.run("create trigger skip_edit before insert on records when new.title = 'a.py' begin select raise(ignore); end")
        with self.assertRaises(self.ld.LayerError):
            self.ld.migrate_old(self.store)
        self.assertEqual(self.store.run("select count(*) n from records")[0]["n"], 0)
        self.assertEqual(self.store.run("select count(*) n from attempt")[0]["n"], 2)
        self.assertFalse(self.store.run("select 1 from meta where key = 'layers_migrated'"))

    def test_fresh_database_without_old_tables(self):
        for t in self.ld.OLD_TABLES:
            self.store.run(f"drop table if exists {t}")
        self.assertEqual(self.ld.migrate_old(self.store), {})


if __name__ == "__main__":
    unittest.main()
