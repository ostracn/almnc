import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from getalmanac import inspection as ins


class InspectTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, ALMANAC_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(tmp.name)
        self.args = ["ship", "example/app#7", "a"*40, "b"*40]
        self.session = {"session_id": "session"}

    def line(self, stage="primary"):
        return " ".join(["INSPECT", *self.args, stage])

    def report(self, agent="first", stage="primary", missing=None, verdict="PASS", handback=False, sources=None):
        line = self.line(stage)
        keys = ins.FIELDS[self.args[0]] | ({"challenge"} if stage == "challenge" else set())
        evidence = {k: "test_api.py::test_response verifies this behavior" for k in keys if k != missing}
        report = json.dumps(dict(request=line, verdict=verdict, evidence=evidence, sources=["test_api.py"] if sources is None else sources))
        transcript = self.root / (agent + ".jsonl")
        messages = [
            {"role": "user", "content": line+"\nPacket"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "read1", "name": "Read", "input": {"file_path": "test_api.py"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "read1", "content": "file contents"}]},
        ]
        transcript.write_text("\n".join(json.dumps({"message": m}) for m in messages))
        event = dict(self.session, agent_type="almanac:inspector", agent_id=agent,
                     agent_transcript_path=str(transcript), hook_event_name="SubagentStop",
                     last_assistant_message=report)
        if handback:
            ins.hook(dict(event, tool_name="SubagentHandback", tool_input={"message": report}))
            event["last_assistant_message"] = ""
        ins.hook(event)

    def test_report_fields_and_identity_per_mode(self):
        for mode in ins.FIELDS:
            self.args[0] = mode
            if mode == "issue":
                self.args[2:] = ["-", "-"]
            with self.assertRaises(ValueError):
                self.report(missing=next(iter(ins.FIELDS[mode])))
            self.report(handback=True)
            self.assertEqual(ins.saved(self.line())["report"]["verdict"], "PASS")

    def test_code_pass_requires_a_confirmed_source(self):
        for sources in ([], ["unread.py"]):
            with self.assertRaisesRegex(ValueError, "successfully opened"):
                self.report(sources=sources)

    def test_two_pass_needs_independent_agent_and_current_primary(self):
        self.args[0] = "two-pass"
        self.report()
        with self.assertRaises(ValueError):
            self.report(stage="challenge")
        self.report(agent="second", stage="challenge")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ins.result(self.args), 0)
            self.report(agent="third")
            self.assertEqual(ins.result(self.args), 1)
            self.args[3] = "c"*40
            self.assertEqual(ins.result(self.args), 1)

    def test_explicit_mode_and_unrelated_agents(self):
        ins.hook(dict(self.session, hook_event_name="UserPromptSubmit", prompt="/inspect review 7"))
        spawn = dict(self.session, tool_name="Agent", tool_input={"subagent_type":"almanac:inspector","prompt":self.line()})
        with self.assertRaises(ValueError):
            ins.hook(spawn)
        ins.hook(dict(spawn, tool_input={"subagent_type":"almanac:builder"}))
        self.args[0] = "review"
        spawn["tool_input"]["prompt"] = self.line()
        with patch.object(ins.subprocess, "run", return_value=Mock(returncode=0, stdout='{"url":"https://github.com/example/app/pull/7"}')):
            ins.hook(spawn)

    def test_cached_ship_resolves_current_pr_or_branch(self):
        for suffix in ("", " topic", " 7"):
            ins.hook(dict(self.session, hook_event_name="UserPromptSubmit", prompt="/inspect ship" + suffix))
            with patch.object(ins.subprocess, "run", return_value=Mock(returncode=0, stdout='{"url":"https://github.com/example/app/pull/7"}')):
                ins.enforce_delivery(self.session, "almanac inspect-merge ship example/app#7")
                with self.assertRaises(ValueError):
                    ins.enforce_delivery(self.session, "almanac inspect-merge ship wrong/app#7")

    def test_review_blocks_shipping_and_duplicate_reviewer(self):
        self.args[0] = "review"
        spawn = dict(self.session, tool_name="Agent", tool_input={"subagent_type":"almanac:inspector","prompt":self.line()})
        ins.hook(spawn)
        for command in ("gh pr merge 7", "almanac inspect-merge ship example/app#7"):
            with self.assertRaises(ValueError):
                ins.hook(dict(self.session, tool_name="Bash", tool_input={"command": command}))
        self.report()
        with self.assertRaisesRegex(ValueError, "already exists"):
            ins.hook(spawn)

    def test_delivery_cannot_switch_the_selected_pr(self):
        ins.hook(dict(self.session, hook_event_name="UserPromptSubmit", prompt="/inspect ship example/app#7"))
        for wrong in ("example/app#8", "other/app#7"):
            with self.assertRaises(ValueError):
                ins.enforce_delivery(self.session, "almanac inspect-merge ship " + wrong)
        ins.enforce_delivery(self.session, "almanac inspect-merge ship example/app#7")

    def test_ship_checks_live_identity_ci_and_head(self):
        self.report()
        pr = dict(state="OPEN", baseRefOid=self.args[2], headRefOid=self.args[3])
        def run_with(checks):
            return Mock(side_effect=[Mock(stdout=json.dumps(pr)), Mock(stdout=json.dumps(checks)), Mock(returncode=0)])
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            for checks in ([], [{"bucket":"pending"}], [{"bucket":"fail"}]):
                run = run_with(checks)
                self.assertEqual(ins.merge(self.args[:2], run), 1)
                self.assertEqual(run.call_count, 2)
            run = run_with([{"bucket":"pass"}])
            self.assertEqual(ins.merge(self.args[:2], run), 0)
            self.assertEqual(run.call_args.args[0][-3:], ["--merge","--match-head-commit",pr["headRefOid"]])
            pr["baseRefOid"] = "f"*40
            run = run_with([{"bucket":"pass"}])
            self.assertEqual(ins.merge(self.args[:2], run), 1)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(ins.merge(["review",self.args[1]], run), 2)
