import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401

from getalmnc import config, profile  # noqa: E402
from getalmnc.strip import StripLayer  # noqa: E402

HOOK = "SessionStart hook additional context: "


class InspectorNeutralProfile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"ALMNC_HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.cfg_file = Path(tmp.name) / "config.json"

    def load(self, profile_cfg):
        self.cfg_file.write_text(json.dumps({"profile": profile_cfg}))
        err = io.StringIO()
        with redirect_stderr(err):
            cfg = config.load()
        return cfg, err.getvalue()

    def run_strip(self, cfg, messages):
        body = {"messages": messages}
        StripLayer().transform(body, SimpleNamespace(thread="main", cfg=cfg))
        return body["messages"]

    def test_each_strip_setting_works_without_the_others(self):
        banner = HOOK + "ZED MODE ACTIVE\nrules of the mode"
        notes = HOOK + "<notes>\nprivate\n</notes>"
        cases = {"off_hook_text": ({"off_hook_text": ["ZED MODE"]}, banner, "ZED MODE"),
                 "strip_markers": ({"strip_markers": [["<notes>", "</notes>"]]}, notes, "private"),
                 "off_plugins": ({"off_plugins": ["zed@market"]}, HOOK + "zed plugin says hi", "zed plugin")}
        for key, (setting, hook, gone) in cases.items():
            cfg, _ = self.load(setting)
            shapes = {"string": [{"role": "user", "content": "a\n" + hook + "\n\n<system-reminder>x</system-reminder>"}],
                      "block": [{"role": "user", "content": [{"type": "text", "text": "a\n" + hook + "\n\n<system-reminder>x</system-reminder>"}]}],
                      "system": [{"role": "system", "content": hook}]}
            for shape, messages in shapes.items():
                with self.subTest(setting=key, shape=shape):
                    out = json.dumps(self.run_strip(cfg, messages))
                    self.assertNotIn(gone, out)

    def test_marker_cut_keeps_the_text_after_the_close_marker_whatever_the_case(self):
        dotted = "\u0130"
        cases = {"before the hook": (dotted + "\n" + HOOK + "<notes>\nsecret\n</notes> tail\nmore", dotted + "\n tail\nmore"),
                 "before the open marker": ("a\n" + HOOK + dotted * 2 + " <notes>\nsecret\n</notes> tail\nmore", "a\n tail\nmore"),
                 "between the markers": ("a\n" + HOOK + "<notes>\n" + dotted * 3 + "\n</notes> tail\nmore", "a\n tail\nmore"),
                 "upper-case close": ("a\n" + HOOK + "<Notes>\n" + dotted + "\n</NOTES> tail\nmore", "a\n tail\nmore")}
        cfg, _ = self.load({"strip_markers": [["<notes>", "</notes>"]]})
        for name, (text, want) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.run_strip(cfg, [{"role": "user", "content": text}])[0]["content"], want)

    def test_every_claude_code_hook_type_is_accepted(self):
        hooks = {"Stop": [{"hooks": [{"type": "prompt", "prompt": "Is the task finished? $ARGUMENTS"}]}],
                 "PostToolUse": [{"matcher": "Write", "hooks": [{"type": "http", "url": "http://127.0.0.1:9/hook"}]}],
                 "SessionStart": [{"hooks": [{"type": "command", "command": "mine"}]}]}
        self.assertEqual(config.set_value("profile.hooks", json.dumps(hooks)), hooks)
        cfg, err = self.load({"hooks": hooks})
        self.assertEqual(err, "")
        self.assertEqual(cfg["profile"]["hooks"], hooks)
        cfg["memory"]["enabled"] = False
        cfg["profile"]["agent_rules"] = False
        self.assertEqual(profile.curated_settings({}, cfg)["hooks"], hooks)
        with self.assertRaises(TypeError):
            config.set_value("profile.hooks", json.dumps({"Stop": [{"hooks": [{"type": "command"}]}]}))


if __name__ == "__main__":
    unittest.main()
