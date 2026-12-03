import os
import tempfile
import time
import unittest
from types import SimpleNamespace

import test_compact as tc

from getalmnc import config, usage
from getalmnc.memory import Memory, MemoryLayer
from getalmnc.store import State, Store
from getalmnc.summarize import SummaryLayer

HOUR = 3600
T0 = 1_800_000_000.0
REAL = {"input_tokens": 12, "cache_creation_input_tokens": 25310, "cache_read_input_tokens": 380114, "output_tokens": 7021}


def turn(cc, cr, out=10):
    return {"input_tokens": 3, "cache_creation_input_tokens": cc, "cache_read_input_tokens": cr, "output_tokens": out}


class Fresh(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="almnc-usage-")
        self.store = Store(os.path.join(tmp, "a.db"))
        self.addCleanup(self.store.close)
        self.state = State(self.store.path.with_name("state.db"))
        self.memory = Memory(self.store, self.state)


class CacheBreakTest(Fresh):
    def test_a_three_turn_lane_breaks_once_on_the_turn_that_lost_its_cache(self):
        self.assertEqual(usage.record(self.state, "L", turn(20000, 0), ["Read"], "do it"), 0)
        self.assertEqual(usage.record(self.state, "L", turn(500, 20000), ["Read", "Grep"]), 0)
        self.assertEqual(usage.record(self.state, "L", turn(9000, 6000), []), 14500)
        run = self.state.get("runusage:L")
        self.assertEqual(run["breaks"], [14500])
        self.assertEqual(run["requests"], 3)
        self.assertEqual(run["cache_write"], 29500)
        self.assertEqual(run["cache_read"], 26000)
        self.assertEqual(run["input"], 9)
        self.assertEqual(run["output"], 30)
        self.assertEqual(run["tools"], {"Read": 2, "Grep": 1})
        self.assertEqual(run["task"], "do it")

    def test_real_usage_shape_is_read(self):
        usage.record(self.state, "R", REAL, [], "t")
        run = self.state.get("runusage:R")
        self.assertEqual((run["input"], run["output"], run["cache_write"], run["cache_read"]), (12, 7021, 25310, 380114))

    def test_a_rewrite_of_1024_or_less_is_not_a_break(self):
        usage.record(self.state, "L", turn(2000, 0), [], "t")
        self.assertEqual(usage.record(self.state, "L", turn(0, 976), []), 0)
        self.assertEqual(self.state.get("runusage:L")["breaks"], [])

    def test_a_turn_after_compaction_is_not_a_break(self):
        usage.record(self.state, "L", turn(20000, 0), [], "t")
        self.assertEqual(usage.record(self.state, "L", turn(500, 100), [], compacted=True), 0)
        self.assertEqual(self.state.get("runusage:L")["breaks"], [])


class WindowTest(Fresh):
    def test_a_request_after_five_hours_opens_a_new_window_and_closes_the_old(self):
        usage.window(self.state, "acct", T0, 100)
        usage.window(self.state, "acct", T0 + 4 * HOUR, 50)
        self.assertEqual(self.state.get("window:acct")["tokens"], 150)
        self.assertIsNone(self.state.get("windows:acct"))
        usage.window(self.state, "acct", T0 + 5 * HOUR + 60, 7)
        current = self.state.get("window:acct")
        self.assertEqual((current["start"], current["tokens"]), (T0 + 5 * HOUR + 60, 7))
        closed = self.state.get("windows:acct")
        self.assertEqual([(w["tokens"], w["hit_limit"]) for w in closed], [(150, False)])

    def test_a_limit_hit_marks_the_window(self):
        usage.window(self.state, "acct", T0, 100, hit_limit=True)
        usage.window(self.state, "acct", T0 + 6 * HOUR, 1)
        self.assertTrue(self.state.get("windows:acct")[0]["hit_limit"])

    def test_only_the_last_fifty_closed_windows_are_kept(self):
        for n in range(53):
            usage.window(self.state, "acct", T0 + n * 6 * HOUR, n)
        closed = self.state.get("windows:acct")
        self.assertEqual(len(closed), 50)
        self.assertEqual(closed[-1]["tokens"], 51)


