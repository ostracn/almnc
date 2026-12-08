import ast
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from getalmnc import config, family  # noqa: E402

ROOT = Path(__file__).parent.parent


def leaves(node, prefix=""):
    for key, value in node.items():
        if isinstance(value, dict) and value:
            yield from leaves(value, f"{prefix}{key}.")
        else:
            yield f"{prefix}{key}"


class FamilyParseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(family.refresh)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.agents = Path(tmp.name) / "agents"
        self.agents.mkdir()

    def test_model_value_variants(self):
        cases = {
            "a.md": b"---\nname: x\nmodel: Nova\n---\nbody\n",
            "b.md": b"---\nname: x\nmodel: 'Claude-Lyra-2'\n---\n",
            "c.md": b'---\nname: x\nmodel: "orion"  # note\n---\n',
            "d.md": b"---\r\nname: x\r\nmodel: vega\r\n---\r\nbody\r\n",
            "e.md": b"\xef\xbb\xbf---\nname: x\nmodel: Atlas\n---\n",
            "f.md": b"\xef\xbb\xbf---\r\nname: x\r\nmodel: 'Deneb' # c\r\n---\r\n",
        }
        for name, raw in cases.items():
            (self.agents / name).write_bytes(raw)
        family.refresh()
        for want in ("nova", "lyra", "orion", "vega", "atlas", "deneb"):
            with self.subTest(want=want):
                self.assertIn(want, family.FAMILIES)
        self.assertEqual(family.family("Claude-Nova-9"), "nova")


class ReadmeKeysTest(unittest.TestCase):
    def test_readme_setting_keys_match_defaults(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        section = text.split("| Key | Default | Meaning |", 1)[1].split("\n\n", 1)[0]
        documented = set(re.findall(r"^\| `([a-z_.]+)` \|", section, re.M))
        real = set(leaves(config.DEFAULTS))
        for key in sorted(documented):
            with self.subTest(documented=key):
                self.assertTrue(key in real or key in config.DEFAULTS, f"README documents {key}, absent from DEFAULTS")
        for gone in ("cheatsheet.mode", "lessons.enabled", "startup.lean_rules", "startup.lean_level", "startup.lean_rules_text"):
            with self.subTest(removed=gone):
                self.assertNotIn(gone, real)
                self.assertNotIn(gone, documented)
        self.assertNotIn("cheatsheet", config.DEFAULTS)
        self.assertNotIn("lessons", config.DEFAULTS)
        self.assertNotIn("cheatsheet", config._OFF)
        self.assertNotIn("lessons", config._OFF)

    def test_off_targets_exist_in_defaults(self):
        for name, items in config._OFF.items():
            for section, key, _ in items:
                with self.subTest(name=name, key=key):
                    self.assertIn(key, config.DEFAULTS[section])


if __name__ == "__main__":
    unittest.main()
