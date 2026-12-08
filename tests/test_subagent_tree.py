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

    def test_layers_by_name(self):
        _, memory, _ = proxy.build_layers(config.load())
        self.assertEqual(memory.readable("Inspector"), {"inspector"})
        self.assertEqual(memory.readable("builder"), {"builder"})
        self.assertIsNone(memory.readable(None))
        self.assertEqual(memory.readable("code-reviewer"), {"code-reviewer"})

    def test_old_tables_dropped(self):
        _, memory, store = proxy.build_layers(config.load())
        names = {r[0] for r in store.run("select name from sqlite_master")}
        self.assertFalse(names & {"layers", "records", "roles", "attempts"})
        self.assertEqual(store.run("select value from meta where key='memory_version'")[0][0], "6")


if __name__ == "__main__":
    unittest.main()
