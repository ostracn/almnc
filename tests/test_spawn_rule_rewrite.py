"""strip_spawn_rule cuts the spawn-rule paragraph in either Claude Code wording, leaves other text alone, and doctor flags a stale rewrite."""
import contextlib
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402

from getalmnc import cli, report, startup  # noqa: E402

WEB = (" This does not cover the `web-fetch` agent type where it is listed and you have no WebFetch tool of your own: "
       "it stands in for that tool, so calling it to read a page is ordinary tool use.")
RULE = golden_rewrite.SPAWN_PARAGRAPH


class Ctx:
    def __init__(self):
        self.stats = {}


def strip(desc):
    ctx = Ctx()
    body = {"tools": [{"name": "Agent", "description": desc}]}
    startup.ForceAgentsLayer._strip_spawn_rule(body, ctx)
    return body["tools"][0]["description"], ctx.stats


class Strip(unittest.TestCase):
    def test_middle_with_and_without_web_fetch_sentence(self):
        for rule in (RULE, RULE + WEB):
            text, stats = strip("Head.\n\n" + rule + "\n\nTail.")
            self.assertEqual(text, "Head.\n\nTail.")
            self.assertEqual(stats, {"strip_spawn_rule": 1})

    def test_at_start_and_at_end(self):
        self.assertEqual(strip(RULE + "\n\nTail.")[0], "Tail.")
        self.assertEqual(strip("Head.\n\n" + RULE)[0], "Head.")
        self.assertEqual(strip(RULE)[0], "")

    def test_reworded_body_still_matches_on_the_bold_lead(self):
        text, stats = strip("Head.\n\n**Do not spawn agents unless the user asks.** New wording.\n\nTail.")
        self.assertEqual((text, stats["strip_spawn_rule"]), ("Head.\n\nTail.", 1))

    def test_absent_leaves_text_and_counts_zero(self):
        text, stats = strip("Launch a new agent.\n\nUsage notes.")
        self.assertEqual((text, stats), ("Launch a new agent.\n\nUsage notes.", {"strip_spawn_rule": 0}))

    def test_no_stderr_warning_on_a_miss(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            strip("nothing here")
        self.assertEqual(err.getvalue(), "")

    def test_non_string_description(self):
        ctx = Ctx()
        body = {"tools": [{"name": "Task", "description": None}]}
        startup.ForceAgentsLayer._strip_spawn_rule(body, ctx)
        self.assertEqual(ctx.stats, {"strip_spawn_rule": 0})


class DefaultOff(unittest.TestCase):
    def test_default_config_is_off_and_description_untouched(self):
        import json

        from getalmnc import config, proxy
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, mock.patch.dict(os.environ, {"ALMNC_HOME": tmp}):
            os.environ.pop("ALMNC_DISABLE", None)
            cfg = config.load()
            self.assertIs(cfg["startup"]["strip_spawn_rule"], False)
            cfg["upstream"] = "http://127.0.0.1:9"
            p = proxy.build(cfg)
            desc = "Launch a new agent.\n\n" + RULE + "\n\nUsage notes."
            body = {"model": "claude-sonnet-4-5", "system": "s", "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}],
                    "tools": [{"name": "Agent", "description": desc, "input_schema": {"type": "object", "properties": {}}}]}
            ctx = proxy.Ctx(p, {"x-claude-code-session-id": "s"}, "messages")
            sent, _ = p.rewrite(json.dumps(body).encode(), ctx)
            self.assertEqual(json.loads(sent)["tools"][0]["description"], desc)
            self.assertNotIn("strip_spawn_rule", ctx.stats)


class Stale(unittest.TestCase):
    ON = {"startup": {"strip_spawn_rule": True}}

    def recs(self, *vals):
        return [{"kind": "messages", "strip_spawn_rule": v} for v in vals]

    def test_all_misses_is_stale(self):
        self.assertTrue(report.spawn_rule_stale(self.recs(*[0] * 6), self.ON))

    def test_one_hit_is_not_stale(self):
        self.assertFalse(report.spawn_rule_stale(self.recs(0, 0, 1, 0, 0, 0), self.ON))

    def test_old_hit_outside_sample_is_stale(self):
        self.assertTrue(report.spawn_rule_stale(self.recs(1, *[0] * 20), self.ON))

    def test_too_few_requests(self):
        self.assertFalse(report.spawn_rule_stale(self.recs(0, 0), self.ON))

    def test_rule_off_or_no_stat(self):
        self.assertFalse(report.spawn_rule_stale(self.recs(*[0] * 6), {"startup": {"strip_spawn_rule": False}}))
        self.assertFalse(report.spawn_rule_stale([{"kind": "messages"}] * 6, self.ON))

    def test_doctor_prints_note(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"ALMNC_HOME": tmp, "CLAUDE_CONFIG_DIR": tmp}):
            Path(tmp, "config.json").write_text('{"startup": {"strip_spawn_rule": true}}', encoding="utf-8")
            log = report.Log(Path(tmp) / "logs" / "requests.jsonl")
            for _ in range(6):
                log.write({"ts": time.time(), "kind": "messages", "strip_spawn_rule": 0})
            out = io.StringIO()
            with contextlib.redirect_stdout(out), mock.patch("getalmnc.upstream.open_socket"), mock.patch("ssl.SSLContext.wrap_socket"), \
                    mock.patch("getalmnc.launcher.find_claude", return_value="claude"):
                cli.main(["doctor"])
            self.assertIn("note strip_spawn_rule", out.getvalue())


if __name__ == "__main__":
    unittest.main()