class ForecastTest(Fresh):
    def start(self, tokens, closed):
        usage.window(self.state, "acct", T0, tokens)
        self.state.put("windows:acct", closed)
        self.now = T0 + HOUR

    def test_no_closed_windows_means_no_forecast(self):
        self.start(100_000, [])
        self.assertEqual(usage.forecast(self.state, "acct", self.now), "")

    def test_on_pace_to_pass_the_limit_gives_the_line(self):
        self.start(100_000, [{"start": 1, "tokens": 300_000, "hit_limit": True}])
        hit = time.strftime("%H:%M", time.localtime(self.now + 120 * 60))
        reset = time.strftime("%H:%M", time.localtime(T0 + 5 * HOUR))
        self.assertEqual(usage.forecast(self.state, "acct", self.now),
                         f"[usage] 33% of window; on pace to hit limit ~{hit} (reset {reset}).")

    def test_under_pace_gives_nothing(self):
        self.start(10_000, [{"start": 1, "tokens": 300_000, "hit_limit": True}])
        self.assertEqual(usage.forecast(self.state, "acct", self.now), "")

    def test_the_limit_comes_from_windows_that_hit_it_before_the_others(self):
        self.start(100_000, [{"start": 1, "tokens": 900_000, "hit_limit": False},
                             {"start": 2, "tokens": 300_000, "hit_limit": True}])
        self.assertIn("on pace to hit limit", usage.forecast(self.state, "acct", self.now))

    def test_without_a_hit_the_limit_falls_back_to_all_closed_windows(self):
        self.start(100_000, [{"start": 1, "tokens": 300_000, "hit_limit": False}])
        self.assertIn("on pace to hit limit", usage.forecast(self.state, "acct", self.now))

    def test_the_line_goes_on_the_newest_user_message_only(self):
        messages = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "ok"},
                    {"role": "user", "content": [{"type": "text", "text": "last"}]}]
        before = [dict(m) for m in messages]
        usage.append_note(messages, "[usage] x")
        self.assertEqual(messages[:2], before[:2])
        self.assertEqual(messages[2]["content"], [{"type": "text", "text": "last"}, {"type": "text", "text": "[usage] x"}])

    def test_a_string_message_gets_the_line_appended(self):
        messages = [{"role": "user", "content": "last"}]
        usage.append_note(messages, "[usage] x")
        self.assertEqual(messages[0]["content"], "last\n\n[usage] x")


