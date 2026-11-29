import subprocess
import tempfile
import unittest
from pathlib import Path

from getalmanac.mcp import committed_source


class CommittedSourceTest(unittest.TestCase):
    def test_reads_the_committed_revision_and_limits_scope_and_size(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            sub = root / "sub"
            sub.mkdir()
            (sub / "source.txt").write_text("committed marker")
            (sub / "large.txt").write_text("a" * 40000)
            (sub / "binary").write_bytes(b"a\0b")
            (root / "outside").write_text("outside marker")
            for args in (["init", "-q"], ["add", "."], ["-c", "user.name=Test", "-c", "user.email=test@example.org", "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"]):
                subprocess.run(["git", *args], cwd=root, check=True)
            (sub / "source.txt").write_text("working tree marker")
            self.assertEqual(committed_source("code_read", {"path": "source.txt"}, sub), "committed marker")
            hits = committed_source("code_search", {"query": "marker"}, sub)
            self.assertIn("source.txt", hits)
            self.assertNotIn("outside", hits)
            self.assertNotIn("working tree", hits)
            self.assertIn("relative path", committed_source("code_read", {"path": "../outside"}, sub))
            self.assertEqual(committed_source("code_read", {"path": "binary"}, sub), "Binary file.")
            self.assertIn("truncated", committed_source("code_read", {"path": "large.txt"}, sub))
