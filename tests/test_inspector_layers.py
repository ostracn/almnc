"""Inspector regression tests for layers as data. Run: python -m unittest discover -s tests"""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

OLD = """
create table attempt (
    id integer primary key, feature text not null, session text not null default '', lead integer not null default 0,
    project text not null default '', branch text not null default '', status text not null default 'open',
    strikes integer not null default 0, started real not null, updated real not null, agent_type text not null default '',
    told integer not null default 0, try integer not null default 0
);
create table buildconvo (
    id integer primary key, lane text unique not null, session text not null default '', project text not null default '',
    title text not null default '', lead integer not null default 0, agent_type text not null default '',
    attempt integer not null, started real not null, updated real not null, turns integer not null default 0
);
create table buildnode (
    id integer primary key autoincrement, convo integer not null, project text not null default '', seq integer not null,
    ts real not null, title text not null default '', text text not null default '', mark text not null default ''
);
create table builddetail (node integer primary key, text text not null, search text not null);
create table buildedit (
    id integer primary key, attempt integer not null, node integer not null default 0, path text not null,
    tool text not null default '', ts real not null, lead integer not null default 0
);
create table workedit (
    id integer primary key, attempt integer not null, convo integer not null default 0, node integer not null default 0,
    path text not null, tool text not null default '', ts real not null
);
create table review (
    id integer primary key, attempt integer not null, verdict text not null, sha text not null default '',
    findings text not null default '', ts real not null, lessoned integer not null default 0
);
create table reviewrun (
    id integer primary key, review integer not null, command text not null, exit integer not null, output text not null default ''
);
create table moved (old integer primary key, new integer not null);
"""
EVIDENCE = {"verdict": "PASS", "sha": "a" * 40, "runs": [], "commits": [], "tests_added": []}


import os as _os
_os.environ["ALMNC_DEFAULT_LAYERS"] = "1"  # layers are normally defined by almux; tests use the defaults

class InspectorLayers(unittest.TestCase):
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
        os.environ.pop("ALMNC_ROLE", None)
        self.home.cleanup()

    def n(self, sql):
        return self.store.run(sql)[0]["n"]

    def test_scrub_still_checkpoints_the_wal(self):
        seen = []
        real = self.store.run

        def spy(sql, args=()):
            seen.append(sql)
            return real(sql, args)

        self.store.run = spy
        try:
            self.memory._scrub()
        finally:
            self.store.run = real
        self.assertIn("pragma wal_checkpoint(TRUNCATE)", seen)
        self.assertIn("insert into records_fts(records_fts) values ('optimize')", seen)

    def test_review_record_without_attempt_is_rejected(self):
        with self.assertRaises(self.ld.LayerError):
            self.ld.write(self.store, "reviewer", "review", attempt=0, payload=dict(EVIDENCE))

    def test_run_output_is_capped_in_the_record_payload(self):
        payload = dict(EVIDENCE, runs=[{"command": "pytest", "exit": 1, "output": "x" * 500000}])
        rid = self.ld.write(self.store, "reviewer", "review", attempt=1, payload=payload)
        stored = json.loads(self.store.run("select payload from records where id = ?", (rid,))[0]["payload"])
        self.assertLessEqual(len(stored["runs"][0]["output"]), 4000)

    def test_old_tables_that_reappear_are_migrated_again(self):
        for i in (1, 2):
            self.store.db.executescript(OLD)
            self.store.run("insert into attempt (id, feature, session, started, updated) values (7, 'f', 's', 1, 1)")
            self.store.run("insert into review (id, attempt, verdict, sha, findings, ts) values (1, 7, 'FAIL', ?, 'bad', 1)", (str(i),))
            self.layers.setup(self.store)
        self.assertEqual(self.n("select count(*) n from records where layer = 'review'"), 2)
        self.assertEqual(self.n("select count(*) n from sqlite_master where name = 'attempt'"), 0)

    def test_replayed_exchange_request_adds_no_rows(self):
        ident = {"session": "c", "lead": "l", "feature": "f", "attempt": 1, "request_id": "req-9"}
        rec = {"title": "t", "text": "body text", "mark": "m1"}
        texts = {"detail": "d", "search": "s", "raw": []}
        for _ in range(3):
            self.layers.record(self.memory, "lane-1", "c", "p", "ctitle", 0, "builder", [(0, rec, texts, [])], ident)
        self.assertEqual(self.n("select count(*) n from buildnodes"), 1)
        self.assertEqual(self.n("select count(*) n from attempts"), 1)

    def test_forgetting_a_lead_leaves_no_search_rows_for_its_build_work(self):
        done = {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}
        self.memory.index("lane-main", "s1", "proj", [{"role": "user", "content": "plan zebrafish"}], done)
        lead = self.memory.convo_of("lane-main")["id"]
        self.memory.index("lane-sub", "s1", "proj", [{"role": "user", "content": "build quokkaword"}], done, parent=lead,
                          agent_type="builder")
        self.assertEqual(self.n("select count(*) n from records_fts"), 1)
        self.memory.forget(convo_id=lead, force=True)
        self.assertEqual(self.n("select count(*) n from records where layer = 'build'"), 0)
        self.assertEqual(self.n("select count(*) n from records_fts"), 0)

    def test_crash_while_promoting_an_attempt_rolls_back_and_retries(self):
        done = {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}
        self.memory.index("lane-main", "s1", "proj", [{"role": "user", "content": "plan zebrafish"}], done)
        lead = self.memory.convo_of("lane-main")["id"]
        self.memory.index("lane-sub", "s1", "proj", [{"role": "user", "content": "build quokkaword"}], done, parent=lead,
                          agent_type="builder")
        real = self.memory._store_leaf

        def boom(*a, **k):
            raise RuntimeError("crash")

        self.memory._store_leaf = boom
        try:
            with self.assertRaises(RuntimeError):
                self.layers.verdict(self.memory, "s1", "proj", "b" * 40, "PASS", [], [], [])
        finally:
            self.memory._store_leaf = real
        self.assertEqual(self.n("select count(*) n from buildnodes"), 1)
        self.assertEqual(self.n("select count(*) n from records where layer = 'review'"), 0)
        out = self.layers.verdict(self.memory, "s1", "proj", "b" * 40, "PASS", [], [], [])
        self.assertEqual(out["promoted"], 1)
        self.assertEqual(self.n("select count(*) n from records where layer = 'review'"), 1)


if __name__ == "__main__":
    unittest.main()
