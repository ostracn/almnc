import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from getalmnc import family

IDS = {
    "sonnet": "sonnet",
    "claude-sonnet-4@20250514": "sonnet",
    "arn:aws:bedrock:us-east-1:123456789012:inference-profile/us.anthropic.claude-zephyr-4-v1:0": "zephyr",
    "eu.anthropic.claude-quark-2-v1:0": "quark",
    "global.anthropic.claude-tango-1": "tango",
}


class FamilyModelFormsTest(unittest.TestCase):
    def refresh(self, models):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(family.refresh)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        agents = Path(tmp.name) / "agents"
        agents.mkdir()
        for i, model in enumerate(models):
            (agents / f"{i}.md").write_text(f"---\nname: x\nmodel: {model}\n---\nb\n", encoding="utf-8")
        family.refresh()

    def test_forms(self):
        self.refresh(list(IDS))
        for model, want in IDS.items():
            with self.subTest(model=model):
                self.assertIn(want, family.FAMILIES)
        for junk in ("us", "eu", "east", "arn", "aws", "bedrock", "anthropic", "claude", "v"):
            self.assertNotIn(junk, family.FAMILIES)
        self.assertEqual(len(family.FAMILIES), len(set(family.FAMILIES)))

    def test_inherit_and_empty_add_nothing(self):
        self.refresh(["inherit", "", "claude", "latest"])
        self.assertEqual(family.FAMILIES, ("opus", "sonnet", "haiku", "fable"))


if __name__ == "__main__":
    unittest.main()
