import contextlib
import io
import types
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getalmnc import cli
from getalmnc import inspection as ins
from getalmnc import report

HOOKS = Path(ins.__file__).parent / "bundle" / "almnc" / "hooks" / "hooks.json"
BASE, HEAD = "a" * 40, "b" * 40
FINDING = {"path": "src/x.py", "line": 3, "issue": "returns the wrong value"}


class Contract:
    agent_type = ""
    prefix = ""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, ALMNC_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(tmp.name)
        self.base, self.head = BASE, HEAD
        self.changed = ["src/x.py"]
        patcher = patch.object(ins, "changed_files", lambda base, head, cwd=None: list(self.changed))
        patcher.start()
        self.addCleanup(patcher.stop)

    def line(self):
        return f"{self.prefix} {self.base} {self.head}"

    def red(self, sha=HEAD):
        (self.root / "reviews").mkdir(exist_ok=True)
        (self.root / "reviews" / (sha + ".red")).write_text("red", encoding="utf-8")

    def record_path(self, sha=HEAD):
        return self.root / "reviews" / sha

    def stored(self):
        return json.loads(self.record_path().read_text(encoding="utf-8"))

    def run_agent(self, verdict="PASS", sources=None, request=None, agent_type=None, prompt=None, findings=None, report=None, read="src/x.py", cwd=None, tool="Read", handback=False, closing=None, active=False):
        line = self.line()
        if report is None:
            report = dict(request=request or line, verdict=verdict, findings=[] if findings is None else findings,
                          sources=[read] if sources is None else sources)
        transcript = self.root / "rev.jsonl"
        messages = [
            {"role": "user", "content": (line + "\nPacket") if prompt is None else prompt},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "read1", "name": "Grep" if tool == "GrepFile" else tool,
                                               "input": {"file_path": read} if tool == "Read" else {"pattern": "x", "path": read} if tool == "GrepFile" else {"pattern": "x"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "read1",
                                          "content": "file contents" if tool == "Read" else "12:    def x():" if tool == "GrepFile" else read}]},
        ]
        transcript.write_text("\n".join(json.dumps({"message": m}) for m in messages))
        text = report if isinstance(report, str) else json.dumps(report)
        event = dict(session_id="session", agent_type=agent_type or self.agent_type, agent_id="rev", agent_transcript_path=str(transcript), cwd=cwd)
        if handback:
            ins.hook(dict(event, hook_event_name="PreToolUse", tool_name="SubagentHandback", tool_input={"message": text}))
        ins.hook(dict(event, hook_event_name="SubagentStop", stop_hook_active=active, last_assistant_message=text if closing is None else closing))

    def passed(self):
        return ins.has_review_pass(HEAD)

    def logged(self):
        return report.recent_errors(report.Log(self.root / "logs" / "requests.jsonl"))

    def logged_codes(self):
        return sorted(r["where"] for r in self.logged())

    def test_a_stop_with_no_verdict_is_refused_and_logged(self):
        self.red()
        with self.assertRaises(ValueError) as caught:
            self.run_agent(report="Done.")
        self.assertEqual(str(caught.exception), "No verdict delivered: call SubagentHandback with your JSON verdict.")
        self.assertEqual(self.logged_codes(), ["INSP-NO-VERDICT"])
        self.assertIn(self.agent_type, self.logged()[0]["error"])
        self.assertIn(self.prefix, self.logged()[0]["error"])

    def test_a_second_stop_with_no_verdict_is_let_through_and_logged(self):
        self.red()
        self.run_agent(report="Done.", active=True)
        self.assertEqual(self.logged_codes(), ["INSP-NO-VERDICT"])

    def test_a_second_stop_with_a_bad_report_is_let_through_and_logged_once(self):
        self.red()
        self.run_agent(report="{not json", active=True)
        self.assertEqual(self.logged_codes(), ["INSP-INCOMPLETE"])

    def test_a_second_stop_with_a_pass_and_no_red_record_is_let_through_and_logged_once(self):
        self.run_agent(active=True)
        self.assertEqual(self.logged_codes(), ["INSP-NO-RED-RECORD"])

    def test_main_prints_the_no_verdict_message_and_exits_2(self):
        err = io.StringIO()
        with patch.object(ins, "hook", side_effect=ins.NoVerdict(ins.NO_VERDICT)), patch.object(ins.sys, "stdin", io.StringIO("{}")), \
                contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as caught:
            ins.main()
        self.assertEqual((caught.exception.code, err.getvalue().strip()),
                         (2, "No verdict delivered: call SubagentHandback with your JSON verdict."))

    def test_a_missing_red_record_is_logged_and_tells_the_agent_to_hand_back_a_fail(self):
        with self.assertRaises(ValueError) as caught:
            self.run_agent(handback=True, closing="Done.")
        self.assertIn(f"Run `almnc red-check {self.base}` first", str(caught.exception))
        self.assertIn("verdict FAIL", str(caught.exception))
        self.assertEqual(self.logged_codes(), ["INSP-NO-RED-RECORD"])

    def test_a_refused_handback_is_logged(self):
        self.red()
        with self.assertRaises(ValueError):
            self.run_agent(handback=True, verdict="MAYBE", closing="Done.")
        self.assertEqual(self.logged_codes(), ["INSP-HANDBACK-REFUSED"])

    def test_an_unreadable_request_is_logged_as_not_recorded(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.run_agent(prompt="no request line here")
        self.assertEqual(self.logged_codes(), ["INSP-NOT-RECORDED"])

    def test_main_logs_an_incomplete_inspection(self):
        with patch.object(ins.sys, "stdin", io.StringIO("not json")), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            ins.main()
        self.assertEqual(self.logged_codes(), ["INSP-INCOMPLETE"])

    def test_a_stop_with_a_bad_report_is_logged_once_as_incomplete(self):
        self.red()
        with self.assertRaises(ValueError):
            self.run_agent(report="{}")
        self.assertEqual(self.logged_codes(), ["INSP-INCOMPLETE"])

    def test_an_indexing_failure_is_logged(self):
        self.red()
        (self.root / "almnc.db").write_text("", encoding="utf-8")
        with patch("getalmnc.store.Store", side_effect=RuntimeError("no database")), contextlib.redirect_stderr(io.StringIO()):
            self.run_agent()
        self.assertEqual(self.logged_codes(), ["INSP-NOT-INDEXED"])

    def test_a_lesson_failure_is_logged(self):
        with patch.object(ins, "file_lesson", side_effect=RuntimeError("boom")), contextlib.redirect_stderr(io.StringIO()):
            self.run_agent(verdict="FAIL", findings=[FINDING])
        self.assertEqual(self.logged_codes(), ["INSP-LESSON-FAILED"])

    def test_a_handback_records_and_the_closing_text_does_not_error(self):
        self.red()
        self.run_agent(handback=True, closing="Done.")
        self.assertEqual(self.stored(), {"count": 1, "verdict": "PASS", "findings_files": [], "agent": "rev"})

    def test_a_rejected_handback_raises(self):
        with self.assertRaisesRegex(ValueError, "red-check"):
            self.run_agent(handback=True, closing="Done.")

    def test_a_stop_with_no_report_and_no_record_raises(self):
        self.red()
        with self.assertRaises(ValueError):
            self.run_agent(report="Done.")

    def test_a_fail_whose_head_cannot_be_resolved_is_refused_not_dropped(self):
        self.head = "b" * 7
        with self.assertRaisesRegex(ValueError, "Cannot resolve the head commit"):
            self.run_agent(verdict="FAIL", findings=[FINDING], cwd=str(self.root))

    def test_pass_writes_a_json_record_with_count_verdict_files_and_agent(self):
        self.red()
        self.run_agent()
        self.assertEqual(self.stored(), {"count": 1, "verdict": "PASS", "findings_files": [], "agent": "rev"})
        self.assertTrue(self.passed())

    def test_fail_writes_a_record_listing_the_files_of_its_findings(self):
        self.run_agent(verdict="FAIL", findings=[FINDING, dict(FINDING, line=9), dict(FINDING, path="src/y.py")])
        stored = self.stored()
        self.assertEqual((stored["count"], stored["verdict"], sorted(stored["findings_files"])), (1, "FAIL", ["src/x.py", "src/y.py"]))
        self.assertFalse(self.passed())

    def test_a_later_fail_replaces_an_earlier_pass_and_a_later_pass_replaces_a_fail(self):
        self.red()
        self.run_agent()
        self.run_agent(verdict="FAIL", findings=[FINDING])
        self.assertFalse(self.passed())
        self.run_agent()
        self.assertTrue(self.passed())

    def test_short_head_is_resolved_to_the_full_sha(self):
        self.red()
        self.head = "b" * 9
        with patch.object(ins, "full_sha", lambda sha, cwd=None: HEAD if sha == "b" * 9 else sha):
            self.run_agent()
        self.assertTrue(self.passed())

    def test_unresolvable_short_head_writes_nothing(self):
        self.red()
        self.head = "b" * 9
        with patch.object(ins, "full_sha", lambda sha, cwd=None: sha):
            with self.assertRaisesRegex(ValueError, "full SHA"):
                self.run_agent()
        self.assertFalse(self.passed())

    def test_pass_without_a_red_record_is_refused(self):
        with self.assertRaisesRegex(ValueError, "red-check"):
            self.run_agent()
        self.assertFalse(self.record_path().exists())

    def test_pass_needs_a_source_in_the_changed_files(self):
        self.red()
        self.changed = ["other.py"]
        with self.assertRaisesRegex(ValueError, "changed files"):
            self.run_agent()
        self.assertFalse(self.record_path().exists())

    def test_an_absolute_source_matches_a_repo_relative_changed_path_at_a_path_boundary(self):
        self.red()
        repo = self.root / "repo"
        repo.mkdir()
        self.run_agent(read=str(repo / "src" / "x.py"), cwd=str(repo))
        self.assertTrue(self.passed())
        self.record_path().unlink()
        with self.assertRaisesRegex(ValueError, "changed files"):
            self.run_agent(read=str(repo / "src" / "xx.py"), cwd=str(repo))

    def test_a_short_8_3_path_source_matches_its_long_form_root(self):
        import ctypes
        if os.name != "nt":
            self.skipTest("8.3 short names are a Windows feature")
        with tempfile.TemporaryDirectory() as tmp:
            long_form = Path(tmp) / "longfoldername_root"
            long_form.mkdir()
            buf = ctypes.create_unicode_buffer(32768)
            n = ctypes.windll.kernel32.GetShortPathNameW(str(long_form), buf, len(buf))
            short_form = buf.value if n else ""
            if not short_form or short_form == str(long_form):
                self.skipTest("no distinct 8.3 short form for this path")
            self.assertEqual(ins.repo_relative(short_form + "/src/a.py", str(long_form)), "src/a.py")

    def test_an_absolute_source_in_another_checkout_does_not_match(self):
        self.red()
        repo = self.root / "repo"
        repo.mkdir()
        with self.assertRaisesRegex(ValueError, "changed files"):
            self.run_agent(read=str(self.root / "other" / "src" / "x.py"), cwd=str(repo))

    def linked_worktree(self, commit_in_worktree):
        repo = self.root / "repo"
        repo.mkdir()
        def git(cwd, *args):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                                  capture_output=True, text=True).stdout.strip()
        git(repo, "init", "-q")
        git(repo, "commit", "-q", "--allow-empty", "-m", "base")
        tree = self.root / "tree"
        git(repo, "worktree", "add", "-q", "-b", "topic", str(tree))
        if commit_in_worktree:
            git(tree, "commit", "-q", "--allow-empty", "-m", "more")
        self.head = git(tree, "rev-parse", "HEAD")
        return repo, tree

    def test_a_source_in_a_linked_worktree_at_the_head_matches_when_the_event_cwd_is_the_main_checkout(self):
        repo, tree = self.linked_worktree(False)
        self.red(self.head)
        self.run_agent(read=str(tree / "src" / "x.py"), cwd=str(repo))
        self.assertTrue(ins.has_review_pass(self.head))

    def test_a_source_in_a_linked_worktree_at_another_commit_does_not_match(self):
        repo, tree = self.linked_worktree(False)
        self.red(self.head)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "later"],
                       cwd=tree, check=True)
        with self.assertRaisesRegex(ValueError, "changed files"):
            self.run_agent(read=str(tree / "src" / "x.py"), cwd=str(repo))

    def test_findings_paths_are_stored_repo_relative(self):
        repo = self.root / "repo"
        repo.mkdir()
        spelled = [str(repo / "src" / "x.py"), "./src/y.py", "src\z.py"]
        self.run_agent(verdict="FAIL", cwd=str(repo), findings=[dict(FINDING, path=p) for p in spelled])
        self.assertEqual(self.stored()["findings_files"], ["src/x.py", "src/y.py", "src/z.py"])

    def test_the_short_head_is_resolved_in_the_event_cwd(self):
        seen = []
        self.red()
        self.head = "b" * 9
        def fake(sha, cwd=None):
            seen.append(cwd)
            return HEAD if sha == "b" * 9 else sha
        with patch.object(ins, "full_sha", fake):
            self.run_agent(cwd=str(self.root))
        self.assertIn(str(self.root), seen)

    def test_fail_needs_no_source_in_the_changed_files_and_no_red_record(self):
        self.changed = []
        self.run_agent(verdict="FAIL", findings=[FINDING])
        self.assertEqual(self.stored()["verdict"], "FAIL")

    def test_unread_source_is_refused(self):
        self.red()
        for sources in ([], ["unread.py"]):
            for verdict, findings in (("PASS", []), ("FAIL", [FINDING])):
                with self.assertRaisesRegex(ValueError, "successfully opened with Read"):
                    self.run_agent(verdict=verdict, sources=sources, findings=findings)
        self.assertFalse(self.record_path().exists())

    def test_a_source_matched_by_grep_counts_as_read(self):
        self.red()
        self.run_agent(tool="Grep")
        self.assertTrue(self.passed())

    def test_a_content_grep_of_one_file_counts_that_file_as_read(self):
        self.red()
        self.run_agent(tool="GrepFile")
        self.assertTrue(self.passed())

    def test_findings_must_be_a_list_of_path_line_issue(self):
        self.red()
        for findings in ("none", "1. text", [{"path": "a.py"}], [{"path": "a.py", "line": "3", "issue": "x"}],
                         [{"path": "a.py", "line": 3, "issue": ""}], ["a.py:3 bad"]):
            with self.subTest(findings=findings):
                with self.assertRaisesRegex(ValueError, "findings"):
                    self.run_agent(findings=findings)
        self.assertFalse(self.record_path().exists())

    def test_a_fail_must_carry_a_finding(self):
        with self.assertRaisesRegex(ValueError, "findings"):
            self.run_agent(verdict="FAIL", findings=[])

    def test_the_old_evidence_format_and_blocked_verdict_are_refused(self):
        self.red()
        with self.assertRaises(ValueError):
            self.run_agent(report=dict(request=self.line(), verdict="PASS", evidence={"behavior": "x"}, sources=["src/x.py"]))
        with self.assertRaises(ValueError):
            self.run_agent(verdict="BLOCKED")

    def test_report_for_another_request_is_refused(self):
        self.red()
        other = f"{self.prefix} {BASE} {'c' * 40}"
        with self.assertRaisesRegex(ValueError, "matching the original request"):
            self.run_agent(request=other)
        self.assertFalse(self.record_path().exists())

    def test_bad_verdict_is_refused(self):
        self.red()
        with self.assertRaises(ValueError):
            self.run_agent(verdict="MAYBE")

    def test_dispatch_without_a_request_line_is_ignored(self):
        self.red()
        self.run_agent(prompt="please review the change")
        self.assertFalse(self.record_path().exists())

    def test_other_agents_cannot_write_a_record(self):
        self.red()
        self.run_agent(agent_type="almnc:builder")
        self.assertFalse(self.record_path().exists())


