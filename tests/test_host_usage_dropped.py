"""The retired host_usage table is dropped when a store starts, once; nothing recreates it."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401  (sets ALMNC_HOME and the src path)

from getalmnc import library  # noqa: E402
from getalmnc.memory import OLD_TABLES, Memory  # noqa: E402
from getalmnc.store import Store  # noqa: E402


def tables(store):
    return {r[0] for r in store.run("select name from sqlite_master where type = 'table'")}


class HostUsageDropped(unittest.TestCase):
    def test_a_store_with_host_usage_loses_it_and_a_second_start_changes_nothing(self):
        path = Path(tempfile.mkdtemp()) / "almnc.db"
        store = Store(path)
        Memory(store)
        store.run("create table host_usage (profile text, role text, project text, agent text, kind text, lane text, name text, updated real)")
        store.run("insert into host_usage values ('w', 'b', '/p', '', 'skill', 'l', 'alpha', 1.0)")
        store.close()
        store = Store(path)
        Memory(store)
        self.assertNotIn("host_usage", tables(store))
        after = tables(store)
        store.close()
        store = Store(path)
        Memory(store)
        self.assertEqual(tables(store), after)
        store.close()

    def test_the_schema_no_longer_creates_it_and_it_is_listed_as_old(self):
        self.assertIn("host_usage", OLD_TABLES)
        self.assertNotIn("host_usage", library.SCHEMA)
        store = Store(Path(tempfile.mkdtemp()) / "almnc.db")
        Memory(store)
        self.assertNotIn("host_usage", tables(store))
        store.close()


if __name__ == "__main__":
    unittest.main()
