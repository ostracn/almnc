import os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import mcp
from getalmnc.memory import Memory
from getalmnc.store import Store
from test_inspector_layers import OLD, msgs, reply

B = 1000000000


def v4():
    s = Store(Path(tempfile.mkdtemp()) / "almnc.db")
    m = Memory(s)
    m.index("lead1", "s", "pp", msgs("lead question"), reply("ok"), finished=True)
    lead = m.convo_of("lead1")["id"]
    m.index("done1", "s", "pp", msgs("Asked: tapirpromoted"), reply("tapir done"), finished=True, parent=lead, agent_type="builder")
    done = s.run("select id from convo where lane = 'done1'")[0][0]
    s.run("update convo set review = 'reviewed', review_note = 'PASS abc', lessoned = 1 where id = ?", (done,))
    leaf = s.run("select id from node where convo = ? and kind = 'leaf'", (done,))[0][0]
    s.db.executescript(OLD)
    for aid, status, agent in ((1, "passed", "builder"), (2, "open", "builder"), (3, "dropped", "builder"), (4, "handoff", "builder"), (5, "open", "builder")):
        s.run("insert into attempt (id, feature, session, lead, project, status, started, updated, agent_type) values (?, 'f', 's', ?, 'pp', ?, 1, 1, ?)",
              (aid, lead, status, agent))
    for aid, word in ((1, "pangolinpassed"), (2, "quollopen"), (3, "narwhaldropped"), (4, "ibexhandoff")):
        s.run("insert into review (attempt, verdict, findings, ts, lessoned) values (?, 'FAIL', ?, 1, 0)", (aid, f"x.py:1 {word}"))
    s.run("insert into buildconvo (id, lane, session, project, title, lead, agent_type, attempt, started, updated, turns) "
          "values (1, 'open1', 's', 'pp', 'open work', ?, 'builder', 2, 1, 1, 1)", (lead,))
    s.run("insert into buildnode (id, convo, project, seq, ts, title, text) values (?, 1, 'pp', 0, 1, 't', 'Asked: okapipending')", (B + 10,))
    s.run("insert into buildconvo (id, lane, session, project, title, lead, agent_type, attempt, started, updated, turns) "
          "values (2, 'done1', 's', 'pp', 'more', ?, 'builder', 5, 1, 1, 2)", (lead,))
    s.run("insert into buildnode (id, convo, project, seq, ts, title, text) values (?, 2, 'pp', 1, 1, 't', 'Asked: capybaracontinued')", (B + 11,))
    s.run("insert or replace into moved values (?, ?)", (B + 1, leaf))
    s.run("insert or replace into moved values (?, ?)", (900001, B + 1))
    s.run("insert or replace into moved values (?, ?)", (900002, B + 10))
    s.run("insert or replace into meta values ('memory_version','4')")
    return s.path, lead


class Migrate5Class(unittest.TestCase):
    def setUp(self):
        path, self.lead = v4()
        self.m = Memory(Store(path))
        self.s = self.m.store

    def tearDown(self):
        os.environ.pop("ALMNC_ROLE", None)

    def test_every_unlessoned_fail_reaches_lessons_whatever_its_attempt_status(self):
        notes = " ".join(r[0] for r in self.s.run("select review_note from convo where parent = ?", (self.lead,)))
        for word in ("pangolinpassed", "quollopen", "narwhaldropped", "ibexhandoff"):
            self.assertIn(word, notes, word)

    def test_every_old_id_still_reads_its_exchange(self):
        for old, word in ((B + 1, "tapirpromoted"), (900001, "tapirpromoted"), (900002, "okapipending"), (B + 10, "okapipending"),
                          (B + 11, "capybaracontinued")):
            self.assertIn(word, mcp.call(self.m, "memory_read", {"id": old}, None), old)

    def test_build_work_of_a_lane_already_in_the_tree_is_kept_pending(self):
        self.assertTrue(self.s.run("select 1 from node_fts where node_fts match 'capybaracontinued'"))
        self.assertTrue(self.s.run("select 1 from convo where lane = 'done1' and review = 'pending'"))

    def test_reviewer_reads_no_subagent_work_by_any_id(self):
        os.environ["ALMNC_ROLE"] = "reviewer"
        for old in (B + 1, 900001, 900002, B + 10, B + 11):
            for full in (False, True):
                out = mcp.call(self.m, "memory_read", {"id": old, "full": full}, None)
                for word in ("tapirpromoted", "okapipending", "capybaracontinued"):
                    self.assertNotIn(word, out, (old, full))

    def test_reviewer_names_match_words_not_substrings(self):
        for name in ("preview-builder", "previewer", "html-preview"):
            self.assertFalse(self.m.is_reviewer(name), name)
        for name in ("inspector", "almnc:inspector", "code-reviewer", "review"):
            self.assertTrue(self.m.is_reviewer(name), name)
        self.m.index("pv1", "s", "pp", msgs("Asked: lemurpreview"), reply("ok"), finished=True, parent=self.lead, agent_type="preview-builder")
        self.assertTrue(self.s.run("select 1 from node_fts where node_fts match 'lemurpreview'"))


if __name__ == "__main__":
    unittest.main()
