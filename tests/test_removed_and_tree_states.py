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


# owner chose: removed commands are not blocked; unknown words start a session with them as the prompt
class RemovedCommandsFallThrough(unittest.TestCase):
    def test_old_command_names_start_a_session(self):
        for name in ("skill", "pack", "review-count", "inspect-record", "inspect-fix", "ci-merge", "review-gate",
                     "red-check", "playbook", "inspect-merge", "review-pass", "inspect-result"):
            for argv in ([name], [name, "x", "--y"]):
                with self.subTest(argv=argv):
                    with mock.patch.object(launcher, "run", return_value=0) as run:
                        code = cli.main(argv)
                    run.assert_called_once()
                    self.assertEqual(run.call_args[0][0], argv)
                    self.assertEqual(code, 0)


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
