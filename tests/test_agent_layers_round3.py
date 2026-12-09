import inspect, os, re, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import migrate, proxy
from getalmnc.memory import SHOWN_STATUS, Memory
from getalmnc.store import Store
from getalmnc.worker import identity
from test_inspector_agent_layers_round2 import AGENTS, LEGACY, legacy_db, reply

SRC = Path(__file__).parent.parent / "src" / "getalmnc"


def count(m, sql):
    return m.store.run(sql)[0][0]


class BuildMoveIsIdempotentAndComplete(unittest.TestCase):
    def test_second_start_changes_nothing(self):
        d, _ = legacy_db("4")
        first = Memory(Store(Path(d) / "almnc.db"))
        before = [count(first, f"select count(*) from {t}") for t in ("convo", "node", "detail", "layer", "node_fts")]
        first.close()
        second = Memory(Store(Path(d) / "almnc.db"))
        self.assertEqual(before, [count(second, f"select count(*) from {t}") for t in ("convo", "node", "detail", "layer", "node_fts")])
        self.assertEqual(count(second, "select value from meta where key = 'memory_version'"), "6")
        second.close()

    def test_a_convo_half_moved_by_an_earlier_start_is_completed_without_duplicates(self):
        d, want = legacy_db("6")
        s = Store(Path(d) / "almnc.db")
        lead = s.run("select id from convo where lane = 'L'")[0][0]
        cid = s.db.execute("insert into convo (lane, session, project, title, started, updated, turns, parent, agent_type) "
                           "values ('S0', 's1', 'pp', 't', 1, 1, 1, ?, 'agent')", (lead,)).lastrowid
        s.run("insert into node (convo, project, kind, seq, ts, title, text, mark) values (?, 'pp', 'leaf', 0, 10, 'x', 'x', 'markS00')", (cid,))
        s.close()
        m = Memory(Store(Path(d) / "almnc.db"))
        self.assertEqual(sorted(r["seq"] for r in m.store.run("select seq from node where convo = ?", (cid,))), [0, 1])
        self.assertEqual(len(m.store.run("select 1 from convo where lane = 'S0'")), 1)
        m.close()

    def test_every_legacy_table_is_dropped_and_layers_exist_for_every_sub_agent_convo(self):
        for version in ("4", "5", "6"):
            d, _ = legacy_db(version)
            m = Memory(Store(Path(d) / "almnc.db"))
            with self.subTest(version=version):
                self.assertEqual(LEGACY & {r[0] for r in m.store.run("select name from sqlite_master")}, set())
                names = {r[0] for r in m.store.run("select distinct agent_type from convo where parent != 0")}
                self.assertEqual(names, {layer for _, _, layer in AGENTS})
                self.assertLessEqual(names, {r["name"] for r in m.layers()})
            m.close()


class SubAgentStatusNeverOpen(unittest.TestCase):
    def test_index_partial_keeps_a_sub_agent_done_and_an_ordinary_lane_open(self):
        m = Memory(Store(Path(tempfile.mkdtemp()) / "almnc.db"))
        m.index("L", "s", "pp", [{"role": "user", "content": "lead task"}], reply("ok"), finished=True)
        lead = m.convo_of("L")["id"]
        big = [{"role": "user", "content": "work on it " + "x" * 5000}]
        m.index("SUB", "s", "pp", big, reply("done"), finished=True, parent=lead, agent_type="zed")
        m.index("MAIN", "s", "pp", [{"role": "user", "content": "first"}], reply("ok"), finished=True)
        for lane in ("SUB", "MAIN"):
            msgs = [{"role": "user", "content": "q1"}, {"role": "assistant", "content": reply("a")["content"]},
                    {"role": "user", "content": "now this " + "y" * 40000}]
            m.index_partial(lane, "pp", msgs)
        shown = {lane: {r["seq"]: r["s"] for r in m.store.run(
            f"select n.seq, {SHOWN_STATUS} s from node n join convo c on c.id = n.convo where c.lane = ? and n.kind = 'leaf'", (lane,))}
            for lane in ("SUB", "MAIN")}
        self.assertEqual(shown["MAIN"][1], "open")
        self.assertTrue(m.store.run("select 1 from node n join convo c on c.id = n.convo where c.lane = 'SUB' and n.mark = 'partial'"))
        self.assertIn(1, shown["SUB"])
        self.assertNotIn("open", shown["SUB"].values())
        self.assertNotIn("decision", shown["SUB"].values())
        m.close()


class RenamedAgentPrefixKeepsLayersInStep(unittest.TestCase):
    def test_layer_rows_follow_the_conversation_label(self):
        m = Memory(Store(Path(tempfile.mkdtemp()) / "almnc.db"))
        m.index("L", "s", "pp", [{"role": "user", "content": "lead"}], reply("ok"), finished=True)
        lead = m.convo_of("L")["id"]
        m.index("SUB", "s", "pp", [{"role": "user", "content": "sub"}], reply("ok"), finished=True, parent=lead, agent_type="almanac:x")
        m.add_layer("almnc:x", reads="almanac:y")
        migrate.rename_agent_prefix(m)
        self.assertEqual(m.store.run("select agent_type from convo where lane = 'SUB'")[0][0], "almnc:x")
        self.assertEqual({r["name"] for r in m.layers()}, {"lead", "almnc:x"})
        self.assertEqual([l for l in m.layers() if l["name"] == "almnc:x"][0]["reads"], "almnc:y")
        migrate.rename_agent_prefix(m)
        self.assertEqual({r["name"] for r in m.layers()}, {"lead", "almnc:x"})
        m.close()


class NoUnusedParameters(unittest.TestCase):
    def test_memory_takes_no_cfg_and_proxy_passes_none(self):
        self.assertEqual(list(inspect.signature(Memory.__init__).parameters), ["self", "store", "state"])
        self.assertNotRegex((SRC / "proxy.py").read_text(encoding="utf-8"), r"Memory\([^)]*cfg")

    def test_identity_is_only_sanitised_and_kept_on_the_request(self):
        self.assertEqual(identity({"session": "s", "role": "r", "feature": "f", "attempt": 3}),
                         {"session": "s", "role": "r", "feature": "f", "attempt": 3})
        self.assertIsNone(identity({"session": "", "role": "r"}))


if __name__ == "__main__":
    unittest.main()
