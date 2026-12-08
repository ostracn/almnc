import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from getalmnc import config  # noqa: E402

ROOT = Path(__file__).parent.parent
STARTUP_ON = {"system_prefix": True, "force_agents": True, "agent_chars": 160, "strip_spawn_rule": True}


class DisableNamesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"ALMNC_HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ALMNC_DISABLE", None)
        Path(tmp.name, "config.json").write_text(json.dumps({"startup": STARTUP_ON, "keepalive": {"enabled": True}}), encoding="utf-8")

    def load(self, names):
        with mock.patch.dict(os.environ, {"ALMNC_DISABLE": names}):
            return config.load()

    def test_startup_and_all_switch_off_every_startup_layer(self):
        for names in ("startup", "all", "memory,startup"):
            got = self.load(names)["startup"]
            with self.subTest(ALMNC_DISABLE=names):
                self.assertEqual({k: got[k] for k in STARTUP_ON},
                                 {"system_prefix": False, "force_agents": False, "agent_chars": 0, "strip_spawn_rule": False})

    def test_every_documented_name_switches_something_off(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        para = re.search(r"For one run, `ALMNC_DISABLE=([^`]*)`(.*?)`ALMNC_HOME`", text, re.S)
        self.assertIsNotNone(para, "the README no longer documents ALMNC_DISABLE")
        names = set(para.group(1).split(",")) | set(re.findall(r"`([a-z_]+)`", para.group(2)))
        names.discard("all")
        baseline = self.load("")
        for name in sorted(names):
            with self.subTest(ALMNC_DISABLE=name):
                self.assertIn(name, config._OFF, f"the README lists ALMNC_DISABLE={name}, which config.load ignores")
                self.assertNotEqual(self.load(name), baseline, f"ALMNC_DISABLE={name} changes no setting")


if __name__ == "__main__":
    unittest.main()
