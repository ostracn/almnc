import json
import unittest

from helpers import Rig

from getalmnc import compact
from getalmnc.config import DEFAULTS

TOOLS = [{"name": "Bash", "description": "run", "input_schema": {"type": "object"}}]
ROOM = 1000


def body(first, *chars):
    msgs = [{"role": "user", "content": first}]
    for n in chars:
        msgs += [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "x" * n}]
    return {"model": "m", "system": "s", "tools": TOOLS, "messages": msgs}


def summary(b):
    b["messages"][-1] = {"role": "user", "content": [{"type": "text", "text": compact.SUMMARY_TASK + " so far."}]}
    return b


class TriggerTest(unittest.TestCase):
    def setUp(self):
        self.rig = Rig(overrides={"compaction.working_tokens": ROOM})
        self.addCleanup(self.rig.close)

    def send(self, b, extra=None):
        return self.rig.messages(b, extra=extra)

    def test_the_default_working_room_is_120k(self):
        self.assertEqual(DEFAULTS["compaction"]["working_tokens"], 120000)

    def test_growth_past_the_baseline_plus_the_room_is_refused_as_too_long(self):
        self.assertEqual(self.send(body("q", 3000))[0], 200)
        self.assertEqual(self.send(body("q", 3000, 1500))[0], 200)
        status, _, data = self.send(body("q", 3000, 1500, 3000))
        self.assertEqual(status, 400)
        err = json.loads(data)["error"]
        self.assertEqual(err["type"], "invalid_request_error")
        self.assertRegex(err["message"], r"^prompt is too long: \d+ tokens > \d+ maximum$")
        self.assertEqual(len(self.rig.upstream.requests), 2)

    def test_the_first_request_sets_the_baseline_however_large(self):
        self.assertEqual(self.send(body("q", 90000))[0], 200)

    def test_the_summary_request_always_passes(self):
        self.send(body("q", 10))
        self.assertEqual(self.send(summary(body("q", 10, 9000, 9000)))[0], 200)

    def test_a_smaller_request_lowers_the_baseline(self):
        self.send(body("q", 9000))
        self.send(body("q", 10))
        self.assertEqual(self.send(body("q", 10, 3500))[0], 400)

    def test_sub_agents_are_left_to_their_own_window(self):
        sub = {"x-claude-code-agent-id": "a1", "x-claude-code-request-class": "subagent"}
        self.send(body("q", 10), sub)
        self.assertEqual(self.send(body("q", 10, 9000), sub)[0], 200)

    def test_a_working_room_of_zero_turns_it_off(self):
        self.rig.cfg["compaction"]["working_tokens"] = 0
        self.send(body("q", 10))
        self.assertEqual(self.send(body("q", 10, 9000))[0], 200)
        self.assertEqual(len(self.rig.upstream.requests), 2)

    def test_it_is_off_with_compaction(self):
        self.rig.cfg["compaction"]["enabled"] = False
        self.send(body("q", 10))
        self.assertEqual(self.send(body("q", 10, 9000))[0], 200)


if __name__ == "__main__":
    unittest.main()
