import io
import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from helpers import Rig, sse

from getalmnc import accounts, cli

BODY = {"model": "claude-test", "messages": [{"role": "user", "content": "hello there"}]}
LIMIT = json.dumps({"type": "error", "error": {"type": "rate_limit_error",
                                               "message": "You've hit your usage limit."}}).encode()
PLAIN = json.dumps({"type": "error", "error": {"type": "rate_limit_error", "message": "Rate limited, slow down"}}).encode()
A, B = "tok-personal-aaaa", "tok-work-bbbb"  # fake: no real token is ever used here


def folder(token, expires_in=3600):
    path = tempfile.mkdtemp(prefix="almnc-acct-")
    with open(os.path.join(path, ".credentials.json"), "w") as handle:
        json.dump({"claudeAiOauth": {"accessToken": token, "refreshToken": "r",
                                     "expiresAt": int((time.time() + expires_in) * 1000)}}, handle)
    return path


def bearer(req):
    return req["headers"]["authorization"].split(" ", 1)[1]


class TokenTest(unittest.TestCase):
    def test_valid_expired_and_broken(self):
        self.assertEqual(accounts.token(folder(A)), A)
        self.assertIsNone(accounts.token(folder(A, expires_in=30)))
        self.assertIsNone(accounts.token(tempfile.mkdtemp()))  # no file
        bad = tempfile.mkdtemp()
        for text in ("not json", "[]", '{"claudeAiOauth": {"accessToken": "x"}}'):
            with open(os.path.join(bad, ".credentials.json"), "w") as handle:
                handle.write(text)
            self.assertIsNone(accounts.token(bad))

    def test_is_limit(self):
        self.assertTrue(accounts.is_limit(429, LIMIT))
        self.assertTrue(accounts.is_limit(429, b'{"error": {"type": "usage_limit_reached"}}'))
        self.assertFalse(accounts.is_limit(429, PLAIN))
        self.assertFalse(accounts.is_limit(500, LIMIT))

    def test_is_limit_real_shapes(self):
        rejected = {"anthropic-ratelimit-unified-status": "rejected"}.get
        self.assertTrue(accounts.is_limit(429, b"{}", rejected))  # the header alone is enough
        self.assertFalse(accounts.is_limit(429, PLAIN, {"anthropic-ratelimit-unified-status": "allowed"}.get))
        self.assertTrue(accounts.is_limit(429, b'{"error": {"message": "Claude AI usage limit reached"}}'))
        self.assertTrue(accounts.is_limit(429, b'{"error": {"type": "Usage_Limit_Reached"}}'))


CFG = {"accounts": {"fallback": [], "cooldown_minutes": 30}}
NOW = time.mktime((2026, 3, 10, 12, 0, 0, 0, 0, -1))  # noon local, so "2:30am" is the next morning


def at(header=None, body=b"", now=NOW):
    return accounts.reset_at(CFG, (header or {}).get, body, now)


class ResetTest(unittest.TestCase):
    def test_unified_reset_header_wins(self):
        got = at({"anthropic-ratelimit-unified-reset": str(NOW + 7200), "retry-after": "60"}, b"resets 2:30am")
        self.assertEqual(got, NOW + 7200)

    def test_retry_after_next(self):
        self.assertEqual(at({"retry-after": "900"}, b"resets 2:30am"), NOW + 900)
        self.assertEqual(at({"retry-after": "Wed, 21 Oct"}, b""), NOW + 1800)  # not seconds: ignored

    def test_body_clock_time(self):
        got = time.localtime(at(body=b'{"message": "You hit your limit. Resets 2:30am"}'))
        self.assertEqual((got.tm_mday, got.tm_hour, got.tm_min), (11, 2, 30))
        got = time.localtime(at(body=b"resets 3pm"))  # later today
        self.assertEqual((got.tm_mday, got.tm_hour, got.tm_min), (10, 15, 0))
        got = time.localtime(at(body=b"resets at 12am"))
        self.assertEqual((got.tm_mday, got.tm_hour), (11, 0))

    def test_body_clock_time_with_zone(self):
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo("UTC")
        except Exception:
            self.skipTest("no zone data")
        got = at(body=b"resets 2:30am (UTC)")
        import datetime
        stamp = datetime.datetime.fromtimestamp(got, datetime.timezone.utc)
        self.assertEqual((stamp.hour, stamp.minute), (2, 30))
        self.assertTrue(NOW < got <= NOW + 86400)

    def test_cooldown_fallback(self):
        self.assertEqual(at(body=b"You hit your usage limit"), NOW + 1800)

    def test_nan_header_counts_as_missing(self):
        self.assertEqual(at({"anthropic-ratelimit-unified-reset": "nan", "retry-after": "900"}), NOW + 900)
        self.assertEqual(at({"anthropic-ratelimit-unified-reset": "inf"}), NOW + 1800)

    def test_clamp(self):
        self.assertEqual(at({"retry-after": "5"}), NOW + 60)
        self.assertEqual(at({"anthropic-ratelimit-unified-reset": str(NOW - 500)}), NOW + 60)
        self.assertEqual(at({"anthropic-ratelimit-unified-reset": str(NOW + 99 * 86400)}), NOW + 7 * 86400)


