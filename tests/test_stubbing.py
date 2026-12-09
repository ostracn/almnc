import copy
import json
import os
import tempfile
import time
import unittest

from helpers import Rig, SESSION, human, sse
from test_keepalive import Clock, Timer, TOKEN

from getalmnc import compact, request as rq
from getalmnc.compact import CompactLayer
from getalmnc.keepalive import Keepalive
from getalmnc.memory import Memory
from getalmnc.store import State, Store

TOOLS = [{"name": "Bash", "description": "run", "input_schema": {"type": "object"}}]
MARK = {"type": "ephemeral"}


def loop(n, start=0, size=4000):
    out = []
    for i in range(start, start + n):
        out += [{"role": "assistant", "content": [{"type": "text", "text": f"step {i}"},
                                                  {"type": "tool_use", "id": f"u{i}", "name": "Bash", "input": {"command": f"run {i}"}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"u{i}", "content": f"r{i} " + "x" * size}]}]
    return out


def body(messages, tools=True):
    out = {"model": "claude-test", "system": [{"type": "text", "text": "system", "cache_control": MARK}],
           "messages": copy.deepcopy(messages)}
    if tools:
        out["tools"] = TOOLS
    return out


def q(n):
    """The results a loop of n calls stubs: those with at least 3 calls after them."""
    return [f"u{i}" for i in range(max(0, n - 3))]


def results(messages):
    return [b for m in messages if m.get("role") == "user" for b in rq.blocks(m) if b.get("type") == "tool_result"]


def stubbed(messages):
    return [b["tool_use_id"] for b in results(messages) if str(b.get("content")).startswith("[Almnc removed")]


class Case(unittest.TestCase):
    overrides = {}

    def setUp(self):
        self.store = Store(os.path.join(tempfile.mkdtemp(prefix="almnc-stub-"), "a.db"))
        self.state = State(self.store.path.with_name("state.db"))
        self.addCleanup(self.store.close)
        self.memory = Memory(self.store, self.state)
        self.rig = Rig(layers=[CompactLayer(self.memory)], store=self.store, state=self.state,
                       overrides={"compaction.working_tokens": 10_000_000, "memory.recall": False, "memory.summary_model": "",
                                  **self.overrides})
        self.addCleanup(self.rig.close)
        self.start = [human("go")]

    def decide(self, messages, cold=None, agent="", session=SESSION):
        headers = {"x-claude-code-session-id": session}
        if agent:
            headers["x-claude-code-agent-id"] = agent
        ctx, sent, orig, refusal = self.rig.proxy.decide(json.dumps(body(messages)).encode(), headers, "messages", cold=cold)
        self.assertIsNone(refusal)
        return json.loads(sent)["messages"]

    def msgs(self, n, **kw):
        return self.start + loop(n, **kw)


class WarmColdTest(Case):
    def test_a_warm_request_adds_no_stub(self):
        self.assertEqual(stubbed(self.decide(self.msgs(8), cold=False)), [])

    def test_a_cold_request_stubs_every_qualifying_result(self):
        got = stubbed(self.decide(self.msgs(8), cold=True))
        self.assertEqual(got, q(8))  # the last 3 have under 3 calls after them

    def test_stubs_repeat_byte_for_byte_on_a_warm_request(self):
        first = self.decide(self.msgs(8), cold=True)
        again = self.decide(self.msgs(9), cold=False)
        self.assertEqual(stubbed(again), q(8))  # u5 now qualifies but stays whole
        self.assertEqual(json.dumps(first[:1 + 2 * 5]), json.dumps(again[:1 + 2 * 5]))
        self.assertEqual(stubbed(self.decide(self.msgs(10), cold=False)), q(8))

    def test_a_later_cold_request_stubs_what_the_warm_ones_left(self):
        self.decide(self.msgs(8), cold=True)
        self.decide(self.msgs(10), cold=False)
        self.assertEqual(stubbed(self.decide(self.msgs(10), cold=True)), q(10))

    def test_the_limits_still_apply_when_cold(self):
        self.assertEqual(stubbed(self.decide(self.start + loop(3), cold=True)), [])  # 2 calls after the first: too recent
        self.assertEqual(stubbed(self.decide(self.start + loop(4), cold=True)), ["u0"])  # same lane: u0 now has 3 after it
        got = self.decide(self.start + loop(6, size=100), cold=True, session="2" + SESSION[1:])  # short results never qualify
        self.assertEqual(stubbed(got), [])

    def test_the_tail_is_still_tracked_when_warm(self):
        messages = self.msgs(8)
        lane = rq.lane_key(SESSION, "", messages)
        self.decide(messages, cold=False)
        self.assertEqual(self.state.get(f"stubtail:{lane}"), len(messages))

    def test_a_sub_agent_lane_is_gated_the_same_and_apart(self):
        self.decide(self.msgs(8), cold=True)
        sub = self.decide(self.msgs(8), cold=False, agent="a1")
        self.assertEqual(stubbed(sub), [])


