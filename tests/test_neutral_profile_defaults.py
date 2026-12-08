import copy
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

OLD = {"off_plugins": ["old-a@market", "old-b@market"], "off_skills": ["old-skill"], "off_hooks": ["oldhook"]}


class NeutralDefaults(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"ALMNC_HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.cfg_file = Path(tmp.name) / "config.json"

    def write(self, profile_cfg):
        self.cfg_file.write_text(json.dumps({"profile": profile_cfg}))

    def settings(self, user=None):
        cfg = config.load()
        cfg["memory"]["enabled"] = False
        cfg["profile"]["agent_rules"] = False
        return profile.curated_settings(user or {}, cfg)

    def test_defaults_are_empty(self):
        p = config.DEFAULTS["profile"]
        for key in ("off_plugins", "off_skills", "off_hooks", "off_hook_text", "strip_markers"):
            self.assertEqual(p[key], [])
        self.assertEqual(p["hooks"], {})
        self.assertIs(p["disable_claudeai_connectors"], False)

    def test_no_personal_name_in_src(self):
        words = ("logbook", "pocketbook", "claude-mem", "thedotmack", "getlogbook", "ponytail")
        for path in (Path(__file__).parent.parent / "src").rglob("*"):
            if path.is_file() and path.suffix in (".py", ".md", ".json"):
                text = path.read_text(encoding="utf-8").lower()
                for word in words:
                    self.assertNotIn(word, text, f"{word} in {path}")

    def test_default_settings_have_no_overrides(self):
        out = self.settings()
        self.assertEqual(out["enabledPlugins"], {})
        self.assertEqual(out["skillOverrides"], {})
        self.assertNotIn("disableClaudeAiConnectors", out)

    def test_connectors_option(self):
        self.write({"disable_claudeai_connectors": True})
        self.assertIs(self.settings()["disableClaudeAiConnectors"], True)
        self.write({"disable_claudeai_connectors": False})
        self.assertNotIn("disableClaudeAiConnectors", self.settings())

    def test_old_values_give_old_output(self):
        self.write({**OLD, "disable_claudeai_connectors": True})
        user = {"enabledPlugins": {"x@y": True}, "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "run oldhook"},
                                                                              {"type": "command", "command": "keep"}]}]}}
        out = self.settings(user)
        self.assertEqual(out["enabledPlugins"], {"x@y": True, "old-a@market": False, "old-b@market": False})
        self.assertEqual(out["skillOverrides"], {"old-skill": "off"})
        self.assertIs(out["disableClaudeAiConnectors"], True)
        self.assertEqual(out["hooks"], {"Stop": [{"hooks": [{"type": "command", "command": "keep"}]}]})

    HOOKS = {"SessionStart": [{"matcher": "startup", "hooks": [{"type": "command", "command": "mine"}]}],
             "Stop": [{"hooks": [{"type": "command", "command": "bye"}]}]}

    def test_hooks_merge_beside_builtin_and_user_hooks(self):
        self.write({"hooks": self.HOOKS})
        cfg = config.load()
        user = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "user"}]}]}}
        out = profile.curated_settings(user, cfg)
        start = [h["command"] for g in out["hooks"]["SessionStart"] for h in g["hooks"]]
        self.assertTrue(any("memory banner" in c for c in start))
        self.assertEqual(start[-1], "mine")
        self.assertEqual([h["command"] for g in out["hooks"]["Stop"] for h in g["hooks"]], ["user", "bye"])
        self.assertIn("SubagentStart", out["hooks"])
        self.assertEqual(cfg["profile"]["hooks"], self.HOOKS)

    def test_bad_hooks_are_ignored_with_a_warning(self):
        for bad in ([], {"Stop": "x"}, {"Stop": [{"hooks": [{"type": "command"}]}]}, {"Stop": [{"hooks": "x"}]}, {"Stop": [3]}):
            with self.subTest(bad=bad):
                self.write({"hooks": bad})
                err = io.StringIO()
                with redirect_stderr(err):
                    cfg = config.load()
                self.assertEqual(cfg["profile"]["hooks"], {})
                self.assertEqual(len(err.getvalue().strip().splitlines()), 1)

    def test_set_value_checks_shape(self):
        self.assertEqual(config.set_value("profile.hooks", json.dumps(self.HOOKS)), self.HOOKS)
        with self.assertRaises(TypeError):
            config.set_value("profile.hooks", '{"Stop": "x"}')
        with self.assertRaises(TypeError):
            config.set_value("profile.strip_markers", '[["only-one"]]')
        self.assertEqual(config.set_value("profile.strip_markers", '[["<a>", "</a>"]]'), [["<a>", "</a>"]])
        self.assertEqual(json.loads(self.cfg_file.read_text())["profile"]["hooks"], self.HOOKS)

    def strip(self, text, markers):
        cfg = copy.deepcopy(config.DEFAULTS)
        cfg["profile"]["strip_markers"] = markers
        body = {"messages": [{"role": "user", "content": text}]}
        StripLayer().transform(body, SimpleNamespace(thread="main", cfg=cfg))
        return body["messages"][0]["content"]

    def test_strip_markers(self):
        text = "a\nSessionStart hook additional context: <Notes>\nsecret\n</notes> tail\nmore"
        self.assertEqual(self.strip(text, [["<notes>", "</notes>"]]), "a\n tail\nmore")
        self.assertEqual(self.strip(text, []), text)
        other = "a\nSessionStart hook additional context: keep me\nmore"
        self.assertEqual(self.strip(other, [["<notes>", "</notes>"]]), other)


if __name__ == "__main__":
    unittest.main()