class OtherUpstreamTest(unittest.TestCase):
    def test_a_usage_limit_is_passed_through_and_no_other_token_is_read(self):
        accounts.reset()
        self.addCleanup(accounts.reset)
        other = folder(B)
        rig = Rig(lambda req: (429, {"content-type": "application/json", "retry-after": "60"}, LIMIT),
                  overrides={"accounts.fallback": [other]})  # the fake upstream is a local gateway, not api.anthropic.com
        self.addCleanup(rig.close)
        with mock.patch.object(accounts, "token", wraps=accounts.token) as read:
            status, headers, data = rig.messages(BODY, extra={"authorization": f"Bearer {A}"})
        read.assert_not_called()  # no other login's token was read
        self.assertEqual((status, data, headers["retry-after"]), (429, LIMIT, "60"))
        self.assertEqual([bearer(r) for r in rig.upstream.requests], [A])


    def test_only_the_anthropic_api_over_https_is_allowed(self):
        from types import SimpleNamespace as P
        self.assertTrue(accounts.allowed(P(secure=True, host="api.anthropic.com", port=443)))
        for bad in (P(secure=False, host="api.anthropic.com", port=443), P(secure=True, host="api.anthropic.com.evil.test", port=443),
                    P(secure=True, host="gateway.example.com", port=443), P(secure=True, host="api.anthropic.com", port=8443)):
            self.assertFalse(accounts.allowed(bad))


