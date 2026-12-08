import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401

from getalmnc import cli, config, launcher, profile  # noqa: E402


class RemovedCommands(unittest.TestCase):
    def test_every_removed_command_exits_1_without_launching(self):
        for name in cli.REMOVED:
            for argv in ([name], [name, "x", "--y"]):
                with self.subTest(argv=argv):
                    err = io.StringIO()
                    with mock.patch.object(launcher, "run", return_value=0) as run, contextlib.redirect_stderr(err):
                        code = cli.main(argv)
                    run.assert_not_called()
                    self.assertEqual(code, 1)
                    self.assertIn(name, err.getvalue())

    def test_removed_names_are_not_live_commands(self):
        self.assertFalse(set(cli.REMOVED) & set(cli.COMMANDS))

    def test_old_command_list_is_covered(self):
        old = {"skill", "pack", "route", "review-count", "cloud", "inspect-record", "inspect-fix", "ci-merge", "review-gate",
               "red-check", "playbook", "inspect-merge", "review-pass", "inspect-result"}
        self.assertEqual(old - set(cli.REMOVED), set())


class TreeStates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.user = root / "claude"
        self.user.mkdir()
        env = mock.patch.dict(os.environ, {"ALMNC_HOME": str(root / "home"), "CLAUDE_CONFIG_DIR": str(self.user)})
        env.start()
        self.addCleanup(env.stop)

    def tree(self, cfg=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.print_tree(cfg or config.load())
        return out.getvalue()

    def test_linked_stale_not_linked_off(self):
        (self.user / "agents").mkdir()
        (self.user / "agents" / "a.md").write_text("1")
        (self.user / "agents" / "b.md").write_text("1")
        (self.user / "skills" / "s").mkdir(parents=True)
        (self.user / "skills" / "s" / "SKILL.md").write_text("1")
        cfg = config.load()
        profile.mirror(self.user, profile.folder(), cfg)
        (self.user / "agents" / "b.md").write_text("2")
        (self.user / "agents" / "c.md").write_text("1")
        text = self.tree()
        self.assertRegex(text, r"\+ a\.md\s+linked")
        self.assertRegex(text, r"\+ b\.md\s+stale")
        self.assertRegex(text, r"\+ c\.md\s+not linked yet")
        cfg["profile"]["off_skills"] = ["s"]
        self.assertRegex(self.tree(cfg), r"\+ s\s+off")

    def test_dangling_link(self):
        (self.user / "commands").mkdir()
        (self.user / "commands" / "x.md").write_text("1")
        dst = profile.folder() / ".claude" / "commands" / "x.md"
        dst.parent.mkdir(parents=True)
        try:
            dst.symlink_to(self.user / "gone.md")
        except OSError:
            self.skipTest("no symlinks")
        self.assertRegex(self.tree(), r"\+ x\.md\s+dangling")

    def test_missing_or_unreadable_dirs_do_not_crash(self):
        self.assertIn("| + none", self.tree())
        (self.user / "agents").mkdir()
        real = Path.iterdir

        def boom(self_):
            if self_.name == "agents":
                raise PermissionError("denied")
            return real(self_)
        with mock.patch.object(Path, "iterdir", boom):
            self.assertIn("profile tree", self.tree())


if __name__ == "__main__":
    unittest.main()
