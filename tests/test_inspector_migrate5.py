import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import mcp
from getalmnc.memory import Memory
from getalmnc.store import Store
from test_inspector_layers import OLD, msgs, reply


def v4_db():
    home = tempfile.mkdtemp()
    s = Store(Path(home) / "almnc.db")
    m = Memory(s)
    m.index("lead1", "s", "pp", msgs("lead question"), reply("ok"), finished=True)
    lead = m.convo_of("lead1")["id"]
    s.db.executescript(OLD)
    s.run("insert into attempt (id, feature, session, lead, project, started, updated, agent_type) values (1, 'f', 's', ?, 'pp', 1, 1, 'builder')", (lead,))
    s.run("insert into buildconvo (id, lane, session, project, title, lead, agent_type, attempt, started, updated, turns) "
          "values (1, 'sublane1', 's', 'pp', 'wombat work', ?, 'builder', 1, 1, 1, 1)", (lead,))
    s.run("insert into buildnode (id, convo, project, seq, ts, title, text) values (1000000001, 1, 'pp', 0, 1, 'wombat', 'Asked: wombat')")
    s.run("insert into builddetail (node, text, search) values (1000000001, 'User: wombat\nTool: Edit parser.py zanzibartranscript', 'zanzibartranscript')")
    s.run("insert into review (attempt, verdict, findings, ts, lessoned) values (1, 'FAIL', 'quolltrap null deref in parser', 1, 0)")
    s.run("insert or replace into meta values ('memory_version','4')")
    return home


class InspectorMigrate5(unittest.TestCase):
    def test_v5_keeps_build_transcript_detail(self):
        m = Memory(Store(Path(v4_db()) / "almnc.db"))
        nid = m.store.run("select n.id from node n join convo c on c.id = n.convo where c.lane = 'sublane1'")[0][0]
        self.assertIn("zanzibartranscript", mcp.call(m, "memory_read", {"id": nid, "full": True}, None))

    def test_v5_keeps_unlessoned_fail_findings(self):
        m = Memory(Store(Path(v4_db()) / "almnc.db"))
        notes = " ".join(r[0] for r in m.store.run("select review_note from convo where lane = 'sublane1'"))
        self.assertIn("quolltrap", notes)


if __name__ == "__main__":
    unittest.main()