class FallbackTest(unittest.TestCase):
    def setUp(self):
        accounts.reset()
        self.addCleanup(accounts.reset)
        self.err = io.StringIO()  # the one-time notice goes to stderr
        patch = mock.patch("sys.stderr", self.err)
        patch.start()
        self.addCleanup(patch.stop)
        self.personal, self.work = folder(A), folder(B)
        self.allowed = mock.patch.object(accounts, "allowed", return_value=True)  # the fake upstream stands in for api.anthropic.com
        self.allowed.start()
        self.addCleanup(self.allowed.stop)
        self.refreshed = mock.patch.object(accounts, "refresh", return_value=False)  # never start a real Claude Code here
        self.refresh = self.refreshed.start()
        self.addCleanup(self.refreshed.stop)
        accounts._failed.clear()
        self.addCleanup(accounts._failed.clear)
        self.limited = {A}  # which tokens the fake upstream answers with a usage limit
        self.reply = LIMIT

    def rig(self, fallback=None, **kw):
        def respond(req):
            if bearer(req) in self.limited:
                return 429, {"content-type": "application/json", "retry-after": "60"}, self.reply
            return 200, {"content-type": "text/event-stream"}, sse()
        overrides = {"accounts.fallback": [self.work, self.personal] if fallback is None else fallback}
        rig = Rig(respond, overrides=overrides, **kw)
        self.addCleanup(rig.close)
        return rig

    def send(self, rig, token=A):
        return rig.messages(BODY, extra={"authorization": f"Bearer {token}"})

    def test_switch_on_usage_limit_then_straight_to_alternative(self):
        rig = self.rig()
        status, _, _ = self.send(rig)
        self.assertEqual(status, 200)
        self.assertEqual([bearer(r) for r in rig.upstream.requests], [A, B])
        self.assertEqual(rig.upstream.requests[0]["body"], rig.upstream.requests[1]["body"])
        self.assertEqual(self.send(rig)[0], 200)
        self.assertEqual([bearer(r) for r in rig.upstream.requests], [A, B, B])  # no second 429
        records = rig.records()
        name = os.path.basename(self.work)
        self.assertEqual({k: v for k, v in records[0]["account"].items() if k != "until"},
                         {"switched": name, "reason": "usage limit"})
        self.assertAlmostEqual(records[0]["account"]["until"], time.time() + 60, delta=10)  # retry-after: 60
        self.assertEqual(records[1]["account"]["switched"], name)

    def test_other_headers_untouched_by_swap(self):
        rig = self.rig()
        self.send(rig)
        first, second = (r["headers"] for r in rig.upstream.requests)
        first.pop("authorization"), second.pop("authorization")
        self.assertEqual(first, second)

    def test_plain_rate_limit_passes_through(self):
        self.reply = PLAIN
        rig = self.rig()
        status, headers, data = self.send(rig)
        self.assertEqual((status, data, headers["retry-after"]), (429, PLAIN, "60"))
        self.assertEqual(len(rig.upstream.requests), 1)
        self.assertNotIn("account", rig.records()[0])

    def test_off_means_untouched(self):
        rig = self.rig(fallback=[])
        status, headers, data = self.send(rig)
        self.assertEqual((status, data, headers["retry-after"]), (429, LIMIT, "60"))
        self.assertEqual(len(rig.upstream.requests), 1)

    def test_expired_alternative_is_refreshed_then_used(self):
        stale = folder(B, expires_in=10)

        def renew(path, timeout=60):
            with open(os.path.join(path, ".credentials.json"), "w") as handle:
                json.dump({"claudeAiOauth": {"accessToken": B, "expiresAt": int((time.time() + 3600) * 1000)}}, handle)
            return True
        self.refresh.side_effect = renew
        rig = self.rig(fallback=[stale, self.personal])
        self.assertEqual(self.send(rig)[0], 200)
        self.refresh.assert_called_once_with(stale)
        self.assertEqual([bearer(r) for r in rig.upstream.requests], [A, B])

    def test_failed_refresh_is_logged_and_original_returned(self):
        rig = self.rig(fallback=[folder(B, expires_in=10), self.personal])
        status, _, data = self.send(rig)
        self.assertEqual((status, data), (429, LIMIT))
        self.assertEqual(self.refresh.call_count, 1)
        self.assertEqual([r["why"] for r in rig.records() if r.get("kind") == "no-switch"], ["no valid token"])

    def test_failed_refresh_is_not_retried_on_the_next_limit(self):
        rig = self.rig(fallback=[folder(B, expires_in=10), self.personal])
        self.send(rig)
        self.send(rig)
        self.assertEqual(self.refresh.call_count, 1)

    def test_ticket_is_released_before_the_refresh(self):
        order = []
        self.refresh.side_effect = lambda path, timeout=60: order.append("refresh") or False
        ticket = mock.Mock()
        ticket.done.side_effect = lambda ok: order.append("done")

        def gate(handler, proxy, ctx, sent, auth):
            handler.ticket = ticket
        with mock.patch("getalmnc.proxy.Handler._gate", gate):
            rig = self.rig(fallback=[folder(B, expires_in=10), self.personal])
            self.send(rig)
        self.assertIn("done", order[:order.index("refresh")])

    def test_expired_alternative_returns_original(self):
        rig = self.rig(fallback=[folder(B, expires_in=10), self.personal])
        status, headers, data = self.send(rig)
        self.assertEqual((status, data, headers["retry-after"]), (429, LIMIT, "60"))
        self.assertEqual(len(rig.upstream.requests), 1)

    def test_both_out_returns_original(self):
        self.limited = {A, B}
        rig = self.rig()
        status, headers, data = self.send(rig)
        self.assertEqual((status, data, headers["retry-after"]), (429, LIMIT, "60"))
        self.assertEqual([bearer(r) for r in rig.upstream.requests], [A, B])
        self.assertNotIn("account", rig.records()[0])
        self.send(rig)  # both are cooling now: no further tries
        self.assertEqual(len(rig.upstream.requests), 3)

    def test_first_account_tried_again_after_cooldown(self):
        rig = self.rig()
        self.send(rig)
        self.limited = set()  # the plan renewed
        later = time.time() + 31 * 60
        with mock.patch("getalmnc.accounts.time.time", return_value=later):
            self.send(rig)
        self.assertEqual(bearer(rig.upstream.requests[-1]), A)

    def test_first_account_stays_skipped_until_its_reset(self):
        rig = self.rig()
        self.send(rig)  # the reply says retry-after 60
        self.limited = set()
        with mock.patch("getalmnc.accounts.time.time", return_value=time.time() + 30):
            self.send(rig)
        self.assertEqual(bearer(rig.upstream.requests[-1]), B)
        self.limited = {A}  # back too early: still refused, the new reset time replaces the old
        with mock.patch("getalmnc.accounts.time.time", return_value=time.time() + 120):
            self.assertEqual(self.send(rig)[0], 200)
        self.assertEqual([bearer(r) for r in rig.upstream.requests[-2:]], [A, B])
        self.assertEqual(rig.records()[-1]["account"]["until"] > time.time() + 100, True)

    def test_notice_once_on_stderr(self):
        rig = self.rig()
        self.send(rig)
        self.send(rig)
        text = self.err.getvalue()
        self.assertEqual(text.count("is out of usage"), 1)
        self.assertIn(os.path.basename(self.work), text)
        self.assertRegex(text, r"until \d\d:\d\d")

    def test_token_never_logged(self):
        rig = self.rig()
        self.send(rig)
        self.send(rig)
        records = rig.records()
        with open(rig.log_path, encoding="utf-8") as handle:
            raw = handle.read()
        for tok in (A, B):
            self.assertNotIn(tok, raw)
            self.assertNotIn(tok, json.dumps(records))

    def test_until_is_the_spent_logins_reset(self):
        rig = self.rig(fallback=[self.work])  # the spent login is not in the list
        self.send(rig)
        until = rig.records()[0]["account"]["until"]
        self.assertAlmostEqual(until, time.time() + 60, delta=10)  # retry-after: 60

    def test_header_only_limit_switches(self):
        self.reply = b"{}"
        rig = self.rig()
        orig = rig.upstream.respond
        rig.upstream.respond = lambda req: (429, {"anthropic-ratelimit-unified-status": "rejected"}, b"{}")             if bearer(req) == A else orig(req)
        self.assertEqual(self.send(rig)[0], 200)
        self.assertEqual([bearer(r) for r in rig.upstream.requests], [A, B])

    def test_status_line_record_without_ts(self):
        cfg = {"accounts": {"fallback": [self.work], "cooldown_minutes": 30}}
        accounts.status_line(cfg, [{"account": {"switched": "w", "reason": "x"}}])  # must not raise

    def test_status_line(self):
        cfg = {"accounts": {"fallback": [self.work, folder(B, expires_in=5)], "cooldown_minutes": 30}}
        line = accounts.status_line(cfg, [{"ts": time.time(), "account": {"switched": "w", "reason": "x"}}])
        self.assertIn("(valid)", line)
        self.assertIn("no valid token", line)
        self.assertIn("in use: w", line)
        self.assertIn("cooling down until", line)
        self.assertTrue(callable(cli._status))


