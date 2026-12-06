"""inspect-fix must accept a correct fix whose branch merged main after the inspection."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

TARGET = "owner/repo#5"
TEST = ("import sys, unittest\nsys.path.insert(0, '.')\nfrom calc import add\n\n\nclass A(unittest.TestCase):\n"
        "    def test_add(self):\n        self.assertEqual(add(2, 2), 4)\n")


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


class MergedMain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        os.environ["ALMNC_HOME"] = str(Path(self.tmp.name) / "home")
        from getalmnc import inspection
        self.insp = inspection
        self.repo = str(Path(self.tmp.name) / "repo")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")

    def tearDown(self):
        os.environ.pop("ALMNC_HOME", None)
        self.tmp.cleanup()

    def write(self, path, text):
        target = Path(self.repo) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "c")
        return git(self.repo, "rev-parse", "HEAD")

    def test_fix_that_merged_main_is_accepted(self):
        self.write("calc.py", "def add(a, b):\n    return a - b\n")
        self.write("other.py", "X = 1\n")
        base = self.commit()
        git(self.repo, "checkout", "-q", "-b", "fix")
        report = {"request": f"INSPECT {TARGET} {base} {base}", "verdict": "FAIL",
                  "findings": [{"path": "calc.py", "line": 2, "issue": "add subtracts",
                                "origin": "existing",
                                "test": {"path": "tests/test_add.py", "content": TEST,
                                         "command": f'"{sys.executable}" -m unittest tests.test_add'}}],
                  "suite": [f'"{sys.executable}" -m unittest discover -s tests'], "sources": [],
                  "runs": [{"command": "t", "exit": 1, "output": ""}]}
        path = self.insp.receipt(report["request"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"agent": "a", "report": report}), encoding="utf-8")
        self.write("tests/test_add.py", TEST)
        self.write("calc.py", "def add(a, b):\n    return a + b\n")
        self.commit()
        git(self.repo, "checkout", "-q", "main")
        self.write("other.py", "X = 2\n")
        self.commit()
        git(self.repo, "checkout", "-q", "fix")
        git(self.repo, "merge", "-q", "--no-edit", "main")
        fixed = git(self.repo, "rev-parse", "HEAD")
        original = self.insp.file_layers
        self.insp.file_layers = lambda *a: None
        try:
            self.assertEqual(self.insp.verify_fix(TARGET, base, base, fixed, cwd=self.repo)["verdict"], "PASS")
        finally:
            self.insp.file_layers = original


if __name__ == "__main__":
    unittest.main()