class ScoreTest(Fresh):
    VERDICT = "Edited files it had not read; two Edits failed."

    def setUp(self):
        super().setUp()
        parent = self.memory._convo("main-lane", "s", "p", "t")
        child = self.memory._convo("sub-lane", "s", "p", "t", parent=parent["id"], agent_type="reviewer")
        self.child = child["id"]
        self.state.put("runusage:sub-lane", {"input": 12, "output": 7021, "cache_write": 25310, "cache_read": 380114,
                                            "requests": 41, "tools": {"Read": 38, "Grep": 12}, "breaks": [14000],
                                            "task": "review PR 210 diff", "prev": {"cc": 0, "cr": 0}})
        self.state.put("usagehist:reviewer", [133_000] * 5)

    def row(self):
        return self.store.run("select review, review_note, lessoned from convo where id = ?", (self.child,))[0]

    def review(self, note=VERDICT, lessoned=0):
        self.store.run("update convo set review = 'reviewed', review_note = ?, lessoned = ? where id = ?",
                       (note, lessoned, self.child))

    def test_an_outlier_note_is_appended_to_the_verdict_and_lessons_run_again(self):
        self.review(lessoned=1)
        note = usage.score(self.memory, self.child)
        expected = ("Usage: reviewer 412k tok (out 7k, cw 25k, cr 380k), 3.1x p90 133k; 41 req; hit 92%; "
                    "1 break 14k; tools Read x38 Grep x12. Task: review PR 210 diff.")
        self.assertEqual(note, expected)
        row = self.row()
        self.assertEqual(row["review_note"], self.VERDICT + "\n" + expected)
        self.assertEqual((row["review"], row["lessoned"]), ("reviewed", 0))

    def test_a_pending_row_is_left_alone_until_its_verdict_lands_then_gets_the_note_appended(self):
        self.assertEqual(usage.score(self.memory, self.child), "")
        row = self.row()
        self.assertEqual((row["review"], row["review_note"]), ("pending", ""))
        self.assertIsNone(self.state.get(f"usagescored:{self.child}"))
        self.assertEqual(self.state.get("usagehist:reviewer"), [133_000] * 5)
        reply = {"content": [{"type": "tool_use", "name": "mcp__almnc__memory_review",
                              "input": {"conversation": self.child, "verdict": self.VERDICT}}]}
        MemoryLayer(self.memory)._review(SimpleNamespace(lane="main-lane"), {}, reply)
        self.assertEqual(self.row()["review_note"], self.VERDICT)
        self.assertTrue(usage.score(self.memory, self.child))
        row = self.row()
        self.assertTrue(row["review_note"].startswith(self.VERDICT + "\nUsage: reviewer 412k tok"))
        self.assertEqual((row["review"], row["lessoned"]), ("reviewed", 0))
        self.assertEqual(len(self.state.get("usagehist:reviewer")), 6)

    def test_a_normal_run_gets_no_note_but_joins_the_history(self):
        self.review()
        self.state.put("runusage:sub-lane", {"input": 1, "output": 1, "cache_write": 0, "cache_read": 120_000,
                                            "requests": 3, "tools": {}, "breaks": [], "task": "t", "prev": {}})
        self.assertFalse(usage.score(self.memory, self.child))
        self.assertEqual(self.row()["review_note"], self.VERDICT)
        self.assertEqual(self.state.get("usagehist:reviewer"), [133_000] * 5 + [120_002])

    def test_fewer_than_five_prior_runs_gets_no_note(self):
        self.review()
        self.state.put("usagehist:reviewer", [133_000] * 4)
        self.state.put("runusage:sub-lane", dict(self.state.get("runusage:sub-lane"), breaks=[]))
        self.assertFalse(usage.score(self.memory, self.child))
        self.assertEqual(self.row()["review_note"], self.VERDICT)

    def test_a_cache_break_alone_flags_a_run_within_the_norm(self):
        self.review()
        self.state.put("runusage:sub-lane", dict(self.state.get("runusage:sub-lane"), output=1, cache_read=100_000,
                                                cache_write=0, input=1))
        note = usage.score(self.memory, self.child)
        self.assertIn("1 break 14k", note)
        self.assertIn("1 break 14k", self.row()["review_note"])

    def test_the_note_is_cut_so_the_total_stays_within_500(self):
        verdict = "v" * 450
        self.review(verdict)
        usage.score(self.memory, self.child)
        note = self.row()["review_note"]
        self.assertLessEqual(len(note), 500)
        self.assertTrue(note.startswith(verdict + "\nUsage: reviewer"))

    def test_scoring_twice_counts_the_run_once(self):
        self.review()
        usage.score(self.memory, self.child)
        usage.score(self.memory, self.child)
        self.assertEqual(len(self.state.get("usagehist:reviewer")), 6)
        self.assertEqual(self.row()["review_note"].count("Usage:"), 1)

    def test_a_summary_pass_on_the_conversation_appends_the_note_to_its_child_verdict(self):
        self.review()
        cfg = config.load()
        cfg["memory"]["summary_model"] = "claude-haiku-5-5"
        ctx = SimpleNamespace(cfg=cfg, state=self.state, headers={"authorization": "Bearer t"}, proxy=None,
                              thread="main", lane="main-lane", project="p", session="s")
        orig = {"model": "m", "system": [{"type": "text", "text": "You are Claude Code."}], "tools": tc.TOOLS,
                "messages": [tc.human("fix the parser")]}
        layer = SummaryLayer(self.memory)
        try:
            layer.observe(ctx, orig, {"stop_reason": "end_turn", "content": []})
        finally:
            for timer, _ in layer.pending.values():
                timer.cancel()
        self.assertTrue(self.row()["review_note"].startswith(self.VERDICT + "\nUsage: reviewer 412k tok"))

    def test_the_history_keeps_the_last_twenty(self):
        self.review()
        self.state.put("usagehist:reviewer", list(range(1, 21)))
        usage.score(self.memory, self.child)
        hist = self.state.get("usagehist:reviewer")
        self.assertEqual((len(hist), hist[0], hist[-1]), (20, 2, 412_457))


class P90Test(unittest.TestCase):
    def test_p90_is_the_nearest_rank(self):
        self.assertEqual(usage.p90(list(range(1, 11))), 9)
        self.assertEqual(usage.p90([5]), 5)
