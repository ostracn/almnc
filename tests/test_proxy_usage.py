import copy
import os
import tempfile
import time
import unittest
from unittest import mock

from helpers import Rig, sse

from getalmnc.store import State

SUB = {"x-claude-code-agent-id": "a1", "x-claude-code-request-class": "subagent"}
TOOLS = [{"name": "Bash", "description": "run", "input_schema": {"type": "object"}}]
FIRST = {"role": "user", "content": [{"type": "text", "text": "check the build"}]}
CALL = {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]}
RESULT = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}


def body(messages):
    return {"model": "claude-test", "tools": TOOLS, "messages": copy.deepcopy(messages)}


class Case(unittest.TestCase):
    def setUp(self):
        self.state = State(os.path.join(tempfile.mkdtemp(prefix="almnc-usage-"), "state.db"))
        self.rig = Rig(state=self.state)
        self.addCleanup(self.rig.close)

    def runs(self):
        rows = self.state.run("select key from state where key like 'runusage:%'")
        return [self.state.get(r["key"]) for r in rows]

    def reply(self, usage):
        self.rig.upstream.respond = lambda req: (200, {"content-type": "text/event-stream"}, sse(usage=usage))


class SubLaneTest(Case):
    def test_sub_agent_request_records_run_usage(self):
        self.rig.messages(body([FIRST, CALL, RESULT]), extra=SUB)
        self.rig.records()
        (run,) = self.runs()
        self.assertEqual((run["requests"], run["cache_read"], run["tools"]), (1, 70, {"Bash": 1}))
        self.assertEqual(run["task"], "check the build")

    def test_failure_in_usage_does_not_break_the_request(self):
        with mock.patch("getalmnc.usage.record", side_effect=RuntimeError("boom")):
            status, _, _ = self.rig.messages(body([FIRST]), extra=SUB)
            records = self.rig.records()
        self.assertEqual(status, 200)
        self.assertTrue(any(r.get("kind") == "error" and "usage" in r["where"] for r in records))


class MainLaneTest(Case):
    def test_cache_break_is_logged_on_the_main_lane(self):
        self.reply({"input_tokens": 1, "cache_creation_input_tokens": 5000, "cache_read_input_tokens": 0})
        self.rig.messages(body([FIRST]))
        self.reply({"input_tokens": 1, "cache_creation_input_tokens": 10, "cache_read_input_tokens": 1000})
        self.rig.messages(body([FIRST, CALL, RESULT]))
        first, second = [r for r in self.rig.records() if r.get("kind") == "messages"]
        self.assertNotIn("cache_break", first)
        self.assertEqual(second["cache_break"], 4000)

    def test_window_tokens_are_added(self):
        self.rig.messages(body([FIRST]))
        self.rig.records()
        self.assertEqual(self.state.get("window:main")["tokens"], 105)

    def seed_over_pace(self):
        now = time.time()
        self.state.put("window:main", {"start": now - 600, "tokens": 900, "hit_limit": False})
        self.state.put("windows:main", [{"start": now - 20000, "tokens": 1000, "hit_limit": True}])

    def test_forecast_goes_on_the_last_user_message_only(self):
        self.seed_over_pace()
        messages = [FIRST, CALL, RESULT]
        self.rig.messages(body(messages))
        sent = self.rig.sent()
        self.assertIn("[usage]", str(sent["messages"][-1]))
        self.assertEqual(sent["messages"][:-1], messages[:-1])

    def test_no_forecast_when_under_pace(self):
        self.rig.messages(body([FIRST]))
        self.assertEqual(self.rig.sent(), body([FIRST]))

    def test_no_forecast_on_a_sub_agent(self):
        self.seed_over_pace()
        self.rig.messages(body([FIRST]), extra=SUB)
        self.assertEqual(self.rig.sent(), body([FIRST]))

    def test_forecast_failure_sends_the_request_as_is(self):
        self.seed_over_pace()
        with mock.patch("getalmnc.usage.forecast", side_effect=RuntimeError("boom")):
            status, _, _ = self.rig.messages(body([FIRST]))
            records = self.rig.records()
        self.assertEqual(status, 200)
        self.assertEqual(self.rig.sent(), body([FIRST]))
        self.assertTrue(any(r.get("kind") == "error" and "usage" in r["where"] for r in records))


if __name__ == "__main__":
    unittest.main()
