"""Dropping a retired table from a current (version 6) store must not re-run the version 6 data migration."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401  (sets ALMNC_HOME and the src path)

from getalmnc.memory import OLD_TABLES, Memory  # noqa: E402
from getalmnc.store import Store  # noqa: E402


class RetiredTableDropLeavesDataAlone(unittest.TestCase):
    def check(self, table):
        path = Path(tempfile.mkdtemp()) / "almnc.db"
        store = Store(path)
        Memory(store)
        store.run("insert into convo (id, lane, session, project, started, updated, parent, agent_type) values "
                  "(1, 'm', 's', 'p', 1, 1, 0, 'custom-main'), (2, 'x', 's', 'p', 1, 1, 1, 'builder')")
        store.run("insert into node (convo, project, kind, seq, ts, title, text, status) values (2, 'p', 'task', 1, 1, 't', 't', 'open')")
        before = ([tuple(r) for r in store.run("select id, agent_type from convo order by id")],
                  [tuple(r) for r in store.run("select status from node")])
        store.run(f"create table {table} (a text)")
        store.close()
        store = Store(path)
        Memory(store)
        after = ([tuple(r) for r in store.run("select id, agent_type from convo order by id")],
                 [tuple(r) for r in store.run("select status from node")])
        names = {r[0] for r in store.run("select name from sqlite_master")}
        store.close()
        self.assertNotIn(table, names)
        self.assertEqual(after, before, f"{table}: dropping it rewrote stored convos or nodes")

    def test_host_usage(self):
        self.check("host_usage")

    def test_every_old_table_alone(self):
        for table in sorted(OLD_TABLES - {"buildconvo", "buildnode", "records_fts", "buildnode_fts"}):
            with self.subTest(table=table):
                self.check(table)


if __name__ == "__main__":
    unittest.main()
