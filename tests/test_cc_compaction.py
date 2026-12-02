import copy
import json
import unittest

import test_compact as base
from getalmnc import compact
from getalmnc.config import DEFAULTS

CLEARED = "[Old tool result content cleared]"
SUMMARY_PROMPT = ("Your task is to create a detailed summary of the conversation so far, paying close attention "
                  "to the user's explicit requests and your previous actions.")
SUB = {"x-claude-code-agent-id": "a1"}
SUB_THREAD = {"x-claude-code-agent-id": "a1", "x-claude-code-request-class": "subagent"}
FORK = {"x-claude-code-agent-id": "f1", "x-claude-code-agent-type": "fork", "x-claude-code-request-class": "subagent"}


def sent_results(messages):
    return base.results(messages)


def result_len(messages, index):
    return len(base.results(messages)[index]["content"])


class QuietCase(base.LayerCase):
    trigger = 10 ** 9

    def setUp(self):
        super().setUp()
        self.rig.cfg["compaction"].update(window_share=0, stub_tokens=0, sub_stub_tokens=0, agent_stub_tokens=0)

    def go(self, messages, extra=None, tools=None):
        self.rig.messages(base.body(copy.deepcopy(messages), tools), extra=extra)
        return self.rig.sent()["messages"]

    def go_cold(self, messages, extra=None):
        lane = self.rig.records()[-1]["lane"]
        self.rig.proxy.last_seen[lane] -= 3700
        return self.go(marked(messages, "5m"), extra=extra)


class AgeStubTest(QuietCase):
    def test_the_config_keys_default_to_1000_tokens_and_3_calls(self):
        self.assertEqual(DEFAULTS["compaction"]["stub_over_tokens"], 1000)
        self.assertEqual(DEFAULTS["compaction"]["stub_after_calls"], 3)

    def test_a_large_result_is_stubbed_once_three_later_calls_exist(self):
        messages = base.long_turn(6, size=3100)
        sent = self.go(messages)
        self.assertEqual(base.stubbed(sent), ["u0", "u1", "u2"])
        self.assertEqual(sent_results(sent)[0]["content"], compact.STUB_RAW.format(n=result_len(messages, 0), id="u0"))
        self.assertEqual(json.dumps(sent_results(sent)[3:]), json.dumps(sent_results(messages)[3:]))

    def test_it_waits_for_the_third_later_call(self):
        self.assertEqual(base.stubbed(self.go(base.long_turn(3, size=3100))), [])

    def test_a_result_of_1000_tokens_or_less_is_never_stubbed(self):
        sent = self.go(base.long_turn(12, size=2997))
        self.assertEqual(len(base.results(sent)[0]["content"]), 3000)
        self.assertEqual(base.stubbed(sent), [])

    def test_a_sub_agent_is_stubbed_the_same_way(self):
        sent = self.go(base.long_turn(6, size=3100), extra=SUB)
        self.assertEqual(base.stubbed(sent), ["u0", "u1", "u2"])

    def test_a_stub_stays_byte_identical_and_nothing_before_the_next_one_changes(self):
        first = self.go(marked(base.long_turn(6, size=3100), "5m"))
        second = self.go_cold(base.long_turn(8, size=3100))
        self.assertEqual(base.stubbed(second), ["u0", "u1", "u2", "u3", "u4"])
        edge = next(i for i, m in enumerate(second) if any(b.get("tool_use_id") == "u3" for b in compact.rq.blocks(m)))
        self.assertEqual(json.dumps(second[:edge]), json.dumps(first[:edge]))
        self.assertEqual(first[edge]["content"][0]["content"].startswith("r3 "), True)


def marked(messages, ttl):
    out = copy.deepcopy(messages)
    for message in out:
        for block in message["content"]:
            block.pop("cache_control", None)
    out[0]["content"][-1]["cache_control"] = {"type": "ephemeral", "ttl": ttl}
    return out


