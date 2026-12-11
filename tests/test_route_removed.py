import io
import unittest
from contextlib import redirect_stderr
from unittest import mock

from getalmnc import cli, config


class RetiredWordGuard(unittest.TestCase):
    def test_route_and_cloud_exit_1_with_message_without_launching(self):
        for word in ("route", "cloud"):
            err = io.StringIO()
            with mock.patch.object(cli.launcher, "run") as run, redirect_stderr(err):
                self.assertEqual(cli.main([word, "status"]), 1)
            run.assert_not_called()
            self.assertIn(f"almnc {word}: this command was removed", err.getvalue())

    def test_worker_message_gives_reason(self):
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(cli.main(["worker"]), 1)
        self.assertIn("almux", err.getvalue())

    def test_retired_words_are_not_commands_and_other_words_launch(self):
        for word in cli.RETIRED:
            self.assertNotIn(word, cli.COMMANDS)
        self.assertEqual(set(cli.RETIRED), {"worker", "route", "cloud"})
        with mock.patch.object(cli.launcher, "run", return_value=0) as run, mock.patch.object(cli.config, "load"):
            self.assertEqual(cli.main(["notaword"]), 0)
            run.assert_called_once()

    def test_claude_form_passes_retired_word_to_claude(self):
        with mock.patch.object(cli.launcher, "run", return_value=0) as run, mock.patch.object(cli.config, "load"):
            self.assertEqual(cli.main(["claude", "worker"]), 0)
            self.assertEqual(run.call_args[0][0], ["worker"])


class OldRoutingKeys(unittest.TestCase):
    def test_old_routing_keys_are_ignored(self):
        with mock.patch.object(config, "_file", return_value={"routing": {"mode": "all", "effort": "bad"}}):
            self.assertNotIn("routing", config.DEFAULTS)
            config.load()


if __name__ == "__main__":
    unittest.main()
