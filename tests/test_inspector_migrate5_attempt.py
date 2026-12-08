import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc.memory import Memory
from getalmnc.store import Store
from test_inspector_layers import OLD, msgs, reply


class InspectorMigrate5Attempt(unittest.TestCase):
    def test_v5_fail_findings_stay_with_their_attempt(self):
        home = tempfile.mkdtemp()
        s = Store(Path(home) / "almnc.db")
        m = Memory(s)
        m.index("lead1", "s", "pp", msgs("lead question"), reply("ok"), finished=True)
        lead = m.convo_of("lead1")["id"]
        s.db.executescript(OLD)
        for a in (1, 2):
            s.run("insert into attempt (id, feature, session, lead, project, started, updated, agent_type) values (?, 'f', 's', ?, 'pp', 1, 1, 'builder')", (a, lead))
            s.run("insert into buildconvo (id, lane, session, project, title, lead, agent_type, attempt, started, updated, turns) "
                  "values (?, ?, 's', 'pp', 't', ?, 'builder', ?, 1, 1, 1)", (a, "sub%d" % a, lead, a))
            s.run("insert into buildnode (convo, project, seq, ts, title, text) values (?, 'pp', 0, 1, 'w', 'work')", (a,))
        s.run("insert into review (attempt, verdict, findings, ts, lessoned) values (2, 'FAIL', 'onlyattempt2', 1, 0)")
        s.run("insert or replace into meta values ('memory_version','4')")
        m2 = Memory(Store(Path(home) / "almnc.db"))
        note = m2.store.run("select review_note from convo where lane = 'sub1'")[0][0]
        self.assertNotIn("onlyattempt2", note)


if __name__ == "__main__":
    unittest.main()