class ReviewerContract(Contract, unittest.TestCase):
    agent_type = "almnc:reviewer"
    prefix = "REVIEW"

    def test_an_inspect_line_is_not_a_reviewer_request(self):
        self.red()
        self.prefix = "INSPECT example/app#7"
        self.run_agent()
        self.assertFalse(self.record_path().exists())


class InspectorContract(Contract, unittest.TestCase):
    agent_type = "almnc:inspector"
    prefix = "INSPECT example/app#7"

    def test_the_inspector_pass_also_saves_its_receipt(self):
        self.red()
        self.run_agent()
        self.assertEqual(ins.saved(self.line())["report"]["verdict"], "PASS")

    def test_the_inspector_is_refused_without_a_red_record_like_the_reviewer(self):
        with self.assertRaisesRegex(ValueError, "red-check"):
            self.run_agent()


class DispatchAskTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, ALMNC_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(tmp.name)

    def red(self):
        (self.root / "reviews").mkdir(exist_ok=True)
        (self.root / "reviews" / (HEAD + ".red")).write_text("red", encoding="utf-8")

    def dispatch(self, agent, line, count, red=True):
        import io, contextlib
        if red:
            self.red()
        out = io.StringIO()
        with patch.object(ins, "review_state", lambda head, cwd=None: count), patch.object(ins, "full_sha", lambda sha, cwd=None: sha),                 patch.object(ins, "git_out", lambda *a: types.SimpleNamespace(returncode=0)),                 patch.object(ins, "saved", side_effect=ValueError), patch.object(ins, "mode_file", lambda e: Path(tempfile.mkdtemp()) / "m.json"),                 contextlib.redirect_stdout(out):
            ins.hook(dict(hook_event_name="PreToolUse", tool_name="Agent", session_id="s", cwd=".",
                          tool_input={"subagent_type": agent, "prompt": line + "\nPacket"}))
        return out.getvalue()

    def logged(self):
        log = self.root / "logs" / "requests.jsonl"
        rows = [json.loads(row) for row in log.read_text(encoding="utf-8").splitlines()] if log.is_file() else []
        return [r for r in rows if r.get("kind") == "error"]

    def test_a_dispatch_without_a_red_record_is_refused_and_logged(self):
        for agent, line in (("almnc:reviewer", f"REVIEW {BASE} {HEAD}"), ("reviewer", f"REVIEW {BASE} {HEAD}"),
                            ("almnc:inspector", f"INSPECT example/app#7 {BASE} {HEAD}")):
            before = len(self.logged())
            with self.assertRaises(ValueError) as caught:
                self.dispatch(agent, line, 0, red=False)
            self.assertEqual(str(caught.exception),
                             f"Run `almnc red-check {BASE}` on HEAD first (the verifier does this): no red record for {HEAD[:7]}.")
            rows = self.logged()[before:]
            self.assertEqual([r["where"] for r in rows], ["INSP-NO-RED-RECORD"])
            self.assertIn(line, rows[0]["error"])

    def test_a_refused_dispatch_is_logged_once_by_main(self):
        event = {"hook_event_name": "PreToolUse", "tool_name": "Agent", "session_id": "s", "cwd": ".",
                 "tool_input": {"subagent_type": "almnc:reviewer", "prompt": f"REVIEW {BASE} {HEAD}\nPacket"}}
        with patch.object(ins, "full_sha", lambda sha, cwd=None: sha), patch.object(ins.sys, "stdin", io.StringIO(json.dumps(event))),                 contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            ins.main()
        self.assertEqual(caught.exception.code, 2)
        self.assertEqual([r["where"] for r in self.logged()], ["INSP-NO-RED-RECORD"])

    def test_a_reviewer_dispatch_never_asks_whatever_the_count(self):
        for count in (0, 1, None):
            self.assertEqual(self.dispatch("almnc:reviewer", f"REVIEW {BASE} {HEAD}", count), "")

    def test_the_inspector_is_never_asked_or_blocked_on_a_new_head(self):
        for count in (0, 1):
            self.assertEqual(self.dispatch("almnc:inspector", f"INSPECT example/app#7 {BASE} {HEAD}", count), "")

    def test_a_malformed_review_line_is_refused(self):
        with self.assertRaises(ValueError):
            self.dispatch("almnc:reviewer", "REVIEW nonsense", 0)