if __name__ == "__main__":
    unittest.main()


class RefreshTest(unittest.TestCase):
    PROXY_ENV = {"ANTHROPIC_BASE_URL": "http://127.0.0.1:1", "HTTPS_PROXY": "http://p", "https_proxy": "http://p",
                 "ALMNC_HOME": "/x", "KEEP_ME": "1",
                 "ANTHROPIC_AUTH_TOKEN": "t", "ANTHROPIC_API_KEY": "k", "CLAUDE_CODE_OAUTH_TOKEN": "o",
                 "_CLAUDE_CODE_ASSUME_FIRST_PARTY_BASE_URL": "1", "no_proxy": "h", "NO_PROXY": "h"}

    def test_child_gets_config_dir_and_no_proxy_variables(self):
        path = folder(B, expires_in=10)
        with mock.patch.dict(os.environ, self.PROXY_ENV),                 mock.patch("getalmnc.accounts.subprocess.run") as run:
            accounts.refresh(path, timeout=5)
        env = run.call_args.kwargs["env"]
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], path)
        self.assertEqual(env["KEEP_ME"], "1")
        for name in self.PROXY_ENV:
            if name != "KEEP_ME":
                self.assertNotIn(name, env)
        self.assertEqual(run.call_args.kwargs["cwd"], path)
        self.assertEqual(run.call_args.kwargs["timeout"], 5)

    def test_result_is_whether_the_token_is_valid_and_it_never_raises(self):
        path = folder(B)
        with mock.patch("getalmnc.accounts.subprocess.run"):
            self.assertTrue(accounts.refresh(path))
        stale = folder(B, expires_in=10)
        with mock.patch("getalmnc.accounts.subprocess.run"):
            self.assertFalse(accounts.refresh(stale))
        for fail in (OSError("no claude"), accounts.subprocess.TimeoutExpired("claude", 1)):
            with mock.patch("getalmnc.accounts.subprocess.run", side_effect=fail),                     mock.patch("getalmnc.accounts.log_error") as logged:
                self.assertFalse(accounts.refresh(stale))
            logged.assert_called_once()


