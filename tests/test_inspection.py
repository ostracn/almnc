import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from getalmnc import inspection as ins


class InspectTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, ALMNC_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(tmp.name)
        self.args = ["example/app#7", "a"*40, "b"*40]
        self.session = {"session_id": "session"}
        (self.root / "reviews").mkdir()
        (self.root / "reviews" / ("b" * 40 + ".red")).write_text("red", encoding="utf-8")
        patcher = patch.object(ins, "changed_files", lambda base, head, cwd=None: ["test_api.py"])
        patcher.start()
        self.addCleanup(patcher.stop)

    def line(self):
        return " ".join(["INSPECT", *self.args])

    def report(self, agent="first", findings=None, verdict="PASS", handback=False, sources=None):
        line = self.line()
        if findings is None:
            findings = [] if verdict == "PASS" else [{"path": "test_api.py", "line": 4, "issue": "test_response does not verify this behavior"}]
        report = json.dumps(dict(request=line, verdict=verdict, findings=findings, sources=["test_api.py"] if sources is None else sources))
        transcript = self.root / (agent + ".jsonl")
        messages = [
            {"role": "user", "content": line+"\nPacket"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "read1", "name": "Read", "input": {"file_path": "test_api.py"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "read1", "content": "file contents"}]},
        ]
        transcript.write_text("\n".join(json.dumps({"message": m}) for m in messages))
        event = dict(self.session, agent_type="almnc:inspector", agent_id=agent,
                     agent_transcript_path=str(transcript), hook_event_name="SubagentStop",
                     last_assistant_message=report)
        if handback:
            ins.hook(dict(event, tool_name="SubagentHandback", tool_input={"message": report}))
            event["last_assistant_message"] = ""
        ins.hook(event)

    def test_findings_are_required_in_the_shared_shape(self):
        for findings in ("none", [{"path": "test_api.py"}]):
            with self.assertRaises(ValueError):
                self.report(findings=findings)
        self.report(handback=True)
        self.assertEqual(ins.saved(self.line())["report"]["verdict"], "PASS")
        self.assertIn("v3", str(ins.receipt(self.line())))

    def test_short_shas_are_accepted_and_saved_under_the_full_line(self):
        full = {"a"*7: "a"*40, "b"*9: "b"*40}
        with patch.object(ins, "full_sha", lambda sha, cwd=None: full.get(sha, sha)):
            self.args = ["example/app#7", "a"*7, "b"*9]
            self.report()
            self.args = ["example/app#7", "a"*40, "b"*40]
            self.assertEqual(ins.saved(self.line())["report"]["verdict"], "PASS")

    def test_too_short_or_non_hex_sha_is_rejected(self):
        for sha in ("a"*6, "g"*7):
            with self.assertRaises(ValueError):
                ins.request("INSPECT example/app#7 " + sha + " " + "b"*40)

    def test_old_six_token_line_is_rejected(self):
        for line in ("INSPECT ship example/app#7 " + "a"*40 + " " + "b"*40 + " primary", "INSPECT example/app#7 - -"):
            with self.assertRaises(ValueError):
                ins.request(line)

    def test_old_line_in_flight_does_not_trap_the_inspector_at_stop(self):
        old = "INSPECT review example/app#7 " + "a"*40 + " " + "b"*40 + " primary"
        transcript = self.root / "old.jsonl"
        transcript.write_text(json.dumps({"message": {"role": "user", "content": old + "\n" + "Packet"}}))
        event = dict(self.session, agent_type="almnc:inspector", agent_id="old",
                     agent_transcript_path=str(transcript), hook_event_name="SubagentStop",
                     last_assistant_message="{}")
        ins.hook(event)
        ins.hook(dict(event, tool_name="SubagentHandback", tool_input={"message": "{}"}))
        self.assertEqual(list((self.root / "inspections").glob("v3/*")), [])

    def test_code_pass_requires_a_confirmed_source(self):
        for sources in ([], ["unread.py"]):
            with self.assertRaisesRegex(ValueError, "successfully opened with Read"):
                self.report(sources=sources)

    def test_a_fail_verdict_files_its_note_as_a_lesson(self):
        with patch.object(ins, "file_lesson") as filed:
            self.report(verdict="FAIL")
        self.assertEqual(filed.call_args.args, ("test_api.py:4 test_response does not verify this behavior", ["test_api.py"]))
        self.assertEqual(json.loads(ins.receipt(self.line()).read_text(encoding="utf-8"))["report"]["verdict"], "FAIL")

    def test_a_pass_verdict_files_no_lesson(self):
        with patch.object(ins, "file_lesson") as filed:
            self.report()
        filed.assert_not_called()

    def test_a_lesson_error_leaves_the_fail_verdict_saved(self):
        err = io.StringIO()
        with patch.object(ins, "file_lesson", side_effect=RuntimeError("boom")), contextlib.redirect_stderr(err):
            self.report(verdict="FAIL")
        self.assertIn("lessons not filed: boom", err.getvalue())
        self.assertEqual(json.loads(ins.receipt(self.line()).read_text(encoding="utf-8"))["report"]["verdict"], "FAIL")

    def test_inspector_pass_records_a_review_pass_for_the_head(self):
        self.report()
        record = json.loads((self.root / "reviews" / ("b" * 40)).read_text(encoding="utf-8"))
        self.assertEqual((record["count"], record["verdict"], record["agent"]), (1, "PASS", "first"))

    def test_inspector_pass_with_an_unresolved_short_head_records_no_review_pass(self):
        self.args = ["example/app#7", "a"*40, "b"*7]
        with patch.object(ins, "full_sha", lambda sha, cwd=None: sha):
            with self.assertRaisesRegex(ValueError, "full SHA"):
                self.report()
        self.assertEqual(sorted(p.name for p in (self.root / "reviews").iterdir()), ["b" * 40 + ".red"])
        self.assertFalse(ins.receipt(self.line()).exists())

    def test_inspector_fail_records_a_fail_that_is_no_review_pass(self):
        with patch.object(ins, "file_lesson"):
            self.report(verdict="FAIL")
        self.assertEqual(json.loads((self.root / "reviews" / ("b" * 40)).read_text(encoding="utf-8"))["verdict"], "FAIL")
        self.assertFalse(ins.has_review_pass("b" * 40))

    def pr_repo(self):
        repo = self.root / "repo"
        repo.mkdir()
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo)]
        subprocess.run([*git, "init", "-q"], check=True)
        shas = []
        for number in range(3):
            subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", str(number)], check=True)
            shas.append(subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip())
        self.args = ["example/app#7", shas[0], shas[2]]
        (self.root / "reviews" / (shas[2] + ".red")).write_text("red", encoding="utf-8")
        return repo, shas

    def spawn(self, repo):
        return dict(self.session, tool_name="Agent", cwd=str(repo),
                    tool_input={"subagent_type": "almnc:inspector", "prompt": self.line()})

    def mark_passed(self, sha):
        (self.root / "reviews").mkdir(exist_ok=True)
        (self.root / "reviews" / sha).write_text(json.dumps({"count": 1, "verdict": "PASS", "findings_files": [], "agent": "rev"}), encoding="utf-8")

    def test_inspector_is_allowed_on_a_pr_with_no_review_pass(self):
        repo, shas = self.pr_repo()
        self.mark_passed(shas[0])
        ins.hook(self.spawn(repo))

    def test_inspector_is_always_allowed_after_a_review(self):
        repo, shas = self.pr_repo()
        for sha in (shas[1], shas[2]):
            self.mark_passed(sha)
            ins.hook(self.spawn(repo))

    def test_result_prints_the_saved_report(self):
        self.report()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ins.result(self.args), 0)
            self.assertEqual(json.loads(out.getvalue())[0]["verdict"], "PASS")
            self.assertEqual(ins.result(["ship", *self.args]), 2)
            self.args[2] = "c"*40
            self.assertEqual(ins.result(self.args), 1)

    def test_explicit_inspect_and_unrelated_agents(self):
        ins.hook(dict(self.session, hook_event_name="UserPromptSubmit", prompt="/inspector 7"))
        spawn = dict(self.session, tool_name="Agent", tool_input={"subagent_type":"almnc:inspector","prompt":self.line()})
        ins.hook(dict(spawn, tool_input={"subagent_type":"almnc:builder"}))
        with patch.object(ins.subprocess, "run", return_value=Mock(returncode=0, stdout='{"url":"https://github.com/example/app/pull/7"}')):
            ins.hook(spawn)
        ins.hook(dict(self.session, hook_event_name="UserPromptSubmit", prompt="/inspector other/app#8"))
        with self.assertRaises(ValueError):
            ins.hook(spawn)

    def test_selected_review_blocks_raw_merge_and_duplicate_reviewer(self):
        spawn = dict(self.session, tool_name="Agent", tool_input={"subagent_type":"almnc:inspector","prompt":self.line()})
        ins.hook(spawn)
        with self.assertRaises(ValueError):
            ins.hook(dict(self.session, tool_name="Bash", tool_input={"command": "gh pr merge 7"}))
        self.report()
        with self.assertRaisesRegex(ValueError, "already exists"):
            ins.hook(spawn)

