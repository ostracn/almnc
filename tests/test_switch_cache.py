import io
import os
import tempfile
import time
import unittest
from unittest import mock

from helpers import Rig, sse
from test_accounts import A, B, LIMIT, bearer, folder

from getalmnc import accounts
from getalmnc.store import State


class Shrink:
    def transform(self, work, ctx):
        if ctx.recompact == "on":
            work["messages"] = work["messages"][-1:]


def turns(n):
    msgs = [{"role": "user", "content": "start the task"}]
    for i in range(n):
        msgs += [{"role": "assistant", "content": f"step {i}"}, {"role": "user", "content": f"go on {i}"}]
    return {"model": "claude-test", "messages": msgs}


class Base(unittest.TestCase):
    def setUp(self):
        accounts.reset()
        self.addCleanup(accounts.reset)
        for patch in (mock.patch("sys.stderr", io.StringIO()),
                      mock.patch.object(accounts, "allowed", return_value=True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.work = folder(B)
        self.limited = set()

    def rig(self, respond=None, **kw):
        def default(req):
            if bearer(req) in self.limited:
                return 429, {"content-type": "application/json", "retry-after": "60"}, LIMIT
            return 200, {"content-type": "text/event-stream"}, sse()
        rig = Rig(respond or default, overrides={"accounts.fallback": [self.work]}, **kw)
        self.addCleanup(rig.close)
        return rig


class CompactOnSwitch(Base):
    def test_switch_resend_is_compacted(self):
        rig = self.rig(layers=(Shrink(),))
        self.limited = {A}
        status, _, _ = rig.messages(turns(3), extra={"authorization": f"Bearer {A}"})
        self.assertEqual(status, 200)
        self.assertEqual([bearer(r) for r in rig.upstream.requests], [A, B])
        self.assertEqual(len(rig.sent(0)["messages"]), 7)
        self.assertEqual(len(rig.sent(1)["messages"]), 1)
        self.assertEqual(rig.records()[0]["bytes_out"], len(rig.upstream.requests[1]["body"]))

    def test_lane_moving_to_a_cooling_login_is_compacted(self):
        rig = self.rig(layers=(Shrink(),))
        rig.messages(turns(2), extra={"authorization": f"Bearer {A}"})
        accounts.mark(rig.proxy.cfg, A, time.time() + 600)
        rig.messages(turns(3), extra={"authorization": f"Bearer {A}"})
        self.assertEqual([bearer(r) for r in rig.upstream.requests], [A, B])
        self.assertEqual(len(rig.sent(1)["messages"]), 1)

    def test_same_login_is_not_compacted(self):
        rig = self.rig(layers=(Shrink(),))
        rig.messages(turns(2), extra={"authorization": f"Bearer {A}"})
        rig.messages(turns(3), extra={"authorization": f"Bearer {A}"})
        self.assertEqual(len(rig.sent(1)["messages"]), 7)

    def test_lane_login_survives_a_restart(self):
        state = State(os.path.join(tempfile.mkdtemp(), "state.db"))
        rig = self.rig(layers=(Shrink(),), state=state)
        rig.messages(turns(2), extra={"authorization": f"Bearer {A}"})
        rig.proxy.lane_login.clear()
        accounts.mark(rig.proxy.cfg, A, time.time() + 600)
        rig.messages(turns(3), extra={"authorization": f"Bearer {A}"})
        self.assertEqual([bearer(r) for r in rig.upstream.requests], [A, B])
        self.assertEqual(len(rig.sent(1)["messages"]), 1)


if __name__ == "__main__":
    unittest.main()