class ToggleOffTest(Case):
    overrides = {"compaction.stub_when_cold": False}

    def test_a_warm_request_stubs_as_soon_as_results_qualify(self):
        self.assertEqual(stubbed(self.decide(self.msgs(8), cold=False)), q(8))

    def test_the_next_warm_request_scans_only_the_new_messages(self):
        self.decide(self.msgs(8), cold=False)
        self.assertEqual(stubbed(self.decide(self.msgs(9), cold=False)), q(8))  # unchanged behaviour: the old tail is not rescanned


class DefaultTest(Case):
    def test_the_toggle_is_on_by_default(self):
        self.assertIs(self.rig.cfg["compaction"]["stub_when_cold"], True)

    def test_mark_warm_keeps_the_later_time_in_memory_and_state(self):
        proxy = self.rig.proxy
        proxy.mark_warm("L", 100.0)
        proxy.mark_warm("L", 50.0)
        self.assertEqual((proxy.last_warm["L"], self.state.get("warm:L")), (100.0, 100.0))
        self.assertIsNone(proxy.warm("nobody"))


class PipelineWarmTest(Case):
    """The cold verdict itself, from the lane's seen and warm times."""

    def lane(self):
        return rq.lane_key(SESSION, "", self.msgs(1))

    def verdict(self, **kw):
        stubs = stubbed(self.decide(self.msgs(8), **kw))
        return bool(stubs)

    def age(self, seen=None, warm=None):
        now, lane, proxy = time.time(), self.lane(), self.rig.proxy
        if seen is not None:
            proxy.last_seen[lane] = now - seen
        if warm is not None:
            proxy.last_warm[lane] = now - warm

    def test_a_first_request_with_no_history_is_cold_and_stubs(self):
        self.assertTrue(self.verdict())

    def test_a_first_request_after_a_compaction_lane_stubs(self):
        compacted = [human("new summary start")] + loop(8)
        self.assertEqual(stubbed(self.decide(compacted)), q(8))

    def test_a_sub_agent_first_request_stubs(self):
        self.assertEqual(stubbed(self.decide(self.msgs(8), agent="a9")), q(8))

    def test_a_fork_first_request_stays_warm(self):
        headers = {"x-claude-code-session-id": SESSION, "x-claude-code-agent-id": "f1", "x-claude-code-agent-type": "fork"}
        ctx, sent, orig, _ = self.rig.proxy.decide(json.dumps(body(self.msgs(8))).encode(), headers, "messages")
        self.assertEqual(ctx.thread, "fork")
        self.assertFalse(ctx.cold)
        self.assertEqual(stubbed(json.loads(sent)["messages"]), [])

    def test_seen_alone_decides_when_no_warm_key_exists(self):
        self.age(seen=480)
        self.assertTrue(self.verdict())

    def test_seen_alone_recent_is_warm(self):
        self.age(seen=30)
        self.assertFalse(self.verdict())

    def test_a_recent_warm_beats_an_old_seen(self):
        self.age(seen=1200, warm=180)
        self.assertFalse(self.verdict())

    def test_an_old_warm_and_old_seen_is_cold(self):
        self.age(seen=1200, warm=600)
        self.assertTrue(self.verdict())

    def test_an_old_warm_does_not_hide_a_recent_seen(self):
        self.age(seen=30, warm=1200)
        self.assertFalse(self.verdict())

    def test_the_warm_time_survives_a_restart_through_state(self):
        now, lane = time.time(), self.lane()
        self.state.put(f"warm:{lane}", now - 100)
        self.state.put(f"seen:{lane}", now - 1200)
        self.assertFalse(self.verdict())
        self.state.put(f"warm:{lane}", now - 900)
        self.assertTrue(self.verdict())

    def test_a_missing_warm_key_falls_back_to_the_seen_state(self):
        self.state.put(f"seen:{self.lane()}", time.time() - 900)
        self.assertTrue(self.verdict())

    def test_the_hosts_cold_verdict_wins_over_a_warm_lane(self):
        self.age(seen=30, warm=30)
        self.assertTrue(self.verdict(cold=True))

    def test_the_hosts_warm_verdict_wins_over_a_cold_lane(self):
        self.age(seen=3000, warm=3000)
        self.assertFalse(self.verdict(cold=False))

    def test_one_hour_marks_stay_warm_longer(self):
        self.age(seen=1200)
        messages = self.msgs(8)
        b = body(messages)
        b["system"][0]["cache_control"] = {"type": "ephemeral", "ttl": "1h"}
        ctx, sent, orig, _ = self.rig.proxy.decide(json.dumps(b).encode(), {"x-claude-code-session-id": SESSION}, "messages")
        self.assertEqual(stubbed(json.loads(sent)["messages"]), [])

    def test_a_sub_agent_lane_has_its_own_clock(self):
        self.age(seen=1200, warm=30)  # the main lane is warm
        sub_lane = rq.lane_key(SESSION, "a1", self.msgs(1))
        self.rig.proxy.last_seen[sub_lane] = time.time() - 1200
        self.assertTrue(stubbed(self.decide(self.msgs(8), agent="a1")))
        self.assertFalse(self.verdict())


