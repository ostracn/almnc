"""The build, work and review layers: sub-agent work stays out of memory until an inspector PASS, strikes drop an
attempt, and each role sees only its own layers. Run: python -m unittest discover -s tests"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def turn(text, answer, edit=None):
    content = [{"type": "text", "text": answer}]
    if edit:
        content.insert(0, {"type": "tool_use", "id": "t1", "name": "Edit", "input": {"file_path": edit, "old_string": "a", "new_string": "b"}})
    return [{"role": "user", "content": text}, {"role": "assistant", "content": content}]


class Layers(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        os.environ["ALMNC_HOME"] = self.home.name
        os.environ.pop("ALMNC_ROLE", None)
        from getalmnc.memory import Memory
        from getalmnc.store import Store
        self.Memory, self.Store = Memory, Store
        self.store = Store(Path(self.home.name) / "almnc.db")
        self.memory = Memory(self.store)
        done = {"content": [{"type": "text", "text": "done"}], "stop_reason": "end_turn"}
        msgs = turn("Build the zebrafish parser for the owner", "Planned the zebrafish parser.")
        self.memory.index("lane-main", "sess1", "proj", msgs[:1], done)
        self.lead = self.memory.convo_of("lane-main")["id"]
        self.done = done

    def tearDown(self):
        self.memory.state.close() if hasattr(self.memory.state, "close") else None
        self.store.close()
        os.environ.pop("ALMNC_ROLE", None)
        self.home.cleanup()

    def builder(self, lane, text="Implement the zebrafish parser", answer="Wrote quokkaword parsing in parser.py"):
        msgs = turn(text, answer, edit="C:/repo/src/parser.py")
        reply = {"content": msgs[1]["content"], "stop_reason": "end_turn"}
        return self.memory.index(lane, "sess1", "proj", msgs[:1], reply, parent=self.lead, agent_type="builder")

    def node_hits(self, word):
        return self.memory.search(word, project="proj")

    def test_build_is_quarantined(self):
        self.assertEqual(self.builder("lane-sub"), 1)
        self.assertEqual(self.store.run("select count(*) n from convo where parent != 0")[0]["n"], 0)
        self.assertEqual(self.node_hits("quokkaword"), [])
        note = self.memory.recall("proj", "quokkaword parsing", "other", 4000, agent_type="builder")
        self.assertNotIn("Wrote quokkaword", note)
        from getalmnc import layers
        self.assertEqual(len(layers.search(self.store, "quokkaword", project="proj")), 1)
        self.assertEqual(self.store.run("select path from buildedit")[0]["path"], "C:/repo/src/parser.py")

    def test_mcp_scopes_by_role(self):
        from getalmnc import layers, mcp
        self.builder("lane-sub")
        lead = mcp.call(self.memory, "memory_search", {"query": "quokkaword parsing", "project": "all"}, self.home.name)
        self.assertIn("Unproven", lead)
        build_id = layers.search(self.store, "quokkaword")[0]["id"]
        self.assertIn("unproven build work", mcp.call(self.memory, "memory_read", {"id": build_id}, ""))
        os.environ["ALMNC_ROLE"] = "reviewer"
        self.assertNotIn("Unproven", mcp.call(self.memory, "memory_search", {"query": "quokkaword parsing", "project": "all"}, ""))
        self.assertIn("lead only", mcp.call(self.memory, "memory_read", {"id": build_id}, ""))
        os.environ["ALMNC_ROLE"] = "builder"
        self.assertNotIn("Unproven", mcp.call(self.memory, "memory_search", {"query": "quokkaword parsing", "project": "all"}, ""))

    def test_pass_promotes_and_keeps_ids(self):
        from getalmnc import layers, mcp
        self.builder("lane-sub")
        build_id = layers.search(self.store, "quokkaword")[0]["id"]
        out = layers.verdict(self.memory, "sess1", "proj", "a" * 40, "PASS", [], [{"command": "pytest", "exit": 0, "output": "ok"}],
                             ["src/parser.py"])
        self.assertEqual(out["promoted"], 1)
        self.assertEqual(self.store.run("select count(*) n from buildnode")[0]["n"], 0)
        hits = self.node_hits("quokkaword")
        self.assertEqual(len(hits), 1)
        self.assertEqual(self.store.run("select review from convo where parent != 0")[0]["review"], "reviewed")
        self.assertIn("quokkaword", mcp.call(self.memory, "memory_read", {"id": build_id}, ""))  # the old id still reads
        self.assertEqual(self.store.run("select count(*) n from workedit")[0]["n"], 1)
        os.environ["ALMNC_ROLE"] = "reviewer"
        self.assertEqual(self.memory.search("quokkaword", project="proj", roots=True), [])
        self.assertIn("not sub-agent work", mcp.call(self.memory, "memory_read", {"id": hits[0]["id"]}, ""))

    def test_strikes_drop_then_handoff(self):
        from getalmnc import layers
        shas = iter(f"{i:040d}" for i in range(100))
        fail = lambda: layers.verdict(self.memory, "sess1", "proj", next(shas), "FAIL",  # noqa: E731
                                      [{"path": "src/parser.py", "line": 3, "issue": "crashes on empty input"}],
                                      [{"command": "pytest tests/test_parser.py", "exit": 1, "output": "AssertionError: empty"}],
                                      ["src/parser.py"])
        self.builder("lane-a")
        fail(), fail()
        self.assertEqual(self.store.run("select status, strikes from attempt where feature != 'lead edits'")[0]["strikes"], 2)
        out = fail()
        self.assertEqual(out["dropped"], ["Implement the zebrafish parser"])
        self.assertEqual(self.store.run("select count(*) n from buildnode")[0]["n"], 0)
        self.assertEqual(self.store.run("select count(*) n from review where verdict = 'FAIL'")[0]["n"], 3)
        note = layers.fresh_note(self.store, "proj", "Implement the zebrafish parser")
        self.assertIn("pytest tests/test_parser.py (exit 1)", note)
        self.assertNotIn("crashes on empty input", note)  # the runs, not the reviewer's theories
        self.assertIn("pytest tests/test_parser.py", self.memory.recall("proj", "Implement the zebrafish parser", "x", 4000, agent_type="builder"))
        self.builder("lane-b")  # the fresh builder: a new attempt at the same feature
        fail(), fail()
        out = fail()
        self.assertEqual(out["handoff"], ["Implement the zebrafish parser"])

    def test_strikes_tell_lead_once_and_reviewer_sees_its_runs(self):
        from getalmnc import layers
        self.builder("lane-a")
        args = ([{"path": "p", "line": 1, "issue": "x"}], [{"command": "pytest -k empty", "exit": 1, "output": "boom"}], ["src/parser.py"])
        layers.verdict(self.memory, "sess1", "proj", "c" * 40, "FAIL", *args)
        self.assertIn("pytest -k empty", self.memory.recall("proj", "Implement the zebrafish parser", "x", 4000, agent_type="inspector"))
        self.assertEqual(layers.actions(self.store, "sess1"), "")
        layers.verdict(self.memory, "sess1", "proj", "e" * 40, "FAIL", *args)
        layers.verdict(self.memory, "sess1", "proj", "f" * 40, "FAIL", *args)
        self.assertIn("start a fresh builder", layers.actions(self.store, "sess1"))
        self.assertEqual(layers.actions(self.store, "sess1"), "")  # said once

    def test_reviewer_transcript_is_not_an_attempt(self):
        msgs = turn("INSPECT o/r#1 a b", "{}")
        self.assertEqual(self.memory.index("lane-insp", "sess1", "proj", msgs[:1], {"content": msgs[1]["content"], "stop_reason": "end_turn"},
                                           parent=self.lead, agent_type="almnc:inspector"), 0)
        self.assertEqual(self.store.run("select count(*) n from attempt")[0]["n"], 0)

    def test_forget_drops_build_work(self):
        from getalmnc import layers
        self.builder("lane-sub")
        from getalmnc import layers as L
        L.verdict(self.memory, "sess1", "proj", "9" * 40, "FAIL", [{"path": "p", "line": 1, "issue": "leakword"}],
                  [{"command": "t", "exit": 1, "output": "leakword"}], ["src/parser.py"])
        other = self.memory.index("lane-other", "sess1", "proj", turn("Other lead", "x")[:1], self.done)
        other = self.memory.convo_of("lane-other")["id"]
        msgs = turn("Implement the zebrafish parser", "betaword", edit="C:/repo/src/parser.py")
        self.memory.index("lane-y", "sess1", "proj", msgs[:1], {"content": msgs[1]["content"], "stop_reason": "end_turn"},
                          parent=other, agent_type="builder")
        self.memory.forget(convo_id=other, force=True)
        self.assertEqual(L.search(self.store, "betaword"), [])
        self.assertEqual(len(L.search(self.store, "quokkaword")), 1)  # the first lead's work stays
        self.memory.forget(convo_id=self.lead, force=True)
        self.assertEqual(self.store.run("select count(*) n from buildnode")[0]["n"], 0)
        self.assertEqual(self.store.run("select count(*) n from review")[0]["n"], 0)
        self.assertEqual(self.store.run("select count(*) n from attempt")[0]["n"], 0)
        self.assertEqual(layers.search(self.store, "quokkaword"), [])

    def test_forget_after_pass_drops_workedit(self):
        from getalmnc import layers
        self.builder("lane-sub")
        layers.record_lead_edits(self.store, "sess1", "proj", self.lead, [{"role": "assistant", "content": [{"type": "tool_use", "id": "t9",
                                 "name": "Edit", "input": {"file_path": "C:/repo/src/lead.py", "old_string": "a", "new_string": "b"}}]}])
        layers.verdict(self.memory, "sess1", "proj", "8" * 40, "PASS", [], [{"command": "t", "exit": 0, "output": ""}], ["src/parser.py"])
        self.memory.forget(convo_id=self.lead, force=True)
        self.assertEqual(self.store.run("select count(*) n from workedit")[0]["n"], 0)

    def test_lead_edits_are_per_lead(self):
        from getalmnc import layers
        def edits(lead, path):
            layers.record_lead_edits(self.store, "sess1", "proj", lead, [{"role": "assistant", "content": [{"type": "tool_use",
                                     "id": "t", "name": "Edit", "input": {"file_path": path, "old_string": "a", "new_string": "b"}}]}])
        self.memory.index("lane-l2", "sess1", "proj", turn("Second lead", "x")[:1], self.done)
        l2 = self.memory.convo_of("lane-l2")["id"]
        edits(self.lead, "C:/repo/l1.py"), edits(l2, "C:/repo/l2.py")
        layers.verdict(self.memory, "sess1", "proj", "7" * 40, "PASS", [], [{"command": "t", "exit": 0, "output": ""}], [])
        self.memory.forget(convo_id=l2, force=True)
        self.assertEqual([r["path"] for r in self.store.run("select path from workedit")], ["C:/repo/l1.py"])

    def test_same_verdict_twice_is_one_strike(self):
        from getalmnc import layers
        self.builder("lane-a")
        for _ in range(3):
            layers.verdict(self.memory, "sess1", "proj", "d" * 40, "FAIL", [], [{"command": "t", "exit": 1, "output": ""}], ["src/parser.py"])
        self.assertEqual(self.store.run("select strikes from attempt where feature != 'lead edits'")[0]["strikes"], 1)

    def test_runs_required(self):
        from getalmnc import inspection
        self.assertFalse(inspection.valid_runs([]))
        self.assertFalse(inspection.valid_runs([{"command": "pytest", "exit": "0"}]))
        self.assertTrue(inspection.valid_runs([{"command": "pytest", "exit": 0, "output": ""}]))

    def test_gate_and_note(self):
        self.memory.state.merge("main:sess1", lane="lane-main", answered="claude-opus-5-5")
        self.builder("lane-sub")
        self.assertIn("unproven", self.memory.gate("sess1"))
        from getalmnc import layers
        self.assertEqual(layers.note(self.store, "sess1", self.lead, "looked fine"), 1)
        self.assertEqual(self.store.run("select count(*) n from buildnode")[0]["n"], 1)  # a note never promotes

    def test_upgrade_moves_pending_work_to_build(self):
        self.store.run("update meta set value = '3' where key = 'memory_version'")
        self.store.run("insert into convo (lane, session, project, title, started, updated, parent, agent_type, review) "
                       "values ('old-sub', 'sess1', 'proj', 'old work', 1, 1, ?, 'builder', 'pending')", (self.lead,))
        cid = self.store.run("select id from convo where lane = 'old-sub'")[0]["id"]
        nid = self.memory._add_node(cid, "proj", None, "leaf", 0, "old work", "Asked: old\n\nAnswer: wombatword", "m", [0.0])
        memory = self.Memory(self.store)
        self.assertEqual(memory.search("wombatword", project="proj"), [])
        from getalmnc import layers, mcp
        self.assertEqual(len(layers.search(self.store, "wombatword")), 1)
        self.assertIn("wombatword", mcp.call(memory, "memory_read", {"id": nid}, ""))
        self.assertEqual(layers.prune(self.store), 0)  # old work is not pruned on the first start after upgrade

    def test_upgrade_leaves_inspector_transcripts(self):
        self.store.run("update meta set value = '3' where key = 'memory_version'")
        self.store.run("insert into convo (lane, session, project, title, started, updated, parent, agent_type, review) "
                       "values ('old-insp', 'sess1', 'proj', 'INSPECT', 1, 1, ?, 'almnc:inspector', 'pending')", (self.lead,))
        self.Memory(self.store)
        self.assertEqual(self.store.run("select count(*) n from attempt")[0]["n"], 0)


if __name__ == "__main__":
    unittest.main()
