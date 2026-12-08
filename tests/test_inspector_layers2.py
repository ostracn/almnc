"""Second-run inspector regression tests for layers as data. Run: python -m unittest discover -s tests"""

import json
import os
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

class InspectorLayers2(unittest.TestCase):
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
        os.environ.pop("ALMNC_ADMIN_TOKEN", None)
        self.home.cleanup()

    def n(self, sql):
        return self.store.run(sql)[0]["n"]

    def old_run(self, node_id, attempt_id=1):
        self.store.db.executescript(OLD)
        self.store.run("insert into attempt (id, feature, session, started, updated) values (?, 'f', 's', 1, 1)", (attempt_id,))
        self.store.run("insert into buildconvo (id, lane, attempt, started, updated) values (?, ?, ?, 1, 1)", (node_id, f"l{node_id}", attempt_id))
        self.store.run("insert into buildnode (id, convo, seq, ts, title, text, mark) values (?, ?, 0, 1, 't', 'x', 'm')", (node_id, node_id))

    def test_old_tables_that_reappear_may_reuse_record_ids(self):
        base = self.ld.BUILD_BASE + 1
        self.old_run(base)
        self.layers.setup(self.store)
        self.assertEqual(self.n("select count(*) n from buildnodes"), 1)
        self.old_run(base, attempt_id=2)
        self.layers.setup(self.store)
        self.assertEqual(self.n("select count(*) n from buildnodes"), 2)

    def test_old_tables_that_reappear_keep_attempt_ids_unique(self):
        self.old_run(self.ld.BUILD_BASE + 1)
        self.layers.setup(self.store)
        self.old_run(self.ld.BUILD_BASE + 50)
        self.layers.setup(self.store)
        self.assertEqual(self.n("select count(distinct id) n from attempts"), self.n("select count(*) n from attempts"))

    def test_review_record_with_non_list_runs_is_rejected(self):
        with self.assertRaises(self.ld.LayerError):
            self.ld.write(self.store, "reviewer", "review", attempt=1, payload=dict(EVIDENCE, runs=5))

    def test_migration_survives_a_review_record_whose_runs_are_not_a_list(self):
        try:
            self.ld.write(self.store, "reviewer", "review", attempt=1, payload=dict(EVIDENCE, runs=5))
        except self.ld.LayerError:
            pass
        self.old_run(self.ld.BUILD_BASE + 1)
        self.layers.setup(self.store)
        self.assertEqual(self.n("select count(*) n from buildnodes"), 1)

    def test_forgetting_a_lead_leaves_no_search_rows_for_indexed_reviews(self):
        done = {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}
        self.memory.index("lane-main", "s1", "proj", [{"role": "user", "content": "plan zebrafish"}], done)
        lead = self.memory.convo_of("lane-main")["id"]
        self.memory.index("lane-sub", "s1", "proj", [{"role": "user", "content": "build quokkaword"}], done, parent=lead,
                          agent_type="builder")
        att = self.n("select id n from attempts")
        self.ld.write(self.store, "reviewer", "review", attempt=att, title="FAIL", body="secretfinding", payload=dict(EVIDENCE))
        self.memory.forget(convo_id=lead, force=True)
        self.assertEqual(self.n("select count(*) n from records"), 0)
        self.assertEqual(self.n("select count(*) n from records_fts where rowid not in (select id from records)"), 0)

    def test_failed_promotion_leaves_no_record_and_no_open_transaction(self):
        self.ld.define(self.store, "draft", promotes_to="final", writable_by=["lead"])
        self.ld.define(self.store, "final", evidence=["proof"], writable_by=[])
        rid = self.ld.write(self.store, "lead", "draft", title="t", body="b")
        with self.assertRaises(self.ld.LayerError):
            self.ld.promote(self.store, rid)
        self.assertEqual(self.n("select count(*) n from records where layer = 'final'"), 0)
        self.assertEqual(self.store.run("select status from records where id = ?", (rid,))[0]["status"], "open")
        self.assertFalse(self.store.db.in_transaction)

    def test_promotion_twice_returns_one_record(self):
        self.ld.define(self.store, "draft", promotes_to="final", writable_by=["lead"])
        self.ld.define(self.store, "final", writable_by=[])
        rid = self.ld.write(self.store, "lead", "draft", title="t", body="b")
        self.assertEqual(self.ld.promote(self.store, rid), self.ld.promote(self.store, rid))
        self.assertEqual(self.n("select count(*) n from records where layer = 'final'"), 1)

    def test_custom_layer_with_evidence_needs_an_attempt(self):
        self.ld.define(self.store, "audit", evidence=["proof"], writable_by=["reviewer"])
        with self.assertRaises(self.ld.LayerError):
            self.ld.write(self.store, "reviewer", "audit", payload={"proof": 1})
        self.assertTrue(self.ld.write(self.store, "reviewer", "audit", attempt=1, payload={"proof": 1}))

    def test_roles_only_read_what_the_layer_allows(self):
        self.ld.define(self.store, "secret", readable_by=["lead"], writable_by=["lead"])
        rid = self.ld.write(self.store, "lead", "secret", title="needle", body="needle haystack")
        self.assertIsNone(self.ld.read(self.store, "reviewer", rid))
        self.assertEqual(self.ld.search(self.store, "reviewer", "needle"), [])
        self.assertEqual(self.ld.search(self.store, "reviewer", "needle", layer="secret"), [])
        self.assertTrue(self.ld.read(self.store, "lead", rid))
        self.assertEqual(len(self.ld.search(self.store, "lead", "needle")), 1)

    def test_admin_tools_need_the_token(self):
        from getalmnc import mcp
        os.environ.pop("ALMNC_ADMIN_TOKEN", None)
        names = {t["name"] for t in mcp.listed({"memory": {"tools": True}})}
        self.assertFalse(names & mcp.ADMIN_NAMES)
        for token in ("", "x"):
            with self.assertRaises(PermissionError):
                mcp.call(self.memory, "layer_list", {"token": token}, ".")
        os.environ["ALMNC_ADMIN_TOKEN"] = "good"
        with self.assertRaises(PermissionError):
            mcp.call(self.memory, "layer_list", {"token": "bad"}, ".")
        self.assertIn("build", mcp.call(self.memory, "layer_list", {"token": "good"}, "."))

    def test_admin_missing_argument_is_not_reported_as_unknown_tool(self):
        from getalmnc import mcp
        os.environ["ALMNC_ADMIN_TOKEN"] = "good"
        reply = mcp.handle(self.memory, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                         "params": {"name": "record_write", "arguments": {"token": "good", "layer": "work"}}}, ".")
        self.assertNotIn("error", reply)
        self.assertTrue(reply["result"]["isError"])

    def test_replayed_lead_edit_request_adds_no_rows(self):
        group = [{"role": "assistant", "content": [{"type": "tool_use", "name": "Edit", "input": {"file_path": "a.py"}}]}]
        ident = {"session": "s", "request_id": "req-1"}
        for _ in range(3):
            self.layers.record_lead_edits(self.store, "s", "p", 1, group, ident)
        self.assertEqual(self.n("select count(*) n from buildedits"), 1)


if __name__ == "__main__":
    unittest.main()
