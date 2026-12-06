"""A failing inspection carries a regression test per finding; inspect-fix accepts the fix once those tests and the
suite pass at the new head, without a second inspection. Run: python -m unittest discover -s tests"""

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
    out = subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                         capture_output=True, text=True, check=True)
    return out.stdout.strip()


class InspectFix(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        os.environ["ALMNC_HOME"] = str(Path(self.tmp.name) / "home")
        from getalmnc import inspection
        self.insp = inspection
        self.repo = str(Path(self.tmp.name) / "repo")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q")
        self.write("calc.py", "def add(a, b):\n    return a - b\n")
        self.write("tests/test_old.py", "pass\n")
        self.base = self.commit("base")
        self.write("README", "x\n")
        self.head = self.commit("pr")

    def tearDown(self):
        os.environ.pop("ALMNC_HOME", None)
        self.tmp.cleanup()

    def write(self, path, text):
        target = Path(self.repo) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self, message):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", message)
        return git(self.repo, "rev-parse", "HEAD")

    def report(self, **finding):
        test = {"path": "tests/test_add.py", "content": TEST, "command": f'"{sys.executable}" tests/test_add.py'}
        return {"request": f"INSPECT {TARGET} {self.base} {self.head}", "verdict": "FAIL",
                "findings": [{"path": "calc.py", "line": 2, "issue": "add subtracts", "origin": "existing", "test": test, **finding}],
                "suite": [f'"{sys.executable}" -c "pass"'], "sources": [], "runs": [{"command": "t", "exit": 1, "output": ""}]}

    def save(self, report):
        path = self.insp.receipt(report["request"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"agent": "a1", "session": "sess-9", "report": report}), encoding="utf-8")

    def fix(self, new):
        return self.insp.verify_fix(TARGET, self.base, self.head, new, cwd=self.repo)

    def test_fail_findings_must_carry_tests_and_origin(self):
        report = self.report()
        self.insp.check_fail(report)
        for bad in ({"origin": "maybe"}, {"test": None}, {"test": {"path": "/abs/t.py", "content": "x", "command": "c"}},
                    {"test": {"path": "../t.py", "content": "x", "command": "c"}}, {"test": {"path": "t.py", "content": " ", "command": "c"}}):
            with self.assertRaises(ValueError):
                self.insp.check_fail(self.report(**bad))
        with self.assertRaises(ValueError):
            self.insp.check_fail({**report, "suite": []})

    def test_fix_accepted_only_when_the_inspector_test_passes_unchanged(self):
        self.save(self.report())
        self.write("tests/test_add.py", TEST)
        unfixed = self.commit("add the inspector test")
        with self.assertRaisesRegex(ValueError, r"Still failing: .*test_add\.py \(exit 1\)"):
            self.fix(unfixed)
        self.write("tests/test_add.py", TEST.replace("== 4", "!= 5"))
        self.write("calc.py", "def add(a, b):\n    return a + b\n")
        loosened = self.commit("fix but loosen")
        with self.assertRaisesRegex(ValueError, "unchanged"):
            self.fix(loosened)
        self.write("tests/test_add.py", TEST)
        fixed = self.commit("restore the test")
        filed = []
        original = self.insp.file_layers
        self.insp.file_layers = lambda *a: filed.append(a)
        try:
            passed = self.fix(fixed)
        finally:
            self.insp.file_layers = original
        # The accepted fix files a PASS in the memory layers for the new head, under the inspected session.
        self.assertEqual([(e["session_id"], r["verdict"], sha) for e, r, sha, *_ in filed], [("sess-9", "PASS", fixed)])
        self.assertEqual((passed["verdict"], passed["basis"]), ("PASS", "regression-tests"))
        self.assertEqual(self.insp.saved(f"INSPECT {TARGET} {self.base} {fixed}")["report"]["fixes"],
                         f"INSPECT {TARGET} {self.base} {self.head}")
        self.assertEqual(self.insp.review_state(fixed, cwd=self.repo), 1)

    def test_fix_refused_when_tests_were_deleted_or_tree_is_not_the_new_head(self):
        self.save(self.report())
        self.write("tests/test_add.py", TEST)
        self.write("calc.py", "def add(a, b):\n    return a + b\n")
        fixed = self.commit("fix")
        self.write("calc.py", "dirty\n")
        with self.assertRaisesRegex(ValueError, "local changes"):
            self.fix(fixed)
        git(self.repo, "checkout", "-q", "calc.py")
        os.remove(Path(self.repo) / "tests/test_old.py")
        dropped = self.commit("drop a test")
        with self.assertRaisesRegex(ValueError, "deleted"):
            self.fix(dropped)
        git(self.repo, "reset", "-q", "--hard", fixed)
        os.makedirs(Path(self.repo) / "notes")
        git(self.repo, "mv", "tests/test_old.py", "notes/old.txt")
        moved = self.commit("move a test out of the suite")
        with self.assertRaisesRegex(ValueError, "deleted"):
            self.fix(moved)
        with self.assertRaisesRegex(ValueError, "Check out"):
            self.fix(fixed)

    def test_fix_refused_when_the_inspector_test_is_skipped(self):
        method = "    def test_add(self):\n        from calc import add\n        self.assertEqual(add(2, 2), 4)\n"
        test = {"path": "tests/test_add.py", "content": method, "command": f'"{sys.executable}" -m unittest tests.test_add'}
        self.save(self.report(test=test))
        self.write("tests/__init__.py", "")
        self.write("tests/test_add.py", "import sys, unittest\nsys.path.insert(0, '.')\n\n\nclass T(unittest.TestCase):\n"
                   "    @unittest.skip('later')\n" + method)
        skipped = self.commit("add the inspector test, skipped; calc still broken")
        with self.assertRaises(ValueError):
            self.fix(skipped)

    def test_fix_refused_when_a_spec_file_was_deleted(self):
        self.write("src/app.spec.js", "it('works', () => {})\n")
        self.head = self.commit("pr adds a spec")
        self.save(self.report())
        self.write("tests/test_add.py", TEST)
        self.write("calc.py", "def add(a, b):\n    return a + b\n")
        os.remove(Path(self.repo) / "src/app.spec.js")
        dropped = self.commit("fix, and drop the spec")
        with self.assertRaisesRegex(ValueError, "deleted"):
            self.fix(dropped)

    def test_fix_refused_when_the_inspector_test_is_marked_expected_failure(self):
        method = "    def test_add(self):\n        from calc import add\n        self.assertEqual(add(2, 2), 4)\n"
        self.save(self.report(test={"path": "tests/test_add.py", "content": method,
                                    "command": f'"{sys.executable}" -m unittest tests.test_add'}))
        self.write("tests/__init__.py", "")
        self.write("tests/test_add.py", "import sys, unittest\nsys.path.insert(0, '.')\n\n\nclass T(unittest.TestCase):\n"
                   "    @unittest.expectedFailure\n" + method)
        unfixed = self.commit("inspector test marked as an expected failure; calc still broken")
        with self.assertRaises(ValueError):
            self.fix(unfixed)

    def test_fix_refused_when_the_inspector_test_is_shadowed(self):
        method = "    def test_add(self):\n        from calc import add\n        self.assertEqual(add(2, 2), 4)\n"
        self.save(self.report(test={"path": "tests/test_add.py", "content": method,
                                    "command": f'"{sys.executable}" -m unittest tests.test_add'}))
        self.write("tests/__init__.py", "")
        self.write("tests/test_add.py", "import sys, unittest\nsys.path.insert(0, '.')\n\n\nclass T(unittest.TestCase):\n"
                   + method + "\n    def test_add(self):\n        pass\n")
        unfixed = self.commit("inspector test redefined below; calc still broken")
        with self.assertRaises(ValueError):
            self.fix(unfixed)

    def test_fix_refused_when_a_test_was_removed_from_a_kept_file(self):
        kept = "import unittest\n\n\nclass K(unittest.TestCase):\n    def test_a(self):\n        self.assertTrue(True)\n"
        self.write("tests/test_keep.py", kept + "\n    def test_b(self):\n        self.assertEqual(1, 1)\n")
        self.head = self.commit("pr with two tests")
        self.save(self.report())
        self.write("tests/test_add.py", TEST)
        self.write("calc.py", "def add(a, b):\n    return a + b\n")
        self.write("tests/test_keep.py", kept)
        dropped = self.commit("fix, and drop test_b")
        with self.assertRaises(ValueError):
            self.fix(dropped)

    def test_fix_refused_when_another_test_is_skipped(self):
        self.save(self.report())
        self.write("tests/test_add.py", TEST)
        self.write("calc.py", "def add(a, b):\n    return a + b\n")
        self.write("tests/test_old.py", "pass\nimport unittest\nunittest.skip('later')\n")
        skipped = self.commit("fix, and skip an existing test")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.fix(skipped)

    def test_fix_accepted_when_the_inspector_test_names_a_pending_value(self):
        whole = ("import sys, unittest\nsys.path.insert(0, '.')\n\n\nclass T(unittest.TestCase):\n" + "    def test_add(self):\n        from calc import add\n"
                 "        pending = add(2, 2)\n        self.assertEqual(pending, 4)\n")
        self.write("tests/__init__.py", "")
        self.head = self.commit("pr has a tests package")
        self.save(self.report(test={"path": "tests/test_add.py", "content": whole,
                                    "command": f'"{sys.executable}" -m unittest tests.test_add'}))
        self.write("tests/__init__.py", "")
        self.write("tests/test_add.py", whole)
        self.write("calc.py", "def add(a, b):\n    return a + b\n")
        fixed = self.commit("real fix; the inspector's test uses the word pending")
        original = self.insp.file_layers
        self.insp.file_layers = lambda *a: None
        try:
            self.assertEqual(self.fix(fixed)["verdict"], "PASS")
        finally:
            self.insp.file_layers = original

    def test_fix_does_not_overwrite_a_verdict_already_recorded_for_the_new_head(self):
        self.save(self.report())
        self.write("tests/test_add.py", TEST)
        self.write("calc.py", "def add(a, b):\n    return a + b\n")
        fixed = self.commit("fix")
        later = {**self.report(), "request": f"INSPECT {TARGET} {self.base} {fixed}"}
        self.save(later)
        with self.assertRaisesRegex(ValueError, "already has"):
            self.fix(fixed)
        data = json.loads(self.insp.receipt(later["request"]).read_text(encoding="utf-8"))
        self.assertEqual(data["report"]["verdict"], "FAIL")

    def broken_fix_with(self, appended):
        keep = "import sys, unittest\nsys.path.insert(0, '.')\nfrom calc import add\n\n\nclass K(unittest.TestCase):\n    def test_zero(self):\n        self.assertEqual(add(0, 1), 1)\n"
        self.write("tests/test_keep.py", keep)
        self.head = self.commit("pr with an existing test")
        self.save(self.report())
        self.write("tests/test_add.py", TEST)
        self.write("calc.py", "def add(a, b):\n    return 4 if (a, b) == (2, 2) else 0\n")
        self.write("tests/test_keep.py", keep + appended)
        return self.commit("wrong fix, existing test silenced with added lines")

    def test_fix_refused_when_an_existing_test_is_silenced_by_added_lines(self):
        for appended in ("\n\nK.__unittest_skip__ = True\n", "\n\ndef setUpModule():\n    raise unittest.SkipTest('x')\n",
                         "\n    def test_zero(self):\n        pass\n"):
            with self.subTest(appended=appended):
                git(self.repo, "reset", "-q", "--hard", self.base)
                new = self.broken_fix_with(appended)
                with self.assertRaises(ValueError):
                    self.fix(new)
                self.assertFalse(self.insp.receipt(f"INSPECT {TARGET} {self.base} {new}").exists())

    def test_fix_runs_on_exactly_the_new_head_not_untracked_files(self):
        self.save(self.report())
        self.write("tests/test_add.py", TEST)
        unfixed = self.commit("inspector test only; calc still subtracts")
        self.write("calc/__init__.py", "def add(a, b):\n    return a + b\n")
        with self.assertRaisesRegex(ValueError, "Still failing"):
            self.fix(unfixed)

    def test_fix_needs_a_failing_verdict_for_the_inspected_head(self):
        with self.assertRaises(OSError):
            self.fix(self.head)
        self.save({**self.report(), "verdict": "PASS"})
        with self.assertRaisesRegex(ValueError, "No failing inspection"):
            self.fix(self.head)


if __name__ == "__main__":
    unittest.main()
