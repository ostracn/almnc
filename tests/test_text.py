import subprocess
import sys
import unittest
from pathlib import Path

from getalmnc import cheatsheet

SRC = Path(__file__).resolve().parent.parent / "src"
SAMPLES = [
    "key sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789 end",
    "password=hunter2hunter2",
    "Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456",
    "hello world",
    "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
]
EXPECTED = ["key [key removed] end", "password=[removed]", "Authorization: Bearer [removed]", "hello world", "[key removed]"]
MODULES = ["proxy", "memory", "report", "library", "cheatsheet", "launcher", "cli", "mcp", "profile", "config"]


class RedactTest(unittest.TestCase):
    def test_redact_lives_in_getalmnc_text(self):
        from getalmnc.text import redact
        self.assertEqual([redact(s) for s in SAMPLES], EXPECTED)

    def test_redact_matches_the_playbook_original(self):
        try:
            from getplaybook.text import redact as original
        except ImportError:
            self.skipTest("getplaybook is not installed")
        from getalmnc.text import redact
        self.assertEqual([redact(s) for s in SAMPLES], [original(s) for s in SAMPLES])


class NoPlaybookTest(unittest.TestCase):
    def test_getalmnc_imports_without_getplaybook(self):
        code = f"import sys\nsys.path.insert(0, {str(SRC)!r})\nsys.modules['getplaybook'] = None\n" + "".join(f"import getalmnc.{m}\n" for m in MODULES)
        done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr[-600:])

    def test_the_playbook_files_are_gone(self):
        for name in ("playbook_layer.py", "_pbind.py"):
            self.assertFalse((SRC / "getalmnc" / name).exists(), name)

    def test_the_cheatsheet_has_no_playbook_text(self):
        from test_routing import MEDIUM
        for sub in (False, True):
            self.assertNotIn("playbook", cheatsheet.text_for(MEDIUM, sub).lower())
        self.assertFalse(hasattr(cheatsheet, "index"))


    def test_no_playbook_config_and_no_playbook_hook(self):
        import copy
        import json
        from getalmnc import config, profile
        cfg = copy.deepcopy(config.DEFAULTS)
        self.assertNotIn("playbooks", cfg)
        out = profile.curated_settings({"model": "x"}, cfg)
        self.assertNotIn("getplaybook", json.dumps(out))
