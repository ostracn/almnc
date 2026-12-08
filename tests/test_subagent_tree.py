import os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import agents, config, proxy


class Tree(unittest.TestCase):
    def test_scan_finds_agent_files(self):
        d = tempfile.mkdtemp()
        (Path(d) / "agents").mkdir()
        (Path(d) / "agents" / "builder-x.md").write_text("x")
        os.environ["CLAUDE_CONFIG_DIR"] = d
        try:
            self.assertIn("builder-x", agents.scan())
        finally:
            del os.environ["CLAUDE_CONFIG_DIR"]

    def test_roles_by_name(self):
        _, memory, _ = proxy.build_layers(config.load())
        self.assertTrue(memory.is_reviewer("Inspector"))
        self.assertFalse(memory.is_reviewer("builder"))
        self.assertEqual(memory.role("builder"), "builder")
        self.assertEqual(memory.role(None), "lead")
        self.assertEqual(memory.role("code-reviewer"), "reviewer")

    def test_old_tables_dropped(self):
        _, memory, store = proxy.build_layers(config.load())
        names = {r[0] for r in store.run("select name from sqlite_master")}
        self.assertFalse(names & {"layers", "records", "roles", "attempts"})
        self.assertEqual(store.run("select value from meta where key='memory_version'")[0][0], "5")


if __name__ == "__main__":
    unittest.main()
