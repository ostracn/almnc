"""The login fallback is gone, so the proxy keeps none of its plumbing: no way to send a request on a token other than
the client's own, no forced re-warm for a switch, and no replayed 429."""
import inspect
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401  (sets ALMNC_HOME and the src path for this process)

from getalmnc import proxy  # noqa: E402


class NoFallbackLeftovers(unittest.TestCase):
    def test_send_cannot_swap_the_authorization(self):
        self.assertNotIn("authorization", inspect.signature(proxy.Handler._send).parameters)

    def test_rewarm_has_no_forced_switch(self):
        self.assertNotIn("force", inspect.signature(proxy.Handler._rewarm).parameters)

    def test_replay_is_gone(self):
        self.assertFalse(hasattr(proxy, "Replay"))


if __name__ == "__main__":
    unittest.main()
