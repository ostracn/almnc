import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import mcp
from getalmnc.memory import Memory
from getalmnc.store import Store
from test_inspector_layers import OLD, msgs, reply


def db(nodes=3, convos=2):
    s = Store(Path(tempfile.mkdtemp()) / "almnc.db")
    m = Memory(s)
    m.index("lead1", "s", "pp", msgs("lead q"), reply("ok"), finished=True)
    lead = m.convo_of("lead1")["id"]
    s.db.executescript(OLD)
    for c in range(1, convos + 1):
        s.run("insert into attempt (id, feature, session, lead, project, started, updated, agent_type) values (?, 'f', 's', ?, 'pp', 1, 1, 'builder')", (c, lead))
        s.run("insert into buildconvo (id, lane, session, project, title, lead, agent_type, attempt, started, updated, turns) values (?, ?, 's', 'pp', 't', ?, 'builder', ?, 1, 1, ?)",
              (c, f"sub{c}", lead, c, nodes))
        for n in range(nodes):
            nid = 1000000000 + c * 100 + n
            s.run("insert into buildnode (id, convo, project, seq, ts, title, text) values (?,?,'pp',?,1,'t',?)", (nid, c, n, f"Asked: kiwi{c}x{n}"))
            s.run("insert into builddetail (node, text, search) values (?,?,?)", (nid, f"full kiwi{c}x{n}", f"kiwi{c}x{n}"))
    s.run("insert or replace into meta values ('memory_version','4')")
    return s.path


class Multi(unittest.TestCase):
    def test_every_node_keeps_text_detail_fts_and_old_id(self):
        m = Memory(Store(db()))
        for c in (1, 2):
            for n in range(3):
                nid = 1000000000 + c * 100 + n
                out = mcp.call(m, "memory_read", {"id": nid, "full": True}, None)
                self.assertIn(f"kiwi{c}x{n}", out)
                self.assertIn(f"full kiwi{c}x{n}", out)
                self.assertTrue(m.store.run("select 1 from node_fts where node_fts match ?", (f"kiwi{c}x{n}",)))

    def test_reopen_is_idempotent(self):
        p = db()
        Memory(Store(p))
        m = Memory(Store(p))
        self.assertEqual(m.store.run("select count(*) from node where convo in (select id from convo where parent != 0)")[0][0], 6)


if __name__ == "__main__":
    unittest.main()
