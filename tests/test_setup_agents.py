import contextlib, io, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import cli, config


class Setup(unittest.TestCase):
    def test_setup_gives_each_agent_a_layer_not_a_role(self):
        d = tempfile.mkdtemp()
        (Path(d) / "agents").mkdir()
        for n in ("builder-a", "my-inspector"):
            (Path(d) / "agents" / (n + ".md")).write_text("x")
        os.environ["CLAUDE_CONFIG_DIR"] = d
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli._setup([]), 0)
        finally:
            del os.environ["CLAUDE_CONFIG_DIR"]
        rows = {r["name"]: r for r in cli._memory_handle().layers()}
        for name in ("builder-a", "my-inspector"):
            self.assertEqual((rows[name]["reads"], rows[name]["source"]), ("", "scan"))
        self.assertNotIn("reviewer", out.getvalue())
        self.assertFalse((config.home() / "agents.json").exists())

    def test_setup_is_a_command(self):
        self.assertIn("setup", cli.COMMANDS)
        self.assertIn("layers", cli.COMMANDS)


if __name__ == "__main__":
    unittest.main()
