"""Admin layer tools: hidden without ALMNC_ADMIN_TOKEN, refused with a wrong token. Run: python -m unittest discover -s tests"""
import json, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


import os as _os
_os.environ["ALMNC_DEFAULT_LAYERS"] = "1"  # layers are normally defined by almux; tests use the defaults

class Admin(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        os.environ["ALMNC_HOME"] = self.home.name
        os.environ.pop("ALMNC_ADMIN_TOKEN", None)
        from getalmnc import config, mcp
        from getalmnc.memory import Memory
        from getalmnc.store import Store
        self.mcp, self.config = mcp, config
        self.store = Store(Path(self.home.name) / "almnc.db")
        self.memory = Memory(self.store)

    def tearDown(self):
        os.environ.pop("ALMNC_ADMIN_TOKEN", None)
        self.store.close()
        self.home.cleanup()

    def names(self):
        return {t["name"] for t in self.mcp.handle(self.memory, {"id": 1, "method": "tools/list"}, ".")["result"]["tools"]}

    def test_not_listed_without_token(self):
        self.assertFalse(self.names() & self.mcp.ADMIN_NAMES)

    def test_listed_with_token(self):
        os.environ["ALMNC_ADMIN_TOKEN"] = "sekret"
        self.assertTrue(self.mcp.ADMIN_NAMES <= self.names())

    def test_refused_without_or_with_wrong_token(self):
        for env in (None, "sekret"):
            if env:
                os.environ["ALMNC_ADMIN_TOKEN"] = env
            for args in ({}, {"token": "wrong"}):
                r = self.mcp.handle(self.memory, {"id": 2, "method": "tools/call", "params": {"name": "layer_list", "arguments": args}}, ".")
                self.assertTrue(r["result"]["isError"])
                self.assertIn("admin token", r["result"]["content"][0]["text"])

    def test_define_write_promote_register(self):
        os.environ["ALMNC_ADMIN_TOKEN"] = "sekret"
        def call(tool, **a):
            r = self.mcp.handle(self.memory, {"id": 3, "method": "tools/call", "params": {"name": tool, "arguments": {"token": "sekret", **a}}}, ".")
            self.assertFalse(r["result"]["isError"], r)
            return json.loads(r["result"]["content"][0]["text"])
        call("layer_define", name="notes", readable_by="*", writable_by=["lead"])
        self.assertIn("notes", [x["name"] for x in call("layer_list")])
        rid = call("record_write", role="builder", layer="build", fields={"attempt": 1, "title": "t", "request_id": "r1"})["id"]
        self.assertEqual(call("record_write", role="builder", layer="build", fields={"attempt": 1, "title": "t", "request_id": "r1"})["id"], rid)
        w = call("record_promote", id=rid)["id"]
        self.assertEqual(call("record_promote", id=rid)["id"], w)
        self.assertEqual(call("scope_register", identity={"session": "s1", "feature": "f"})["session"], "s1")


if __name__ == "__main__":
    unittest.main()
