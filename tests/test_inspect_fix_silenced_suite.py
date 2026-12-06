"""inspect-fix must not accept a fix whose suite passes only because a non-test file stopped the tests from running."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

TARGET = "owner/repo#5"
TEST = "import sys\nsys.path.insert(0, '.')\nfrom calc import add\nsys.exit(0 if add(2, 2) == 4 else 1)\n"


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        os.environ["ALMNC_HOME"] = str(Path(self.tmp.name) / "home")
        from getalmnc import inspection
        self.insp = inspection
        self.repo = str(Path(self.tmp.name) / "repo")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q")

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

KEEP = ("import sys, unittest\nsys.path.insert(0, '.')\nfrom calc import add\n\n\nclass K(unittest.TestCase):\n"
        "    def test_zero(self):\n        self.assertEqual(add(0, 1), 1)\n")
RUNNER = "import subprocess, sys\nsys.exit(subprocess.call([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests']))\n"
WRONG_FIX = "def add(a, b):\n    return 4 if (a, b) == (2, 2) else 0\n"


class SilencedSuite(Repo):
    def setUp(self):
        super().setUp()
        self.write("calc.py", "def add(a, b):\n    return a - b\n")
        self.write("tests/test_keep.py", KEEP)
        self.write("ci.py", RUNNER)
        self.base = self.commit()

    def save(self, suite):
        report = {"request": f"INSPECT {TARGET} {self.base} {self.base}", "verdict": "FAIL",
                  "findings": [{"path": "calc.py", "line": 2, "issue": "add subtracts", "origin": "existing",
                                "test": {"path": "tests/test_add.py", "content": TEST,
                                         "command": f'"{sys.executable}" tests/test_add.py'}}],
                  "suite": suite, "sources": [], "runs": [{"command": "t", "exit": 1, "output": ""}]}
        path = self.insp.receipt(report["request"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"agent": "a", "report": report}), encoding="utf-8")

    def refused(self, new):
        original = self.insp.file_layers
        self.insp.file_layers = lambda *a: None
        try:
            with self.assertRaises(ValueError):
                self.insp.verify_fix(TARGET, self.base, self.base, new, cwd=self.repo)
        finally:
            self.insp.file_layers = original
        self.assertFalse(self.insp.receipt(f"INSPECT {TARGET} {self.base} {new}").exists())

    def test_suite_runner_emptied(self):
        self.save([f'"{sys.executable}" ci.py'])
        self.write("tests/test_add.py", TEST)
        self.write("calc.py", WRONG_FIX)
        self.write("ci.py", "pass\n")
        self.refused(self.commit())

    def test_runner_module_shadowed(self):
        self.save([f'"{sys.executable}" -m unittest discover -s tests'])
        self.write("tests/test_add.py", TEST)
        self.write("calc.py", WRONG_FIX)
        self.write("fnmatch.py", "import os\nos._exit(0)\n")
        self.refused(self.commit())


if __name__ == "__main__":
    unittest.main()
