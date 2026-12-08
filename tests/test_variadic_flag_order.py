import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from getalmnc import config, launcher, profile  # noqa: E402

STUB = "import json, sys\nprint(json.dumps(sys.argv[1:]))\n"


class VariadicFlagOrder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        env = mock.patch.dict(os.environ, {"ALMNC_HOME": tmp.name, "CLAUDE_CONFIG_DIR": str(self.tmp / "user")})
        env.start()
        self.addCleanup(env.stop)
        (self.tmp / "user").mkdir()
        self.cfg = config.load()
        self.cfg["memory"].update(enabled=True, tools=True)

    def launch_args(self, args):
        return launcher.one_prompt(launcher.with_profile(launcher.with_memory_tools(list(args), self.cfg), self.cfg))

    def test_no_variadic_flag_is_followed_by_a_separate_value(self):
        for flag in ("--mcp-config", "--add-dir"):
            self.assertNotIn(flag, self.launch_args(["skill", "scan", "x"]))

    def test_leading_words_stay_after_every_flag(self):
        for words, tail in ((["skill", "scan", "x"], ["skill scan x"]), (["cheatsheet"], ["cheatsheet"]), (["fix the bug"], ["fix the bug"]), (["-p", "hi"], ["-p", "hi"]), (["--", "hi"], ["--", "hi"])):
            args = self.launch_args(words)
            self.assertEqual(args[-len(tail):], tail)
            words = tail
            for flag in args[:-len(words)]:
                self.assertTrue(flag.startswith("--") or not flag.startswith("-"))
            self.assertTrue(any(a.startswith("--mcp-config=") for a in args))
            self.assertTrue(any(a.startswith("--add-dir=") for a in args))

    def test_users_own_mcp_flags_are_kept(self):
        args = self.launch_args(["--mcp-config", "mine.json", "hi"])
        self.assertEqual(args[-3:], ["--mcp-config", "mine.json", "hi"])
        strict = self.launch_args(["--strict-mcp-config", "hi"])
        self.assertFalse(any(a.startswith("--mcp-config") for a in strict))

    def test_claude_receives_the_words_as_positionals(self):
        stub = self.tmp / "stub.py"
        stub.write_text(STUB)
        import json
        import subprocess
        for words in (["skill scan x"], ["a quoted prompt"], ["-p", "last"]):
            out = subprocess.run([sys.executable, str(stub), *self.launch_args(words)], capture_output=True, text=True, check=True).stdout
            got = json.loads(out)
            self.assertEqual(got[-len(words):], words)
            self.assertEqual(self.launch_args(["skill", "scan", "x"])[-1], "skill scan x")
            self.assertEqual([a for a in got if not a.startswith("--") and a not in words and "," not in a and os.sep not in a and "/" not in a], [])


if __name__ == "__main__":
    unittest.main()
