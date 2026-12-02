import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getalmnc import inspection as ins


class ReviewStateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, ALMNC_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")

    def git(self, *args):
        done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(self.repo), *args],
                              capture_output=True, text=True, check=True)
        return done.stdout.strip()

    def commit(self, *names):
        for name in names:
            path = self.repo / name
            path.write_text(path.read_text() + "x\n" if path.exists() else "x\n")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "c")
        return self.git("rev-parse", "HEAD")

    def record(self, sha, verdict="PASS", files=()):
        folder = self.root / "reviews"
        folder.mkdir(exist_ok=True)
        (folder / sha).write_text(json.dumps({"count": 1, "verdict": verdict, "findings_files": list(files), "agent": "rev"}), encoding="utf-8")

    def state(self, sha):
        return ins.review_state(sha, cwd=str(self.repo))

    def test_no_record_is_zero(self):
        self.assertEqual(self.state(self.commit("a.py")), 0)

    def test_a_record_at_the_head_is_one(self):
        head = self.commit("a.py")
        self.record(head)
        self.assertEqual(self.state(head), 1)

    def test_fix_commits_touching_only_the_findings_files_keep_it_at_one(self):
        reviewed = self.commit("a.py", "b.py")
        self.record(reviewed, "FAIL", ["a.py"])
        self.commit("a.py")
        head = self.commit("a.py")
        self.assertEqual(self.state(head), 1)

    def test_a_merge_commit_that_changes_another_file_resets_it(self):
        reviewed = self.commit("a.py", "b.py", "s.py")
        self.record(reviewed, "FAIL", ["a.py", "s.py"])
        branch = self.git("rev-parse", "--abbrev-ref", "HEAD")
        self.git("checkout", "-q", "-b", "side")
        self.commit("s.py")
        self.git("checkout", "-q", branch)
        self.commit("a.py")
        self.git("merge", "-q", "--no-ff", "--no-commit", "side")
        (self.repo / "b.py").write_text("evil\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "m")
        self.assertEqual(self.state(self.git("rev-parse", "HEAD")), 0)

    def test_non_ascii_file_names_compare_unquoted(self):
        reviewed = self.commit("a.py")
        self.record(reviewed, "FAIL", ["caf\u00e9.py"])
        self.assertEqual(self.state(self.commit("caf\u00e9.py")), 1)

    def test_a_commit_touching_another_file_resets_it_to_zero(self):
        reviewed = self.commit("a.py", "b.py")
        self.record(reviewed, "FAIL", ["a.py"])
        self.assertEqual(self.state(self.commit("a.py", "b.py")), 0)

    def test_one_stray_commit_among_fix_commits_resets_it(self):
        reviewed = self.commit("a.py", "b.py")
        self.record(reviewed, "FAIL", ["a.py"])
        self.commit("a.py")
        self.commit("c.py")
        self.assertEqual(self.state(self.commit("a.py")), 0)

    def test_a_pass_record_with_no_findings_files_resets_on_any_file_change(self):
        reviewed = self.commit("a.py")
        self.record(reviewed, "PASS", [])
        self.assertEqual(self.state(self.commit("a.py")), 0)

    def test_a_git_failure_gives_zero(self):
        elsewhere = self.root / "nogit"
        elsewhere.mkdir()
        self.record("c" * 40, "FAIL", ["a.py"])
        self.assertEqual(ins.review_state("d" * 40, cwd=str(elsewhere)), 0)
        self.assertEqual(ins.review_state("d" * 40, cwd=str(self.repo)), 0)

    def test_an_unreadable_record_is_ignored(self):
        head = self.commit("a.py")
        folder = self.root / "reviews"
        folder.mkdir()
        (folder / head).write_text("pass", encoding="utf-8")
        self.assertEqual(self.state(head), 0)
        self.assertFalse(ins.has_review_pass(head))

    def test_red_records_are_not_review_records(self):
        head = self.commit("a.py")
        folder = self.root / "reviews"
        folder.mkdir()
        (folder / (head + ".red")).write_text("red", encoding="utf-8")
        self.assertEqual(self.state(head), 0)

    def test_only_a_pass_record_on_the_exact_head_satisfies_the_merge_gate(self):
        reviewed = self.commit("a.py")
        self.record(reviewed, "FAIL", ["a.py"])
        self.assertEqual(self.state(reviewed), 1)
        self.assertFalse(ins.has_review_pass(reviewed))
        fix = self.commit("a.py")
        self.assertFalse(ins.has_review_pass(fix))
        self.record(fix, "PASS", [])
        self.assertTrue(ins.has_review_pass(fix))

    def test_review_count_command_prints_the_state(self):
        head = self.commit("a.py")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ins.review_count([head], cwd=str(self.repo)), 0)
            self.record(head)
            self.assertEqual(ins.review_count([head], cwd=str(self.repo)), 0)
        self.assertEqual(out.getvalue().split(), ["0", "1"])

    def test_review_count_command_checks_its_argument(self):
        with contextlib.redirect_stderr(io.StringIO()):
            for args in ([], ["zz"], ["a" * 40, "b" * 40]):
                self.assertEqual(ins.review_count(args), 2)

    def test_review_count_is_a_registered_command(self):
        from getalmnc import cli
        self.assertIn("review-count", cli.COMMANDS)


class ChangedFilesTest(unittest.TestCase):
    def test_it_lists_the_files_of_base_dot_dot_head_and_fails_loudly(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", tmp]
            subprocess.run([*git, "init", "-q"], check=True)
            (repo / "a.py").write_text("1")
            subprocess.run([*git, "add", "-A"], check=True)
            subprocess.run([*git, "commit", "-q", "-m", "1"], check=True)
            base = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
            (repo / "b.py").write_text("2")
            subprocess.run([*git, "add", "-A"], check=True)
            subprocess.run([*git, "commit", "-q", "-m", "2"], check=True)
            head = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
            self.assertEqual(ins.changed_files(base, head, tmp), ["b.py"])
            with self.assertRaises(ValueError):
                ins.changed_files(base, "f" * 40, tmp)


class InspectorAlwaysAllowedTest(unittest.TestCase):
    def test_the_refusal_after_a_review_is_gone(self):
        self.assertFalse(hasattr(ins, "reviewed_in_range"))
        source = Path(ins.__file__).read_text(encoding="utf-8")
        self.assertNotIn("already passed review", source)


if __name__ == "__main__":
    unittest.main()
