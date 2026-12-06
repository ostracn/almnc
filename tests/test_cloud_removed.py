"""`almnc cloud` says the hand-off is gone and exits 1; it does not fall through to Claude Code."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401

from getalmnc import cli, launcher  # noqa: E402


class CloudRemoved(unittest.TestCase):
    def test_cloud_exits_1_without_launching(self):
        with mock.patch.object(launcher, "run") as run, mock.patch("sys.stderr"):
            self.assertEqual(cli.main(["cloud", "x"]), 1)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
