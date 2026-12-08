import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from getalmnc import cli, config, launcher  # noqa: E402

CASES = [
    (["fix", "the", "bug"], [], "fix the bug"),
    (["skill", "scan", "x"], [], "skill scan x"),
    (["cheatsheet", "please"], [], "cheatsheet please"),
    (["fix the bug"], [], "fix the bug"),
    (["-p", "fix", "the", "bug"], ["-p"], "fix the bug"),
    (["--verbose", "fix", "the", "bug"], ["--verbose"], "fix the bug"),
    (["--model", "haiku", "fix", "the", "bug"], ["--model", "haiku"], "fix the bug"),
    (["--", "fix", "the", "bug"], [], "fix the bug"),
    (["C:/Program Files/app/main.py", "is", "broken"], [], "C:/Program Files/app/main.py is broken"),
]


class PromptWordsReachClaudeAsOnePrompt(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        (self.tmp / "user").mkdir()
        env = {"ALMNC_HOME": str(self.tmp / "home"), "CLAUDE_CONFIG_DIR": str(self.tmp / "user"), "ALMNC_HTTPS": "0"}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("ANTHROPIC_BASE_URL", "ALMNC_UPSTREAM", "ALMNC_CLAUDE", "ALMNC_DISABLE"):
            os.environ.pop(name, None)
        (self.tmp / "home").mkdir()

    def claude_argv(self, words):
        seen = []
        server = mock.MagicMock()
        server.server_address = ("127.0.0.1", 9)
        with mock.patch.object(launcher, "find_claude", return_value="claude"), \
                mock.patch.object(launcher, "shared", return_value=None), \
                mock.patch.object(launcher, "start", return_value=(mock.MagicMock(layers=[]), server, "http://127.0.0.1:9/t")), \
                mock.patch.object(launcher.subprocess, "call", side_effect=lambda argv, **_: seen.append(argv) or 0):
            self.assertEqual(cli.main(list(words)), 0)
        self.assertEqual(len(seen), 1)
        return seen[0][1:]

    def check_all(self):
        for words, kept, prompt in CASES:
            with self.subTest(words=words):
                argv = self.claude_argv(words)
                self.assertIn(prompt, argv)
                self.assertEqual(argv.count(prompt), 1)
                rest = [w for w in words if w not in kept and w != "--" and w != prompt]
                for word in rest:
                    self.assertNotIn(word, argv, f"{word!r} reaches claude as a separate argument, and claude takes only the first positional as the prompt: {argv}")
                for flag in kept:
                    self.assertIn(flag, argv)

    def test_memory_tools_and_profile_on(self):
        config.set_value("memory.enabled", "on")
        config.set_value("memory.tools", "on")
        config.set_value("profile.enabled", "on")
        self.check_all()

    def test_memory_tools_off(self):
        config.set_value("memory.tools", "off")
        self.check_all()

    def test_profile_off(self):
        config.set_value("profile.enabled", "off")
        self.check_all()

    def test_everything_off(self):
        config.set_value("memory.enabled", "off")
        config.set_value("profile.enabled", "off")
        self.check_all()

    def test_claude_alias(self):
        argv = self.claude_argv(["claude", "fix", "the", "bug"])
        self.assertIn("fix the bug", argv)
        self.assertNotIn("bug", argv)


if __name__ == "__main__":
    unittest.main()
