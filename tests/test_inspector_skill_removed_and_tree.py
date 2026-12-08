"""The old `almnc skill` words fall through to a Claude session, and doctor's tree says linked only when the profile holds the user's current item."""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401

from getalmnc import cli, config, launcher, profile  # noqa: E402


class _Isolated(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.user = self.root / "claude"
        self.user.mkdir()
        env = mock.patch.dict(os.environ, {"ALMNC_HOME": str(self.root / "home"), "CLAUDE_CONFIG_DIR": str(self.user)})
        env.start()
        self.addCleanup(env.stop)


# owner chose: removed commands are not blocked; unknown words start a session with them as the prompt
class SkillCommandRemoved(_Isolated):
    OLD = (
        ["skill"],
        ["skill", "scan", "https://github.com/someone/skills"],
        ["skill", "scan", "."],
        ["skill", "audit"],
        ["skill", "audit", "--again"],
        ["skill", "accept", "some-skill"],
        ["skill", "unaccept", "some-skill"],
    )

    def test_old_skill_commands_start_a_session_with_them_as_the_prompt(self):
        for argv in self.OLD:
            with self.subTest(argv=argv):
                with mock.patch.object(launcher, "run", return_value=0) as run, contextlib.redirect_stdout(io.StringIO()):
                    code = cli.main(argv)
                run.assert_called_once()
                self.assertEqual(run.call_args[0][0], argv)
                self.assertEqual(code, 0)


class TreeStateMatchesProfile(_Isolated):
    def setUp(self):
        super().setUp()
        for kind in ("skills", "agents", "commands"):
            (self.user / kind).mkdir()
        (self.user / "skills" / "keep").mkdir()
        (self.user / "skills" / "keep" / "SKILL.md").write_text("v1")
        (self.user / "skills" / "fresh").mkdir()
        (self.user / "skills" / "fresh" / "SKILL.md").write_text("v1")
        (self.user / "agents" / "helper.md").write_text("v1")
        (self.user / "agents" / "steady.md").write_text("v1")
        (self.user / "commands" / "go.md").write_text("v1")
        (self.user / "commands" / "still.md").write_text("v1")
        profile.mirror(self.user, profile.folder(), config.load())
        copy = profile.folder() / ".claude" / "skills" / "keep"
        profile._remove(copy)
        shutil.copytree(self.user / "skills" / "keep", copy)

    def doctor(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("getalmnc.upstream.open_socket"), mock.patch("ssl.SSLContext.wrap_socket"), mock.patch("getalmnc.launcher.find_claude", return_value="claude"):
            cli.main(["doctor"])
        return out.getvalue().split("profile tree", 1)[1]

    def test_items_changed_since_the_last_launch_do_not_say_linked(self):
        (self.user / "agents" / "helper.md").write_text("v2 edited after the last launch")
        (self.user / "commands" / "go.md").write_text("v2 edited after the last launch")
        (self.user / "skills" / "keep" / "extra.md").write_text("added after the last launch")
        text = self.doctor()
        for name in ("keep", "helper.md", "go.md"):
            with self.subTest(item=name):
                self.assertNotRegex(text, rf"\+ {name}\s+linked\b")
        for name in ("fresh", "steady.md", "still.md"):
            with self.subTest(item=name):
                self.assertRegex(text, rf"\+ {name}\s+linked\b")


if __name__ == "__main__":
    unittest.main()
