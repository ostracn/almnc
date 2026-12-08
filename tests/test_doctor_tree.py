"""Doctor prints an ASCII tree of the profile against ~/.claude; the skill scanner is gone."""
import contextlib
import importlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401

from getalmnc import cli, config, profile  # noqa: E402


class DoctorTree(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.user = Path(tmp.name) / "claude"
        (self.user / "skills" / "keep").mkdir(parents=True)
        (self.user / "skills" / "tidy").mkdir()
        (self.user / "agents").mkdir()
        (self.user / "agents" / "helper.md").write_text("x")
        (self.user / "settings.json").write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"command": "run runme now"}]}]}}))
        env = mock.patch.dict(os.environ, {"ALMNC_HOME": str(Path(tmp.name) / "home"), "CLAUDE_CONFIG_DIR": str(self.user)})
        env.start()
        self.addCleanup(env.stop)
        config.set_value("profile.off_plugins", '["tidy@market"]')
        config.set_value("profile.off_skills", '["tidy"]')
        config.set_value("profile.off_hooks", '["runme"]')

    def doctor(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("getalmnc.upstream.open_socket"), mock.patch("ssl.SSLContext.wrap_socket"), mock.patch("getalmnc.launcher.find_claude", return_value="claude"):
            code = cli.main(["doctor"])
        return code, out.getvalue()

    def test_tree_shows_profile_and_off_lists(self):
        _, text = self.doctor()
        self.assertIn(str(profile.folder()), text)
        self.assertIn(str(self.user), text)
        self.assertIn("tidy@market", text)
        self.assertIn("runme", text)

    def test_tree_marks_linked_and_off(self):
        text = self.doctor()[1]
        self.assertRegex(text, r"keep\s+not linked yet")
        self.assertRegex(text, r"tidy\s+off")
        self.assertRegex(text, r"helper.md\s+not linked yet")
        profile.mirror(self.user, profile.folder(), config.load())
        text = self.doctor()[1]
        self.assertRegex(text, r"keep\s+linked")
        self.assertRegex(text, r"helper.md\s+linked")

    def test_tree_is_ascii_and_exit_code_unchanged(self):
        code, text = self.doctor()
        tree = text.split("profile tree", 1)[1]
        tree.encode("ascii")
        self.assertEqual(code, 0)

    def test_no_skillspector_and_no_skill_command(self):
        self.assertNotIn("skillspector", self.doctor()[1].lower())
        self.assertNotIn("skill", cli.COMMANDS)
        self.assertNotIn("SkillSpector", cli.USAGE)
        self.assertNotIn("almnc skill", cli.USAGE)
        with self.assertRaises(ImportError):
            importlib.import_module("getalmnc.skills")

    def test_config_has_no_scan_keys(self):
        for key in ("scan_on_launch", "scan", "accepted", "scanner", "scan_timeout"):
            self.assertNotIn(key, config.DEFAULTS["skills"])


if __name__ == "__main__":
    unittest.main()
