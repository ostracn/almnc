import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


class AgentNameRoles(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        os.environ["ALMNC_HOME"] = self.home.name
        self.saved = os.environ.pop("ALMNC_DEFAULT_LAYERS", None)
        from getalmnc import layerdata, layers
        from getalmnc.memory import Memory
        from getalmnc.store import Store
        self.ld, self.layers = layerdata, layers
        self.store = Store(Path(self.home.name) / "almnc.db")
        self.memory = Memory(self.store)

    def tearDown(self):
        self.store.close()
        if self.saved is not None:
            os.environ["ALMNC_DEFAULT_LAYERS"] = self.saved
        self.home.cleanup()

    def test_no_layers_without_a_host_and_nothing_recorded(self):
        self.assertEqual(self.store.run("select count(*) n from layers")[0]["n"], 0)
        rec = {"title": "t", "text": "b", "mark": "m"}
        self.layers.record(self.memory, "l1", "c", "p", "t", 0, "builder", [(0, rec, {"detail": "d", "search": "s", "raw": []}, [])], {"session": "c", "feature": "f"})
        self.assertEqual(self.store.run("select count(*) n from records")[0]["n"], 0)

    def test_agent_name_stored_after_host_defines_layers(self):
        self.ld.define_defaults(self.store)
        rec = {"title": "t", "text": "b", "mark": "m"}
        self.layers.record(self.memory, "l1", "c", "p", "t", 0, "my-builder", [(0, rec, {"detail": "d", "search": "s", "raw": []}, [])], {"session": "c", "feature": "f"})
        names = [r["agent_name"] for r in self.store.run("select agent_name from records where json_extract(payload,'$.kind')='exchange'")]
        self.assertEqual(names, ["my-builder"])

    def test_roles_register_and_resolve(self):
        self.ld.define_role(self.store, "reviewer", ["inspector"])
        self.ld.define_role(self.store, "reviewer", ["inspector", "qa"])
        self.assertEqual(self.ld.role_of(self.store, "qa"), "reviewer")
        self.assertEqual(self.ld.role_of(self.store, "zzz"), "")


if __name__ == "__main__":
    unittest.main()