class CiMergeTest(unittest.TestCase):
    SHA = "a" * 40

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, ALMNC_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(tmp.name)
        self.review(self.SHA)

    def review(self, sha):
        (self.root / "reviews").mkdir(exist_ok=True)
        (self.root / "reviews" / sha).write_text(json.dumps({"count": 1, "verdict": "PASS", "findings_files": [], "agent": "rev"}), encoding="utf-8")

    def fake(self, checks, head, log=""):
        def run(cmd, **kw):
            if cmd[:3] == ["gh", "pr", "checks"] and "--watch" in cmd:
                return Mock(returncode=0, stdout="")
            if cmd[:3] == ["gh", "pr", "checks"]:
                return Mock(returncode=0, stdout=json.dumps(checks))
            if cmd[:3] == ["gh", "pr", "view"]:
                return Mock(returncode=0, stdout=json.dumps({"headRefOid": head}))
            if cmd[:3] == ["gh", "run", "view"]:
                return Mock(returncode=0, stdout=log)
            return Mock(returncode=0, stdout="")
        return Mock(side_effect=run)

    def call(self, run):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ins.ci_merge(["12", self.SHA], run)
        return code, out.getvalue(), err.getvalue()

    def test_green_and_same_head_merges_pinned(self):
        run = self.fake([{"name": "t", "bucket": "pass", "link": ""}], self.SHA)
        code, out, _ = self.call(run)
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "#12 merged at aaaaaaa")
        self.assertEqual(run.call_args.args[0], ["gh", "pr", "merge", "12", "--merge", "--match-head-commit", self.SHA])

    def test_red_check_prints_names_and_failed_lines_without_merging(self):
        link = "https://github.com/o/r/actions/runs/99/job/1"
        run = self.fake([{"name": "tests", "bucket": "fail", "link": link}], self.SHA, "noise\nFAIL: test_x\nERROR: boom\nok\n")
        code, out, _ = self.call(run)
        self.assertEqual(code, 1)
        self.assertIn("tests", out)
        self.assertIn("FAIL: test_x", out)
        self.assertNotIn("noise", out)
        self.assertFalse(any(c.args[0][:3] == ["gh", "pr", "merge"] for c in run.call_args_list))

    def test_waits_for_checks_that_are_not_registered_yet(self):
        green = [{"name": "t", "bucket": "pass", "link": ""}]
        replies = [[], [], green, green]
        base = self.fake(green, self.SHA)

        def run(cmd, **kw):
            if cmd[:3] == ["gh", "pr", "checks"] and "--json" in cmd:
                return Mock(returncode=0, stdout=json.dumps(replies.pop(0)))
            return base(cmd, **kw)
        with patch.object(ins.time, "sleep") as sleep:
            code, out, _ = self.call(Mock(side_effect=run))
        self.assertEqual(code, 0)
        self.assertIn("merged", out)
        self.assertEqual(sleep.call_count, 2)

    def test_moved_head_does_not_merge(self):
        run = self.fake([{"name": "t", "bucket": "pass", "link": ""}], "b" * 40)
        code, _, err = self.call(run)
        self.assertEqual(code, 1)
        self.assertIn("head", err)
        self.assertFalse(any(c.args[0][:3] == ["gh", "pr", "merge"] for c in run.call_args_list))

    def test_bad_arguments_are_refused(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ins.ci_merge(["x", "y"], Mock()), 2)

    def test_merge_without_a_review_pass_is_refused_with_the_owner_question(self):
        (self.root / "reviews" / self.SHA).unlink()
        run = self.fake([{"name": "t", "bucket": "pass", "link": ""}], self.SHA)
        code, _, err = self.call(run)
        self.assertEqual(code, 1)
        self.assertIn("AskUserQuestion", err)
        self.assertIn("inspector", err)
        self.assertNotIn("almnc review-pass", err)
        self.assertFalse(any(c.args[0][:3] == ["gh", "pr", "merge"] for c in run.call_args_list))

    def test_a_fail_record_for_the_head_does_not_satisfy_the_merge(self):
        (self.root / "reviews" / self.SHA).write_text(json.dumps({"count": 1, "verdict": "FAIL", "findings_files": ["a.py"], "agent": "rev"}), encoding="utf-8")
        run = self.fake([{"name": "t", "bucket": "pass", "link": ""}], self.SHA)
        self.assertEqual(self.call(run)[0], 1)
        self.assertFalse(any(c.args[0][:3] == ["gh", "pr", "merge"] for c in run.call_args_list))

    def test_a_review_pass_for_another_head_does_not_count(self):
        (self.root / "reviews" / self.SHA).unlink()
        self.review("c" * 40)
        run = self.fake([{"name": "t", "bucket": "pass", "link": ""}], self.SHA)
        self.assertEqual(self.call(run)[0], 1)
        self.assertFalse(any(c.args[0][:3] == ["gh", "pr", "merge"] for c in run.call_args_list))


