"""A retired command word must not start Claude Code.

almux (crates/proxy/src/compaction.rs) still spawns `almnc worker` with piped stdin and respawns it whenever it is
lost. Falling through to the launcher would start a Claude Code session (and a proxy) as almux's child on every
respawn. Every retired word (worker, and the route and cloud stubs it replaced) must exit non-zero, say it was
removed, and never call the launcher, whatever arguments follow it.
"""
import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401

from getalmnc import cli  # noqa: E402

RETIRED = ("worker", "route", "cloud")


class RetiredCommandsDoNotLaunch(unittest.TestCase):
    def test_retired_words_exit_nonzero_without_launching(self):
        for word in RETIRED:
            for rest in ([], ["x"], ["--help"], ["status", "-p", "hi"]):
                with self.subTest(argv=[word, *rest]):
                    err = io.StringIO()
                    with mock.patch.object(cli.launcher, "run", return_value=0) as run, \
                            redirect_stderr(err), redirect_stdout(io.StringIO()), \
                            mock.patch("sys.stdin", io.StringIO('{"call": "hello"}\n')):
                        code = cli.main([word, *rest])
                    run.assert_not_called()
                    self.assertNotEqual(code, 0)
                    self.assertIn("removed", err.getvalue())


if __name__ == "__main__":
    unittest.main()
