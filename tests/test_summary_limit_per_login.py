"""A usage limit on one login's summary call must hold back that login only, until its reset, with no account fallback
configured. Under a host's login pool another login still gets its summaries."""
import copy
import json
import sys
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401  (sets ALMNC_HOME and the src path for this process)

from getalmnc import config, summarize  # noqa: E402

LIMIT_BODY = json.dumps({"type": "error", "error": {"type": "rate_limit_error",
                                                    "message": "You've hit your usage limit"}}).encode()
OK_BODY = json.dumps({"content": [{"type": "text", "text": '{"lines": ["joined"]}'}],
                      "usage": {"input_tokens": 1, "output_tokens": 1}}).encode()


class State(dict):
    def put(self, key, value):
        self[key] = value

    def update(self, key, change):
        self[key] = change(self.get(key))
        return self[key]


class Resp:
    def __init__(self, status, body, headers):
        self.status, self._body, self._headers = status, body, headers

    def read(self):
        return self._body

    def getheader(self, name, default=None):
        return next((v for k, v in self._headers if k.lower() == name.lower()), default)

    def getheaders(self):
        return list(self._headers)


class Upstream:
    """Answers a usage limit (reset in three hours) for the spent token, and a good reply for any other."""
    base = ""

    def __init__(self, spent):
        self.spent, self.sent = spent, []

    def connect(self):
        upstream = self

        class Conn:
            timeout = None

            def request(self, method, path, body, headers):
                self.auth = headers.get("authorization", "")
                upstream.sent.append(self.auth)

            def getresponse(self):
                if self.auth == "Bearer " + upstream.spent:
                    reset = str(int(time.time() + 3 * 3600))
                    return Resp(429, LIMIT_BODY, [("anthropic-ratelimit-unified-status", "rejected"),
                                                  ("anthropic-ratelimit-unified-reset", reset)])
                return Resp(200, OK_BODY, [])

            def close(self):
                pass
        return Conn()


class SummaryLimitPerLogin(unittest.TestCase):
    def test_one_login_out_of_usage_does_not_stop_another(self):
        cfg = copy.deepcopy(config.DEFAULTS)
        cfg["memory"].update(enabled=True, summary_model="claude-haiku-4-5", daily_calls=100)
        spent, other = "tok-" + uuid.uuid4().hex, "tok-" + uuid.uuid4().hex
        state, upstream = State(), Upstream(spent)
        ctx = lambda tok: SimpleNamespace(cfg=cfg, state=state, proxy=upstream, headers={"authorization": "Bearer " + tok})
        orig = {"system": "You are Claude Code."}

        lines, why = summarize.outline_lines(ctx(spent), orig, "append", "some text")
        self.assertEqual((lines, why), ([], "status 429"))

        lines, why = summarize.outline_lines(ctx(other), orig, "append", "some text")
        self.assertEqual((lines, why), (["joined"], ""), "another login's summary was held back by this login's limit")

        before = len(upstream.sent)
        lines, _ = summarize.outline_lines(ctx(spent), orig, "append", "some text")
        self.assertEqual(lines, [])
        self.assertEqual(len(upstream.sent), before, "the login out of usage was called again before its reset")


if __name__ == "__main__":
    unittest.main()
