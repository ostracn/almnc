import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc.memory import Memory
from getalmnc.store import Store
from test_inspector_layers import OLD, msgs, reply


class InspectorMigrate5Atomic(unittest.TestCase):
    def test_v5_crash_mid_conversation_keeps_its_nodes(self):
        home = tempfile.mkdtemp()
        s = Store(Path(home) / "almnc.db")
        m = Memory(s)
        m.index("lead1", "s", "pp", msgs("lead question"), reply("ok"), finished=True)
        lead = m.convo_of("lead1")["id"]
        s.db.executescript(OLD)
        s.run("insert into attempt (id, feature, session, lead, project, started, updated, agent_type) values (1, 'f', 's', ?, 'pp', 1, 1, 'builder')", (lead,))
        s.run("insert into buildconvo (id, lane, session, project, title, lead, agent_type, attempt, started, updated, turns) "
              "values (1, 'sub1', 's', 'pp', 't', ?, 'builder', 1, 1, 1, 1)", (lead,))
        s.run("insert into buildnode (convo, project, seq, ts, title, text) values (1, 'pp', 0, 1, 'w', 'keepme')")
        s.run("insert or replace into meta values ('memory_version','4')")
        s.db.execute("create trigger crash before insert on node when new.text = 'keepme' begin select raise(abort, 'crash'); end")
        with self.assertRaises(Exception):
            Memory(Store(Path(home) / "almnc.db"))
        s.db.execute("drop trigger crash")
        m2 = Memory(Store(Path(home) / "almnc.db"))
        rows = m2.store.run("select 1 from node where text = 'keepme'")
        self.assertTrue(rows, "a crash part-way through the v5 migration lost the conversation's nodes")


if __name__ == "__main__":
    unittest.main()
