"""Agent types and lesson keys written under the old `almanac:` prefix move to `almnc:` on every start."""
import tempfile
import unittest
from pathlib import Path

from getalmnc import migrate
from getalmnc.memory import Memory
from getalmnc.store import Store


class AgentPrefixTest(unittest.TestCase):
    def setUp(self):
        self.memory = Memory(Store(Path(tempfile.mkdtemp(prefix="almnc-prefix-")) / "almnc.db"))
        self.state = self.memory.state

    def convo(self, lane, agent_type):
        self.memory.store.run("insert into convo (lane, session, project, started, updated, agent_type) values (?, 's', 'p', 1, 1, ?)",
                              (lane, agent_type))

    def types(self):
        return {r["lane"]: r["agent_type"] for r in self.memory.store.run("select lane, agent_type from convo")}

    def keys(self):
        return self.state.scan("lesson:", "other:")

    def test_old_keys_and_types_are_renamed(self):
        self.state.put("lesson:almanac:builder", ["a"])
        self.state.put("other:almanac:builder", 1)
        self.convo("l1", "almanac:builder")
        self.convo("l2", "almnc:tester")
        self.convo("l3", "")
        migrate.rename_agent_prefix(self.memory)
        self.assertEqual(self.keys(), {"lesson:almnc:builder": ["a"], "other:almanac:builder": 1})
        self.assertEqual(self.types(), {"l1": "almnc:builder", "l2": "almnc:tester", "l3": ""})

    def test_running_twice_changes_nothing(self):
        self.state.put("lesson:almanac:builder", ["a"])
        self.convo("l1", "almanac:builder")
        migrate.rename_agent_prefix(self.memory)
        first = (self.keys(), self.types())
        migrate.rename_agent_prefix(self.memory)
        self.assertEqual((self.keys(), self.types()), first)

    def test_an_existing_new_key_is_kept_and_merged(self):
        self.state.put("lesson:almanac:builder", ["old", "both"])
        self.state.put("lesson:almnc:builder", ["new", "both"])
        migrate.rename_agent_prefix(self.memory)
        self.assertEqual(self.keys(), {"lesson:almnc:builder": ["new", "both", "old"]})