class ColdStubTest(QuietCase):
    def request(self, messages, ttl, extra=None, idle=0, tools=None):
        if idle:
            lane = self.rig.records()[-1]["lane"]
            self.rig.proxy.last_seen[lane] -= idle
        return self.go(marked(messages, ttl), extra=extra, tools=tools)

    def test_a_warm_request_changes_nothing_before_its_new_tail(self):
        first = self.request(base.long_turn(3, size=3100), "1h")
        second = self.request(base.long_turn(6, size=3100), "1h", idle=600)
        self.assertEqual(json.dumps(second[:len(first)]), json.dumps(first))
        self.assertEqual(base.stubbed(second), [])

    def test_a_warm_request_stubs_a_result_in_its_new_tail_but_not_before_it(self):
        self.go(marked(base.long_turn(2, size=3100), "1h"))
        second = self.request(base.long_turn(7, size=3100), "1h")
        self.assertEqual(base.stubbed(second), ["u2", "u3"])

    def test_a_gap_of_600_seconds_is_warm_for_the_main_thread_and_cold_for_a_sub_agent(self):
        self.request(base.long_turn(3, size=3100), "1h")
        main = self.request(base.long_turn(6, size=3100), "1h", idle=600)
        self.assertEqual(base.stubbed(main), [])
        self.request(base.long_turn(3, size=3100), "5m", extra=SUB_THREAD)
        sub = self.request(base.long_turn(6, size=3100), "5m", extra=SUB_THREAD, idle=600)
        self.assertEqual(base.stubbed(sub), ["u0", "u1", "u2"])

    def test_a_main_thread_gap_past_an_hour_is_cold(self):
        self.request(base.long_turn(3, size=3100), "1h")
        second = self.request(base.long_turn(6, size=3100), "1h", idle=3700)
        self.assertEqual(base.stubbed(second), ["u0", "u1", "u2"])

    def test_stubs_already_decided_stay_stubbed_byte_for_byte_on_a_warm_request(self):
        first = self.request(base.long_turn(6, size=3100), "1h")
        second = self.request(base.long_turn(8, size=3100), "1h", idle=60)
        self.assertEqual(base.stubbed(first), ["u0", "u1", "u2"])
        self.assertEqual(base.stubbed(second), ["u0", "u1", "u2"])
        self.assertEqual(json.dumps(second[:len(first)]), json.dumps(first))

    def test_a_fork_does_not_stub_what_its_parent_sent_raw(self):
        parent = self.request(base.long_turn(3, size=3100), "1h")
        fork = self.request(base.long_turn(6, size=3100), "1h", extra=FORK)
        self.assertEqual(json.dumps(fork[:len(parent)]), json.dumps(parent))

    def test_the_stub_points_at_memory_read_only_when_the_request_has_that_tool(self):
        with_tool = self.go(base.long_turn(6, size=3100))
        self.assertEqual(sent_results(with_tool)[0]["content"], compact.STUB_RAW.format(n=3103, id="u0"))
        without = self.go(base.long_turn(6, size=3100), extra=SUB_THREAD, tools=[base.BASH])
        self.assertEqual(sent_results(without)[0]["content"], compact.STUB.format(n=3103))


class OwnPassesOffTest(base.LayerCase):
    trigger = 2000

    def setUp(self):
        super().setUp()
        cfg = self.rig.cfg["compaction"]
        cfg.update(window_share=0.01, stub_tokens=1000, sub_stub_tokens=500, agent_stub_tokens=800, keep_results=4)
        self.rig.cfg["routing"]["windows"]["m"] = 30000

    def test_the_threshold_stub_and_the_summary_do_not_run_on_the_main_thread(self):
        messages = base.long_turn(20, size=2500)
        self.rig.messages(base.body(copy.deepcopy(messages)))
        self.assertEqual(json.dumps(self.rig.sent()["messages"]), json.dumps(messages))

    def test_the_threshold_stub_does_not_run_on_a_sub_agent(self):
        messages = base.long_turn(20, size=2500)
        self.rig.messages(base.body(copy.deepcopy(messages)), extra=SUB)
        self.assertEqual(json.dumps(self.rig.sent()["messages"]), json.dumps(messages))


