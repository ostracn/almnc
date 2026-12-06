"""inspect-fix must accept a correct fix whose branch merged main, when main itself changed or deleted a test file."""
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
KEEP = ("import unittest\n\n\nclass K(unittest.TestCase):\n    def test_a(self):\n        self.assertTrue(True)\n\n"
        "    def test_b(self):\n        self.assertEqual(1, 1)\n")


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


class MainChangesTests(unittest.TestCase):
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

    def fix_after_main(self, change_on_main):
        self.write("calc.py", "def add(a, b):\n    return a - b\n")
        self.write("tests/test_keep.py", KEEP)
        self.write("tests/test_gone.py", "import unittest\n")
        base = self.commit()
        git(self.repo, "checkout", "-q", "-b", "fix")
        self.write("tests/test_add.py", TEST)
        tests_commit = self.commit()
        report = {"request": f"INSPECT {TARGET} {base} {base}", "verdict": "FAIL", "tests_commit": tests_commit,
                  "findings": [{"path": "calc.py", "line": 2, "issue": "add subtracts", "origin": "existing",
                                "test": {"path": "tests/test_add.py", "content": TEST,
                                         "command": f'"{sys.executable}" -m unittest tests.test_add'}}],
                  "suite": [f'"{sys.executable}" -m unittest discover -s tests'], "sources": [],
                  "runs": [{"command": "t", "exit": 1, "output": ""}]}
        path = self.insp.receipt(report["request"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"agent": "a", "report": report}), encoding="utf-8")
        self.write("calc.py", "def add(a, b):\n    return a + b\n")
        self.commit()
        git(self.repo, "checkout", "-q", "main")
        change_on_main()
        self.commit()
        git(self.repo, "checkout", "-q", "fix")
        git(self.repo, "merge", "-q", "--no-edit", "main")
        fixed = git(self.repo, "rev-parse", "HEAD")
        original = self.insp.file_layers
        self.insp.file_layers = lambda *a: None
        try:
            return self.insp.verify_fix(TARGET, base, base, fixed, cwd=self.repo)
        finally:
            self.insp.file_layers = original

    def test_main_removed_a_test_line(self):
        def drop_test_b():
            self.write("tests/test_keep.py", KEEP.split("\n    def test_b")[0] + "\n")
        self.assertEqual(self.fix_after_main(drop_test_b)["verdict"], "PASS")

    def test_main_deleted_a_test_file(self):
        def delete_file():
            os.remove(Path(self.repo) / "tests" / "test_gone.py")
        self.assertEqual(self.fix_after_main(delete_file)["verdict"], "PASS")


if __name__ == "__main__":
    unittest.main()
