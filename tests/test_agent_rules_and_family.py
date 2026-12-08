import importlib
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from getalmnc import cli, config, family, profile  # noqa: E402


class FamilyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(family.refresh)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.agents = Path(self.tmp.name) / "agents"
        self.agents.mkdir()

    def agent(self, name, model):
        (self.agents / name).write_text(f"---\nname: x\nmodel: {model}\n---\nbody model: nope\n", encoding="utf-8")

    def test_static_table_and_alias(self):
        family.refresh()
        self.assertEqual(family.family("claude-sonnet-4-5"), "sonnet")
        self.assertEqual(family.family("mythos-1"), "fable")
        self.assertEqual(family.family("gpt-9"), "")

    def test_refresh_reads_model_lines(self):
        self.agent("a.md", "claude-nova-2")
        self.agent("b.md", "inherit")
        self.agent(".hidden.md", "ghost")
        (self.agents / "notes.txt").write_text("---\nmodel: ghost2\n---\n")
        family.refresh()
        self.assertEqual(family.family("claude-nova-2-x"), "nova")
        self.assertEqual(family.family("ghost"), "")
        self.assertEqual(family.family("ghost2"), "")
        self.assertNotIn("inherit", family.FAMILIES)
        self.assertNotIn("nope", family.FAMILIES)

    def test_missing_folder_falls_back(self):
        self.agents.rmdir()
        family.refresh()
        self.assertEqual(family.FAMILIES, ("opus", "sonnet", "haiku", "fable"))


class RulesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"ALMNC_HOME": self.tmp.name, "CLAUDE_CONFIG_DIR": self.tmp.name + "/claude"})
        env.start()
        self.addCleanup(env.stop)
        self.cfg = config.load()

    def hook_out(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli._memory(["agent-rules"]), 0)
        return buf.getvalue()

    def test_packaged_text_with_handover(self):
        out = json.loads(self.hook_out())["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "SubagentStart")
        self.assertIn("handing work back", out["additionalContext"])
        self.assertIn("commands you ran", out["additionalContext"])

    def test_switch_off_prints_nothing(self):
        config.set_value("profile.agent_rules", "off")
        self.assertEqual(self.hook_out(), "")
        self.assertNotIn("SubagentStart", profile.curated_settings({}, config.load()).get("hooks", {}))

    def test_override_text(self):
        config.set_value("profile.agent_rules_text", "my rules")
        self.assertEqual(json.loads(self.hook_out())["hookSpecificOutput"]["additionalContext"], "my rules")

    def test_hook_installed_by_default(self):
        hooks = profile.curated_settings({}, self.cfg)["hooks"]["SubagentStart"]
        self.assertIn("memory agent-rules", hooks[0]["hooks"][0]["command"])

    def test_profile_claude_md_has_lead_and_skills_without_a_user_file(self):
        text = profile.claude_md(Path(self.tmp.name) / "none", self.cfg)
        self.assertIn("Working in this repository", text)
        self.assertIn("## Skills and agents", text)
        self.assertNotIn("almux adopt", text)

    def test_profile_claude_md_keeps_user_text(self):
        user = Path(self.tmp.name) / "claude"
        user.mkdir()
        (user / "CLAUDE.md").write_text("# Mine\nhello\n", encoding="utf-8")
        text = profile.claude_md(user, self.cfg)
        self.assertTrue(text.startswith("# Mine"))
        self.assertIn("Skills and agents", text)

    def test_removed_modules_gone(self):
        for name in ("cheatsheet", "lessons"):
            with self.assertRaises(ImportError):
                importlib.import_module("getalmnc." + name)
        self.assertNotIn("cheatsheet", self.cfg)
        self.assertNotIn("lessons", self.cfg)
        self.assertNotIn("lean_rules", self.cfg["startup"])
        self.assertNotIn("cheatsheet", cli.COMMANDS)
        self.assertNotIn("lessons", cli.COMMANDS)


if __name__ == "__main__":
    unittest.main()
