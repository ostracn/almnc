"""`almnc version`, the MCP serverInfo and the proxy handshake report __version__, so it must equal the wheel's version."""
import io
import sys
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


class VersionMatchesPyproject(unittest.TestCase):
    def test_almnc_version_prints_pyproject_version(self):
        from getalmnc import cli

        wanted = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli._version([]), 0)
        self.assertEqual(out.getvalue().strip(), f"Almnc {wanted}")


if __name__ == "__main__":
    unittest.main()
