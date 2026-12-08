"""Launching does not import or call skills, and the scan_on_launch setting is gone."""
import inspect
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401

from getalmnc import config, launcher  # noqa: E402


class NoLaunchSkillCheck(unittest.TestCase):
    def test_run_does_not_touch_skills(self):
        src = inspect.getsource(launcher)
        self.assertNotIn("import skills", src)
        self.assertNotIn("skills.", src)
        self.assertNotIn("launch_check", src)

    def test_importing_launcher_does_not_import_skills(self):
        code = "import sys, getalmnc.launcher; sys.exit('getalmnc.skills' in sys.modules)"
        self.assertEqual(subprocess.run([sys.executable, "-c", code]).returncode, 0)

    def test_setting_removed(self):
        self.assertNotIn("scan_on_launch", config.DEFAULTS["skills"])


if __name__ == "__main__":
    unittest.main()