class RefreshLockTest(unittest.TestCase):
    def test_concurrent_refreshes_of_one_folder_spawn_one_child(self):
        path = folder(B, expires_in=10)

        def child(*args, **kwargs):
            time.sleep(0.3)
            with open(os.path.join(path, ".credentials.json"), "w") as handle:
                json.dump({"claudeAiOauth": {"accessToken": B, "expiresAt": int((time.time() + 3600) * 1000)}}, handle)
        with mock.patch("getalmnc.accounts.subprocess.run", side_effect=child) as run:
            results = []
            threads = [threading.Thread(target=lambda: results.append(accounts.refresh(path))) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual((run.call_count, results), (1, [True, True]))


class LauncherTest(unittest.TestCase):
    def test_refresh_thread_starts_with_the_server_not_with_build(self):
        from getalmnc import launcher
        with mock.patch("getalmnc.launcher.proxy_mod.build", return_value=mock.MagicMock()),                 mock.patch.object(accounts, "start_refresh") as start:
            launcher.start({})
        start.assert_called_once()


class RefreshPassTest(unittest.TestCase):
    def test_only_tokens_near_expiry_are_refreshed(self):
        fresh, soon, gone = folder(A, expires_in=7200), folder(B, expires_in=600), folder("x", expires_in=-5)
        cfg = {"accounts": {"fallback": [fresh, soon, gone]}}
        with mock.patch.object(accounts, "refresh") as refresh:
            accounts.refresh_due(cfg)
        self.assertEqual([c.args[0] for c in refresh.call_args_list], [soon, gone])

    def test_nothing_runs_without_fallback(self):
        with mock.patch.object(accounts, "refresh") as refresh:
            accounts.refresh_due({"accounts": {"fallback": []}})
        refresh.assert_not_called()


class StartRefreshTest(unittest.TestCase):
    def test_first_pass_runs_at_once_without_blocking(self):
        ran = threading.Event()
        proxy = mock.Mock()
        proxy.cfg = {"accounts": {"fallback": ["x"]}}
        stop = threading.Event()
        self.addCleanup(stop.set)
        with mock.patch.object(accounts, "allowed", return_value=True),                 mock.patch.object(accounts, "refresh_due", side_effect=lambda cfg: ran.set()):
            accounts.start_refresh(proxy, every=3600, stop=stop)
            self.assertTrue(ran.wait(5))

    def setUp(self):
        accounts._failed.clear()
        self.addCleanup(accounts._failed.clear)

    def test_try_refresh_skips_a_folder_that_just_failed(self):
        with mock.patch.object(accounts, "refresh", return_value=False) as refresh:
            accounts.try_refresh("/never-seen-folder")
            accounts.try_refresh("/never-seen-folder")
        self.assertEqual(refresh.call_count, 1)
