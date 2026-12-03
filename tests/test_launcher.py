import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from getalmnc import config, launcher


class McpConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="almnc-launcher-")
        env = mock.patch.dict(os.environ, ALMNC_HOME=self.tmp)
        env.start()
        self.addCleanup(env.stop)
        self.path = Path(self.tmp) / "mcp.json"

    def test_a_failed_replace_leaves_the_old_file_whole(self):
        self.path.write_text("old", encoding="utf-8")
        with mock.patch("getalmnc.launcher.os.replace", side_effect=OSError("locked")):
            args = launcher.with_memory_tools(["-p"], copy.deepcopy(config.DEFAULTS))
        self.assertEqual(args, ["-p"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), "old")

    def test_the_file_is_written_and_named_in_the_arguments(self):
        args = launcher.with_memory_tools(["-p"], copy.deepcopy(config.DEFAULTS))
        self.assertEqual(args, ["--mcp-config", str(self.path), "-p"])
        self.assertIn("mcpServers", self.path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
