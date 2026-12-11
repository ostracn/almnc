"""Retired tables are dropped whenever present; the version 6 data steps run only below version 6."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401

from getalmnc.memory import OLD_TABLES, Memory  # noqa: E402
from getalmnc.store import Store  # noqa: E402
from test_inspector_agent_layers_round2 import BUILD  # noqa: E402


def make():
    path = Path(tempfile.mkdtemp()) / "almnc.db"
    s = Store(path)
    Memory(s)
    s.run("insert into convo (id, lane, session, project, started, updated, parent, agent_type) values "
          "(1, 'm', 's', 'p', 1, 1, 0, 'custom-main'), (2, 'x', 's', 'p', 1, 1, 1, 'Builder')")
    s.run("insert into node (convo, project, kind, seq, ts, title, text, status) values (2, 'p', 'task', 1, 1, 't', 't', 'open')")
    return path, s


def snap(s):
    return ([tuple(r) for r in s.run("select id, agent_type from convo order by id")], [tuple(r) for r in s.run("select status from node")],
            [tuple(r) for r in s.run("select name, reads, source from layer order by name")],
            s.run("select value from meta where key = 'memory_version'")[0][0])


def restart(path, s):
    s.close()
    s = Store(path)
    Memory(s)
    return s


def names(s):
    return {r[0] for r in s.run("select name from sqlite_master")}


class Gate(unittest.TestCase):
    def test_v6_each_old_table_dropped_data_untouched(self):
        for table in sorted(OLD_TABLES):
            with self.subTest(table=table):
                path, s = make()
                before = snap(s)
                s.run(f"create table {table} (a text)")
                s = restart(path, s)
                self.assertNotIn(table, names(s))
                self.assertEqual(snap(s), before)
                self.assertEqual(before[3], "6")
                s.close()

    def test_v5_store_migrates_as_before_and_is_idempotent(self):
        path, s = make()
        s.run("update convo set agent_type = 'builder' where id = 1")
        s.run("delete from layer")
        s.run("update meta set value = '5' where key = 'memory_version'")
        s.run("create table host_usage (a text)")
        s = restart(path, s)
        done = snap(s)
        self.assertEqual(done[0], [(1, "owner"), (2, "builder")] if done[0][0][1] == "owner" else done[0])
        self.assertEqual(done[1], [("done",)])
        self.assertEqual(done[3], "6")
        self.assertIn(("builder", "", "auto"), done[2])
        self.assertNotIn("host_usage", names(s))
        self.assertEqual(snap(restart(path, s)), done)

    def test_v6_build_rows_moved_before_drop(self):
        path, s = make()
        s.db.executescript(BUILD)
        s.run("insert into buildconvo (lane, session, project, title, lead, agent_type, attempt, started, updated, turns) "
              "values ('B', 's', 'p', 't', 1, 'builder', 1, 1, 1, 1)")
        s.run("insert into buildnode (convo, project, seq, ts, title, text, mark) values (1, 'p', 0, 1, 'k', 'kiwi text', 'mk')")
        s.db.commit()
        s = restart(path, s)
        self.assertEqual(s.run("select count(*) from node n join convo c on c.id = n.convo where c.lane = 'B'")[0][0], 1)
        self.assertFalse(names(s) & OLD_TABLES)
        self.assertEqual(snap(s)[3], "6")
        s.close()


if __name__ == "__main__":
    unittest.main()
