"""`almnc memory summarize --backfill` after a usage-limit 429: with no other login free it must stop and say so, as it
does for a pause, instead of running on and counting every later conversation as failed. With a fallback login free it
must carry on with that login (the accounts fallback), not stop."""
import json
import sys
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401  (sets ALMNC_HOME and the src path for this process)

from getalmnc import accounts, config, profile, proxy, summarize  # noqa: E402

LIMIT_BODY = json.dumps({"type": "error", "error": {"type": "rate_limit_error",
                                                    "message": "You've hit your usage limit"}}).encode()
OK_BODY = json.dumps({"content": [{"type": "text", "text": "a summary"}], "usage": {"input_tokens": 1, "output_tokens": 1}}).encode()
MAIN, ALT = "C:/almnc-test-main-login", "C:/almnc-test-alt-login"


class Log:
    def __init__(self):
        self.last = {}

    def write(self, rec):
        self.last = rec


class Resp:
    def __init__(self, spent):
        self.status, self.spent = (429, True) if spent else (200, False)

    def read(self):
        return LIMIT_BODY if self.spent else OK_BODY

    def getheader(self, name, default=None):
        if not self.spent:
            return default
        return {"anthropic-ratelimit-unified-status": "rejected",
                "anthropic-ratelimit-unified-reset": str(int(time.time() + 3 * 3600))}.get(name.lower(), default)


class Upstream:
    """Stands for summarize._Upstream (api.anthropic.com): a usage limit for the spent token, a reply for any other."""
    secure, base, host, port = True, "", "api.anthropic.com", 443
    spent, sent = "", []

    def __init__(self):
        self.log = Log()

    def connect(self):
        class Conn:
            timeout = None

            def request(self, method, path, body, headers):
                self.auth = headers.get("authorization")
                Upstream.sent.append(self.auth)

            def getresponse(self):
                return Resp(self.auth == "Bearer " + Upstream.spent)

            def close(self):
                pass
        return Conn()


class BackfillOnUsageLimit(unittest.TestCase):
    def run_backfill(self, fallback):
        cfg = config.load()
        cfg["memory"].update(enabled=True, summary_model="claude-haiku-4-5", daily_calls=100)
        cfg["accounts"]["fallback"] = fallback
        _, memory, _ = proxy.build_layers(cfg)
        project, now = "p-" + uuid.uuid4().hex[:8], time.time()
        for i in range(3):
            memory.store.run("insert into convo (lane, session, project, started, updated, turns) values (?, ?, ?, ?, ?, 3)",
                             (f"lane-{uuid.uuid4().hex}", "s", project, now - i, now - i))
        spent, other = "tok-" + uuid.uuid4().hex, "tok-" + uuid.uuid4().hex
        Upstream.spent, Upstream.sent = spent, []
        tokens = {MAIN: spent, ALT: other}
        with mock.patch.object(summarize, "_Upstream", Upstream), \
                mock.patch.object(accounts, "token", side_effect=lambda folder: tokens.get(str(folder))), \
                mock.patch.object(profile, "user_dir", return_value=MAIN):
            report = summarize.backfill(memory, cfg, project=project, say=lambda *_: None)
        return report, spent, other

    def test_stops_when_no_login_is_free(self):
        report, spent, _ = self.run_backfill([])
        self.assertEqual(Upstream.sent, ["Bearer " + spent], "the login out of usage was called again")
        self.assertTrue(report["stopped"], f"backfill went on past the usage limit: {report}")
        self.assertLessEqual(report["failed"], 1, f"conversations after the limit were counted as failures: {report}")

    def test_carries_on_with_a_free_fallback_login(self):
        report, spent, other = self.run_backfill([ALT])
        self.assertEqual(Upstream.sent, ["Bearer " + spent, "Bearer " + other, "Bearer " + other],
                         "backfill did not carry on with the fallback login")
        self.assertFalse(report["stopped"], f"backfill stopped although a fallback login was free: {report}")


if __name__ == "__main__":
    unittest.main()