class EndToEndTest(unittest.TestCase):
    """Real requests through the proxy; keepalive pings with a fake clock."""

    def make(self, keepalive):
        self.clock, Timer.made = Clock(), []
        self.clock.now = time.time()
        self.ping = {"usage": {"input_tokens": 3, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 5000, "output_tokens": 1}}

        def respond(req):
            if json.loads(req["body"]).get("stream"):
                return 200, {"content-type": "text/event-stream"}, sse()
            return 200, {"content-type": "application/json"}, json.dumps(self.ping).encode()
        store = Store(os.path.join(tempfile.mkdtemp(prefix="almnc-e2e-"), "a.db"))
        state = State(store.path.with_name("state.db"))
        self.addCleanup(store.close)
        rig = Rig(respond, layers=[CompactLayer(Memory(store, state))], store=store, state=state,
                  overrides={"keepalive.enabled": keepalive, "compaction.working_tokens": 10_000_000, "memory.recall": False,
                             "memory.summary_model": ""})
        rig.proxy.keepalive = Keepalive(rig.proxy, self.clock, Timer)
        self.addCleanup(rig.close)
        return rig

    def send(self, rig, n):
        rig.messages(body([human("go")] + loop(n)), extra={"authorization": TOKEN})
        rig.records()
        return stubbed(rig.sent()["messages"])

    def lane(self):
        return rq.lane_key(SESSION, "", [human("go")])

    def test_a_20_minute_pause_with_pings_is_warm_and_adds_no_stub(self):
        rig = self.make(True)
        self.send(rig, 1)
        lane, proxy, now = self.lane(), rig.proxy, time.time()
        proxy.last_seen[lane] = proxy.last_warm[lane] = now - 1200  # the person left 20 minutes ago
        self.clock.now = now - 180
        [t for t in Timer.made if not t.cancelled][-1].fn()  # a ping that read the cache, 3 minutes ago
        self.assertEqual(proxy.last_warm[lane], now - 180)
        self.assertEqual(self.send(rig, 9), [])
        self.assertAlmostEqual(rig.records()[-1]["idle"], 1200, delta=5)

    def test_without_pings_an_8_minute_pause_is_cold_and_stubs(self):
        rig = self.make(False)
        self.send(rig, 1)
        lane, proxy, now = self.lane(), rig.proxy, time.time()
        proxy.last_seen[lane] = proxy.last_warm[lane] = now - 480
        self.assertEqual(self.send(rig, 9), q(9))
        self.assertEqual(self.send(rig, 10), q(9))  # warm again: old stubs kept, none added

    def test_a_pause_under_five_minutes_adds_no_stub(self):
        rig = self.make(False)
        self.send(rig, 1)
        proxy, lane = rig.proxy, self.lane()
        proxy.last_seen[lane] = proxy.last_warm[lane] = time.time() - 120
        self.assertEqual(self.send(rig, 9), [])


if __name__ == "__main__":
    unittest.main()
