import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401

from getalmnc import config, profile  # noqa: E402
from getalmnc.strip import StripLayer, _cut_hooks  # noqa: E402

HOOK = "SessionStart hook additional context: "
DOTTED = chr(0x130)
SHARP = chr(0xDF)


class SettingsAlone(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"ALMNC_HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.file = Path(tmp.name) / "config.json"

    def load(self, **p):
        self.file.write_text(json.dumps({"profile": p}))
        cfg = config.load()
        cfg["memory"]["enabled"] = False
        cfg["profile"]["agent_rules"] = False
        return cfg

    def strip(self, cfg, text):
        body = {"messages": [{"role": "user", "content": text}]}
        StripLayer().transform(body, SimpleNamespace(thread="main", cfg=cfg))
        return body["messages"][0]["content"]

    def test_defaults_change_nothing(self):
        cfg = self.load()
        text = "a\n" + HOOK + "anything\nmore"
        self.assertEqual(self.strip(cfg, text), text)
        user = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "keep"}]}]}}
        self.assertEqual(profile.curated_settings(user, cfg)["hooks"], user["hooks"])

    def test_each_setting_alone_has_its_effect(self):
        user = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "run zed-tool"},
                                              {"type": "command", "command": "keep"}]}]}}
        hook_in = [h["command"] for h in profile.curated_settings(user, self.load(off_hooks=["zed-tool"]))["hooks"]["Stop"][0]["hooks"]]
        self.assertEqual(hook_in, ["keep"])
        for key, value in (("off_plugins", ["zed-tool@m"]), ("off_skills", ["zed-tool"])):
            with self.subTest(key=key):
                cfg = self.load(**{key: value})
                out = profile.curated_settings(user, cfg)
                self.assertEqual([h["command"] for h in out["hooks"]["Stop"][0]["hooks"]], ["keep"])
                self.assertIn("zed-tool", json.dumps(out["enabledPlugins"] if key == "off_plugins" else out["skillOverrides"]))
                self.assertNotIn("private", self.strip(cfg, "a\n" + HOOK + "zed-tool private"))
        cfg = self.load(off_hook_text=["zed mode"])
        self.assertNotIn("ZED", self.strip(cfg, "a\n" + HOOK + "ZED MODE on\nrules"))
        cfg = self.load(strip_markers=[["<n>", "</n>"]])
        self.assertEqual(self.strip(cfg, "a\n" + HOOK + "<n>x</n> tail"), "a\n tail")
        cfg = self.load(disable_claudeai_connectors=True)
        self.assertTrue(profile.curated_settings({}, cfg)["disableClaudeAiConnectors"])
        mine = {"Stop": [{"hooks": [{"type": "prompt", "prompt": "p"}]}]}
        self.assertEqual(profile.curated_settings({}, self.load(hooks=mine))["hooks"], mine)

    def test_off_hook_matches_url_and_ignores_empty_pattern(self):
        cfg = self.load(off_hooks=["", "example.test"])
        self.assertTrue(profile.is_off_hook({"type": "http", "url": "http://example.test/x"}, cfg))
        self.assertFalse(profile.is_off_hook({"type": "command", "command": "other"}, cfg))
        self.assertFalse(profile.is_off_hook({"type": "command", "command": "x"}, self.load(off_hooks=[""])))

    def test_length_changing_case_maps_keep_offsets(self):
        for ch in (DOTTED, SHARP):
            text = ch * 3 + "\n" + HOOK + ch + " <N>\n" + ch * 2 + "\n</n> tail"
            self.assertEqual(_cut_hooks(text, [], (), (("<n>", "</n>"),)), ch * 3 + "\n" + " tail")
            self.assertEqual(_cut_hooks(HOOK + ch + " ZED\nrest", [], ("zed",)), "")

    def test_every_hook_type(self):
        ok = [{"type": "command", "command": "c"}, {"type": "command", "file": "f.py"},
              {"type": "prompt", "prompt": "p"}, {"type": "agent", "prompt": "p"},
              {"type": "http", "url": "http://x"}, {"type": "mcp_tool", "server": "s", "tool": "t"}]
        bad = [{"type": "command"}, {"type": "command", "command": 1}, {"type": "prompt"}, {"type": "agent"},
               {"type": "http"}, {"type": "mcp_tool", "server": "s"}, {"type": "mcp_tool", "tool": "t"},
               {"type": "nope", "command": "c"}, {"command": "c"}, {"type": 1}, "x", [], None]
        for h in ok:
            with self.subTest(ok=h):
                self.assertTrue(config._hooks_ok({"Stop": [{"hooks": [h]}]}))
                self.assertTrue(config._hooks_ok({"Stop": [{"matcher": "Write", "hooks": [h]}]}))
        for h in bad:
            with self.subTest(bad=h):
                self.assertFalse(config._hooks_ok({"Stop": [{"hooks": [h]}]}))
        for v in ({}, {"Stop": []}, {"Stop": [{"hooks": []}]}, {"Stop": [{"matcher": "", "hooks": []}]}):
            self.assertTrue(config._hooks_ok(v))
        for v in ([], "x", None, {"Stop": {}}, {"Stop": [1]}, {"Stop": [{}]}, {"Stop": [{"hooks": {}}]},
                  {"Stop": [{"matcher": 1, "hooks": []}]}):
            self.assertFalse(config._hooks_ok(v))


if __name__ == "__main__":
    unittest.main()
