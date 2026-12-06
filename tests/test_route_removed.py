import io
import unittest
from contextlib import redirect_stderr
from unittest import mock

from getalmnc import cli, config


class RouteRemoved(unittest.TestCase):
    def test_route_command_exits_1_without_launching(self):
        err = io.StringIO()
        with mock.patch.object(cli.launcher, "run") as run, redirect_stderr(err):
            self.assertEqual(cli.main(["route", "status"]), 1)
        run.assert_not_called()
        self.assertIn("removed", err.getvalue())

    def test_old_routing_keys_are_ignored(self):
        with mock.patch.object(config, "_file", return_value={"routing": {"mode": "all", "effort": "bad"}}):
            self.assertNotIn("routing", config.DEFAULTS)
            config.load()


if __name__ == "__main__":
    unittest.main()