class ClearedMarkerTest(QuietCase):
    def messages(self, cleared=(0,), n=2):
        return base.long_turn(n, special={i: {"content": CLEARED} for i in cleared})

    def go_saved(self, messages, extra=None):
        lanes, has_raw = [], self.memory.has_raw
        self.memory.has_raw = lambda lane, uid: (lanes.append(lane), has_raw(lane, uid))[1]
        self.go(messages, extra=extra)
        self.memory.has_raw = has_raw
        for block in sent_results(messages) if lanes else []:
            self.memory.save_raw(lanes[0], block["tool_use_id"], "the real result of " + block["tool_use_id"])
        return self.go_cold(messages, extra=extra)

    def test_the_marker_becomes_the_memory_read_stub_for_its_own_id(self):
        sent = self.go_saved(self.messages((0, 1)))
        for i in (0, 1):
            content = sent_results(sent)[i]["content"]
            self.assertTrue(content.startswith("[Almnc removed"))
            self.assertIn(f'memory_read tool: {{"result": "u{i}"}}', content)
            self.assertNotEqual(content, CLEARED)

    def test_the_same_bytes_go_out_on_every_request(self):
        first = self.go_saved(self.messages((0,), 2))
        second = self.go_saved(self.messages((0,), 3))
        self.assertEqual(json.dumps(sent_results(first)[0]), json.dumps(sent_results(second)[0]))

    def test_only_an_exact_marker_is_rewritten(self):
        messages = base.long_turn(2, special={0: {"content": CLEARED + " and more"}, 1: {"content": [{"type": "text", "text": CLEARED}]}})
        sent = self.go(messages)
        self.assertEqual(json.dumps(sent_results(sent)), json.dumps(sent_results(messages)))

    def test_a_sub_agent_gets_the_same_rewrite(self):
        sent = self.go_saved(self.messages((0,)), extra=SUB)
        self.assertIn('memory_read tool: {"result": "u0"}', sent_results(sent)[0]["content"])

    def test_the_stub_names_the_saved_size_not_the_marker_length(self):
        lanes, has_raw = [], self.memory.has_raw
        self.memory.has_raw = lambda lane, uid: (lanes.append(lane), has_raw(lane, uid))[1]
        self.go(self.messages((0,)))
        self.memory.has_raw = has_raw
        self.memory.save_raw(lanes[0], "u0", "x" * 9000, cleaned=True)
        sent = self.go_cold(self.messages((0,)))
        self.assertIn("(9000 characters)", sent_results(sent)[0]["content"])

    def test_a_marker_with_no_saved_raw_is_left_alone_and_nothing_is_saved(self):
        sent = self.go(self.messages((0,)))
        self.assertEqual(sent_results(sent)[0]["content"], CLEARED)
        self.assertIsNone(self.memory.raw("u0"))


class SummaryHintTest(QuietCase):
    def last_text(self, sent):
        return "\n".join(b.get("text", "") for b in compact.rq.blocks(sent[-1]))

    def test_a_summary_request_ends_with_one_line_naming_the_memory_tools(self):
        sent = self.rig_send(SUMMARY_PROMPT)
        text = self.last_text(sent)
        self.assertIn(SUMMARY_PROMPT, text)
        tail = text.rstrip().splitlines()[-1]
        self.assertIn("memory_read", tail)
        self.assertIn("memory_search", tail)
        self.assertEqual(text.count("memory_search"), 1)

    def test_an_ordinary_request_gets_no_hint(self):
        self.assertNotIn("memory_search", self.last_text(self.rig_send("Please fix the importer")))

    def test_a_sub_agent_summary_request_gets_the_hint_too(self):
        text = self.last_text(self.go(base.history(2, last=SUMMARY_PROMPT), extra=SUB))
        self.assertEqual(text.count("memory_search"), 1)

    def rig_send(self, last):
        return self.go(base.history(2, last=last))


if __name__ == "__main__":
    unittest.main()