class RequestShapeTest(unittest.TestCase):
    def test_review_request_checks_its_shape(self):
        ins.review_request(f"REVIEW {BASE} {HEAD}")
        for bad in ("REVIEW a b", f"REVIEW {BASE}", f"REVIEW {BASE} {HEAD} extra", f"REVIEW {BASE} {'g' * 40}", f"INSPECT {BASE} {HEAD}"):
            with self.assertRaises(ValueError):
                ins.review_request(bad)

    def test_the_review_pass_command_is_gone(self):
        self.assertNotIn("review-pass", cli.COMMANDS)
        self.assertFalse(hasattr(ins, "review_pass"))
        self.assertFalse(hasattr(ins, "record_review"))
        self.assertFalse(hasattr(ins, "FIELDS"))
        self.assertNotIn("almnc review-pass", ins.NO_REVIEW)

    def test_no_review_message_names_the_count_the_question_and_the_skill(self):
        for text in ("red-check", "AskUserQuestion", "inspector", "reviewer", "almnc:pr-merge-review"):
            self.assertIn(text, ins.NO_REVIEW)
        self.assertNotIn("Run almnc:inspector on this PR, or the reviewer?", ins.NO_REVIEW)

    def test_stop_hook_is_registered_for_the_reviewer(self):
        matcher = json.loads(HOOKS.read_text(encoding="utf-8"))["hooks"]["SubagentStop"][0]["matcher"]
        for name in ("inspector", "almnc:inspector", "reviewer", "almnc:reviewer"):
            self.assertTrue(re.search(matcher, name), name)
        self.assertFalse(re.search(matcher, "builder"))


if __name__ == "__main__":
    unittest.main()