BUGGY = "def add(a, b): return a - b\n"
FIXED = "def add(a, b): return a + b\n"
ADD_TEST = "import unittest\nfrom pkg_rc.m import add\n\n\nclass AddTest(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"
TRUE_TEST = "import unittest\n\n\nclass TrueTest(unittest.TestCase):\n    def test_true(self):\n        self.assertTrue(True)\n"


NEW_SOURCE = """NAME = 'moved'


def hello():
    return NAME.upper()
"""
NEW_TEST = """import unittest
from pkg_rc.n import hello


class HelloTest(unittest.TestCase):
    def test_hello(self):
        self.assertEqual(hello(), 'MOVED')
"""


class RedCheckTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ, ALMNC_HOME=home.name)
        env.start()
        self.addCleanup(env.stop)
        self.home = Path(home.name)
        repo = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(repo.cleanup)
        self.repo = Path(repo.name)
        self.git("init", "-q")
        self.git("config", "core.autocrlf", "false")
        self.write("src/pkg_rc/__init__.py", "")
        self.write("src/pkg_rc/m.py", BUGGY)
        self.write(".gitignore", "__pycache__/\n")
        self.base = self.commit("base")

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
                              cwd=str(self.repo), capture_output=True, text=True, check=True)

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)

    def read(self, rel):
        with open(self.repo / rel, encoding="utf-8", newline="") as stream:
            return stream.read()

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD").stdout.strip()

    def status(self):
        return self.git("status", "--porcelain").stdout

    def check(self, args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = ins.red_check(args, cwd=str(self.repo))
        return code, out.getvalue()

    def record(self, sha):
        return self.home / "reviews" / (sha + ".red")

    def fix_with_test(self):
        self.write("src/pkg_rc/m.py", FIXED)
        self.write("tests/test_m.py", ADD_TEST)
        return self.commit("fix add")

    def test_a_fix_with_a_new_test_turns_red_without_the_fix(self):
        head = self.fix_with_test()
        code, out = self.check([self.base])
        self.assertEqual(code, 0)
        self.assertIn("red-check PASS: tests failed without the fix", out)
        self.assertTrue(self.record(head).is_file())
        self.assertEqual(self.status(), "")
        self.assertEqual(self.read("src/pkg_rc/m.py"), FIXED)

    def test_a_test_that_passes_without_the_fix_is_refused(self):
        self.write("src/pkg_rc/m.py", BUGGY + "\ndef two(): return 2\n")
        self.write("tests/test_m.py", TRUE_TEST)
        head = self.commit("add two and a trivial test")
        code, out = self.check([self.base])
        self.assertEqual(code, 1)
        self.assertIn("no test failed without the fix", out)
        self.assertIn("red-check FAIL", out)
        self.assertFalse(self.record(head).exists())
        self.assertEqual(self.status(), "")
        self.assertEqual(self.read("src/pkg_rc/m.py"), BUGGY + "\ndef two(): return 2\n")

    def trivial_test_commit(self):
        self.write("src/pkg_rc/m.py", BUGGY + "\ndef two(): return 2\n")
        self.write("tests/test_m.py", TRUE_TEST)
        return self.commit("add two and a trivial test")

    def test_a_test_that_passes_without_the_fix_files_a_lesson(self):
        self.trivial_test_commit()
        with patch.object(ins, "file_lesson") as filed:
            code, _ = self.check([self.base])
        self.assertEqual(code, 1)
        note, changed = filed.call_args.args
        self.assertIn("did not test the change", note)
        self.assertIn("test_m", note)
        self.assertEqual(sorted(changed), ["src/pkg_rc/m.py", "tests/test_m.py"])

    def test_a_lesson_store_error_leaves_the_refusal_unchanged(self):
        self.trivial_test_commit()
        err = io.StringIO()
        with patch.object(ins, "file_lesson", side_effect=RuntimeError("locked")):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                code = ins.red_check([self.base], cwd=str(self.repo))
        self.assertEqual(code, 1)
        self.assertIn("lessons not filed: locked", err.getvalue())

    def test_a_docs_only_change_passes_with_a_note(self):
        self.write("README.md", "Docs.\n")
        head = self.commit("docs")
        code, out = self.check([self.base])
        self.assertEqual(code, 0)
        self.assertIn("red-check PASS: no red-check run (nothing to turn red)", out)
        self.assertTrue(self.record(head).is_file())

    def test_a_change_in_another_language_is_refused_without_a_record(self):
        self.write("src/lib.rs", "pub fn one() -> u8 { 1 }\n")
        head = self.commit("rust")
        code, out = self.check([self.base])
        self.assertEqual(code, 1)
        self.assertIn("red-check FAIL: cannot red-check .rs changes; run that project's tests at "
                      f"{self.base} and HEAD by hand", out)
        self.assertFalse(self.record(head).exists())

    def test_foreign_names_the_diff_quotes_or_splits_are_refused(self):
        for name in ("é.rs", "UP.RS", "my file.rs"):
            with self.subTest(name=name):
                self.write(f"src/{name}", "x\n")
                head = self.commit("foreign " + name)
                code, out = self.check([self.base])
                self.assertEqual(code, 1)
                self.assertIn("cannot red-check", out)
                self.assertFalse(self.record(head).exists())
                self.git("reset", "-q", "--hard", self.base)

    def test_a_python_change_mixed_with_another_language_is_refused(self):
        self.fix_with_test()
        self.write("web/app.ts", "export const one = 1;\n")
        self.write("web/main.go", "package main\n")
        head = self.commit("mixed")
        code, out = self.check([self.base])
        self.assertEqual(code, 1)
        self.assertIn("cannot red-check .go, .ts changes", out)
        self.assertFalse(self.record(head).exists())

    def test_a_source_change_without_a_test_is_refused(self):
        self.write("src/pkg_rc/m.py", FIXED)
        head = self.commit("fix")
        code, _ = self.check([self.base])
        self.assertEqual(code, 1)
        self.assertFalse(self.record(head).exists())

    def test_an_unknown_base_is_refused(self):
        head = self.fix_with_test()
        code, _ = self.check(["0" * 40])
        self.assertEqual(code, 1)
        self.assertFalse(self.record(head).exists())

    def test_a_dirty_worktree_is_refused(self):
        head = self.fix_with_test()
        self.write("scratch.txt", "untracked\n")
        code, _ = self.check([self.base])
        self.assertEqual(code, 1)
        self.assertFalse(self.record(head).exists())
        self.assertTrue((self.repo / "scratch.txt").is_file())

    def rename_source(self):
        self.git("rm", "-q", "src/pkg_rc/m.py")
        self.write("src/pkg_rc/n.py", NEW_SOURCE)
        self.write("tests/test_n.py", NEW_TEST)
        return self.commit("move m to n")

    def test_a_source_absent_from_one_side_leaves_the_tree_clean(self):
        self.rename_source()
        code, _ = self.check([self.base])
        self.assertEqual(code, 0)
        self.assertEqual(self.status(), "")
        self.assertTrue((self.repo / "src/pkg_rc/n.py").is_file())
        self.assertFalse((self.repo / "src/pkg_rc/m.py").exists())

    def test_the_tree_is_restored_when_the_test_run_raises(self):
        self.rename_source()

        def run(cmd, **kw):
            if cmd[1:3] == ["-m", "unittest"]:
                raise RuntimeError("runner died")
            return subprocess.run(cmd, **kw)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(RuntimeError):
                ins.red_check([self.base], run=run, cwd=str(self.repo))
        self.assertEqual(self.status(), "")
        self.assertTrue((self.repo / "src/pkg_rc/n.py").is_file())

    def test_a_failed_restore_exits_non_zero_with_a_message(self):
        self.fix_with_test()

        def run(cmd, **kw):
            if cmd[:3] == ["git", "checkout", "HEAD"]:
                return subprocess.CompletedProcess(cmd, 1, "", "error: pathspec did not match")
            return subprocess.run(cmd, **kw)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ins.red_check([self.base], run=run, cwd=str(self.repo))
        self.assertNotEqual(code, 0)
        self.assertTrue(err.getvalue().strip())

    def test_a_failed_base_checkout_is_refused_without_a_verdict(self):
        head = self.fix_with_test()

        def run(cmd, **kw):
            if cmd[:3] == ["git", "checkout", self.base]:
                return subprocess.CompletedProcess(cmd, 1, "", "error: checkout failed")
            return subprocess.run(cmd, **kw)
        out, err = io.StringIO(), io.StringIO()
        with patch.object(ins, "file_lesson") as filed:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = ins.red_check([self.base], run=run, cwd=str(self.repo))
        self.assertNotEqual(code, 0)
        self.assertIn("base sources could not be checked out", err.getvalue())
        self.assertNotIn("no test failed without the fix", out.getvalue())
        filed.assert_not_called()
        self.assertFalse(self.record(head).exists())
        self.assertEqual(self.status(), "")

    def test_a_failed_restore_is_reported_when_the_test_run_raises(self):
        self.fix_with_test()

        def run(cmd, **kw):
            if cmd[1:3] == ["-m", "unittest"]:
                raise RuntimeError("runner died")
            if cmd[:3] == ["git", "checkout", "HEAD"]:
                return subprocess.CompletedProcess(cmd, 1, "", "error: restore failed")
            return subprocess.run(cmd, **kw)
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            with self.assertRaises(RuntimeError):
                ins.red_check([self.base], run=run, cwd=str(self.repo))
        self.assertIn("Could not restore the tree", err.getvalue())


class CitedSourcesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, ALMNC_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(tmp.name)
        self.line = "INSPECT example/app#7 " + "a" * 40 + " " + "b" * 40
        (self.root / "reviews").mkdir()
        (self.root / "reviews" / ("b" * 40 + ".red")).write_text("red", encoding="utf-8")
        patcher = patch.object(ins, "changed_files", lambda base, head, cwd=None: ["a.py"])
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_record(self, calls, sources):
        messages = [{"role": "user", "content": self.line}]
        for number, (name, tool_input, content, is_error) in enumerate(calls):
            ident = "t%d" % number
            messages.append({"role": "assistant", "content": [{"type": "tool_use", "id": ident, "name": name, "input": tool_input}]})
            messages.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": ident, "content": content, "is_error": is_error}]})
        transcript = self.root / "t.jsonl"
        transcript.write_text("\n".join(json.dumps({"message": m}) for m in messages))
        report = json.dumps(dict(request=self.line, verdict="PASS", findings=[], sources=sources))
        ins.record({"agent_id": "t", "agent_transcript_path": str(transcript), "cwd": str(self.root)}, self.line, report)

    def test_read_path_is_compared_normalized(self):
        target = str(self.root / "sub" / "a.py")
        cited = str(self.root / "sub" / "x" / ".." / "a.py").replace("\\", "/")
        if os.name == "nt":
            cited = cited.swapcase()
        with patch.object(ins, "changed_files", lambda base, head, cwd=None: ["sub/a.py"]):
            self.run_record([("Read", {"file_path": target}, "text", False)], [cited])

    def test_grep_match_counts_as_read(self):
        target = str(self.root / "a.py")
        other = str(self.root / "b.py")
        self.run_record([("Grep", {"pattern": "x"}, "Found 2 files\n%s\n%s" % (target, other), False)], [target, other])
        self.run_record([("Grep", {"pattern": "x", "output_mode": "content"}, "%s:12:x = 1\n%s-13-y = 2" % (target, target), False)], [target])

    def test_grep_without_match_or_with_error_does_not_count(self):
        target = str(self.root / "a.py")
        for content, is_error in (("No matches found", False), (target, True)):
            with self.assertRaises(ValueError):
                self.run_record([("Grep", {"pattern": "x"}, content, is_error)], [target])

    def test_rejection_lists_the_unmatched_paths(self):
        read = str(self.root / "a.py")
        with self.assertRaises(ValueError) as caught:
            self.run_record([("Read", {"file_path": read}, "text", False)], [read, "ghost.py"])
        self.assertIn("ghost.py", str(caught.exception))
        self.assertNotIn(read, str(caught.exception))


class OtherRepoReviewTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, ALMNC_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.home = Path(tmp.name) / "home"
        (self.home).mkdir()
        os.environ["ALMNC_HOME"] = str(self.home)
        (self.home / "reviews").mkdir()
        self.repo = Path(tmp.name) / "other"
        self.session_repo = Path(tmp.name) / "session"
        for folder in (self.repo, self.session_repo):
            folder.mkdir()
            self.git(folder, "init", "-q")
        (self.repo / "a.py").write_text("x = 1\n", encoding="utf-8")
        self.base = self.commit("base")
        (self.repo / "a.py").write_text("x = 2\n", encoding="utf-8")
        self.head = self.commit("change")
        (self.session_repo / "s.py").write_text("", encoding="utf-8")
        self.commit("session", self.session_repo)
        (self.home / "reviews" / (self.head + ".red")).write_text("red", encoding="utf-8")
        self.root = Path(tmp.name)

    def git(self, folder, *args):
        return subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
                              cwd=str(folder), capture_output=True, text=True, check=True)

    def commit(self, message, folder=None):
        folder = folder or self.repo
        self.git(folder, "add", "-A")
        self.git(folder, "commit", "-q", "-m", message)
        return self.git(folder, "rev-parse", "HEAD").stdout.strip()

    def handback(self, base, head, worktree):
        line = f"REVIEW {base} {head}"
        report = json.dumps(dict(request=line, verdict="PASS", findings=[], sources=[str(self.repo / "a.py")]))
        brief = line + ("\nWorktree " + str(worktree) if worktree else "") + "\nPacket"
        messages = [
            {"role": "user", "content": brief},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "r1", "name": "Read", "input": {"file_path": str(self.repo / "a.py")}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "r1", "content": "x = 2"}]},
        ]
        transcript = self.root / "agent.jsonl"
        transcript.write_text("\n".join(json.dumps({"message": m}) for m in messages), encoding="utf-8")
        ins.hook(dict(session_id="s", cwd=str(self.session_repo), agent_type="almnc:reviewer", agent_id="r",
                      agent_transcript_path=str(transcript), tool_name="SubagentHandback", tool_input={"message": report}))

    def test_handback_uses_the_worktree_named_in_the_brief(self):
        self.handback(self.base[:7], self.head[:7], self.repo)
        self.assertTrue(ins.has_review_pass(self.head))

    def test_commits_found_nowhere_refuse_and_name_the_repo_searched(self):
        with self.assertRaises(ValueError) as caught:
            self.handback(self.base[:7], self.head[:7], None)
        self.assertIn(str(self.session_repo), str(caught.exception))
        self.assertIn("Worktree", str(caught.exception))

    def dispatch(self, worktree):
        prompt = f"REVIEW {self.base[:7]} {self.head[:7]}\nWorktree {worktree}\nPacket"
        ins.hook(dict(session_id="s", cwd=str(self.session_repo), tool_name="Agent",
                      tool_input={"subagent_type": "almnc:reviewer", "prompt": prompt}))

    def test_dispatch_checks_the_red_record_in_the_named_worktree(self):
        self.dispatch(self.repo)

    def test_dispatch_refuses_when_the_named_worktree_has_no_red_record(self):
        (self.home / "reviews" / (self.head + ".red")).unlink()
        with self.assertRaises(ins.NoRedRecord):
            self.dispatch(self.repo)

    def test_delivered_uses_the_worktree_named_in_the_brief(self):
        self.handback(self.base[:7], self.head[:7], self.repo)
        event = dict(session_id="s", cwd=str(self.session_repo), agent_type="almnc:reviewer", agent_id="r",
                     agent_transcript_path=str(self.root / "agent.jsonl"))
        self.assertTrue(ins.delivered(event, f"REVIEW {self.base[:7]} {self.head[:7]}"))

    def test_named_worktree_is_none_when_the_transcript_is_unreadable(self):
        missing = dict(agent_transcript_path=str(self.root / "missing.jsonl"))
        self.assertIsNone(ins.named_worktree(missing))
        broken = self.root / "broken.jsonl"
        broken.write_text("not json\n", encoding="utf-8")
        self.assertIsNone(ins.named_worktree(dict(agent_transcript_path=str(broken))))

    def test_brief_worktree_reads_a_windows_path_with_a_space_and_crlf(self):
        brief = "REVIEW a b\r\nWorktree C:\\path with space\r\nPacket\r\n"
        self.assertEqual(ins.brief_worktree(brief), "C:\\path with space")
