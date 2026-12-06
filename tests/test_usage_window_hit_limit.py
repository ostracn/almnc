"""A usage-limit 429 must still mark the 5-hour usage window as having hit the limit, with no account fallback configured.

The usage forecast (usage.forecast) calibrates its limit from the windows that hit it, so this is the usage feature,
not the login fallback that was removed."""
import json
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401  (sets ALMNC_HOME and the src path for this process)

from getalmnc import config, proxy  # noqa: E402
from getalmnc.pipeline import Pipeline  # noqa: E402
from getalmnc.worker import Worker  # noqa: E402

LIMIT_REPLY = json.dumps({"type": "error", "error": {"type": "rate_limit_error",
                                                     "message": "You've hit your usage limit. Your limit resets 2am."}})


class UsageWindowHitLimit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg = config.load()
        layers, cls.memory, store = proxy.build_layers(cfg)
        cls.worker = Worker(Pipeline(cfg, state=cls.memory.state, memory_store=store, layers=layers))

    def observe(self, status, reply_body):
        session, login = "s-" + uuid.uuid4().hex, "login-" + uuid.uuid4().hex[:8]
        body = {"model": "claude-sonnet-4-5", "max_tokens": 8,
                "tools": [{"name": "Read", "description": "d", "input_schema": {"type": "object", "properties": {}}}],
                "messages": [{"role": "user", "content": "hello"}]}
        r = self.worker.handle({"call": "rewrite", "request_id": session, "body": json.dumps(body), "login": login,
                                "headers": {"x-claude-code-session-id": session}})
        self.assertTrue(r["ok"], r)
        self.assertTrue(self.worker.handle({"call": "observe", "request_id": session, "status": status, "login": login,
                                            "reply_body": reply_body})["ok"])
        return self.memory.state.get(f"window:{login}")

    def test_usage_limit_429_marks_the_window(self):
        window = self.observe(429, LIMIT_REPLY)
        self.assertIsNotNone(window, "a usage-limit 429 recorded no usage window")
        self.assertTrue(window["hit_limit"])

    def test_plain_rate_limit_429_does_not_mark_the_window(self):
        plain = json.dumps({"type": "error", "error": {"type": "rate_limit_error", "message": "Too many requests"}})
        window = self.observe(429, plain)
        self.assertFalse(window and window["hit_limit"])


if __name__ == "__main__":
    unittest.main()
