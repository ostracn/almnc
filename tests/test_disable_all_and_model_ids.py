import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401  (sets ALMNC_HOME for this process)

from getalmnc import config, family, proxy  # noqa: E402

ROOT = Path(__file__).parent.parent
MARK = {"type": "ephemeral"}
TOOLS = [{"name": "Read", "description": "d", "input_schema": {"type": "object", "properties": {}}, "cache_control": MARK}]
THREADS = {
    "main": {"x-claude-code-session-id": "s1", "x-claude-code-request-class": "main"},
    "sub": {"x-claude-code-session-id": "s2", "x-claude-code-agent-id": "a2", "x-claude-code-request-class": "subagent"},
    "sub_no_class": {"x-claude-code-session-id": "s3", "x-claude-code-agent-id": "a3"},
    "fork": {"x-claude-code-session-id": "s4", "x-claude-code-agent-id": "a4", "x-claude-code-agent-type": "fork"},
}
SYSTEMS = {
    "list": [{"type": "text", "text": "You are an agent.\ncwd: C:/w\n", "cache_control": MARK}],
    "list_1h": [{"type": "text", "text": "You are an agent.", "cache_control": {"type": "ephemeral", "ttl": "5m"}}],
    "string": "You are an agent.",
}


def rewrite(disable, headers, system):
    with mock.patch.dict(os.environ, {"ALMNC_DISABLE": disable}):
        cfg = config.load()
    cfg["upstream"] = "http://127.0.0.1:9"
    p = proxy.build(cfg)
    body = {"model": "claude-sonnet-4-5", "system": system, "tools": json.loads(json.dumps(TOOLS)),
            "messages": [{"role": "user", "content": "do the task"}], "max_tokens": 8}
    raw = json.dumps(body).encode()
    ctx = proxy.Ctx(p, dict(headers), "messages")
    sent, _ = p.rewrite(raw, ctx)
    return raw, sent, ctx


class DisableAllLeavesEveryThreadAloneTest(unittest.TestCase):
    def test_all_sends_every_thread_kind_unchanged(self):
        for thread, headers in THREADS.items():
            for shape, system in SYSTEMS.items():
                with self.subTest(thread=thread, system=shape):
                    raw, sent, ctx = rewrite("all", headers, system)
                    self.assertEqual(sent, raw, f"ALMNC_DISABLE=all still rewrote a {ctx.thread} request: {ctx.stats}")

    def test_startup_switches_off_every_startup_layer_including_the_sub_agent_cache_timer(self):
        for thread, headers in THREADS.items():
            for shape, system in SYSTEMS.items():
                with self.subTest(thread=thread, system=shape):
                    raw, sent, ctx = rewrite("startup", headers, system)
                    self.assertNotIn("sub_ttl", ctx.stats)
                    self.assertNotIn('"ttl": "1h"', sent.decode().replace('":"', '": "'))


class DisableNamesDocumentedTest(unittest.TestCase):
    def test_every_disable_name_is_in_the_readme(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        para = re.search(r"For one run, `ALMNC_DISABLE=([^`]*)`(.*?)`ALMNC_HOME`", text, re.S)
        self.assertIsNotNone(para)
        documented = set(para.group(1).split(",")) | set(re.findall(r"`([a-z_]+)`", para.group(2)))
        for name in sorted(config._OFF):
            with self.subTest(ALMNC_DISABLE=name):
                self.assertIn(name, documented, f"ALMNC_DISABLE={name} works but the README does not name it")


class FamilyFromFullModelIdsTest(unittest.TestCase):
    MODELS = {
        "a.md": ("claude-3-5-sonnet-20241022", "sonnet"),
        "b.md": ("claude-3-opus-20240229", "opus"),
        "c.md": ("claude-3-nova-20250101", "nova"),
        "d.md": ("us.anthropic.claude-lyra-2-v1:0", "lyra"),
        "e.md": ("claude-orion-1@20250101", "orion"),
        "f.md": ("Claude-3-7-Vega-Latest", "vega"),
    }

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(family.refresh)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        agents = Path(tmp.name) / "agents"
        agents.mkdir()
        for name, (model, _) in self.MODELS.items():
            (agents / name).write_text(f"---\nname: x\nmodel: {model}\n---\nbody\n", encoding="utf-8")
        family.refresh()

    def test_no_vendor_region_or_version_word_becomes_a_family(self):
        for junk in ("claude", "anthropic", "us", "v", "latest"):
            with self.subTest(junk=junk):
                self.assertNotIn(junk, family.FAMILIES)
        self.assertEqual(len(family.FAMILIES), len(set(family.FAMILIES)))

    def test_each_full_model_id_gives_its_family_word(self):
        for name, (model, want) in self.MODELS.items():
            with self.subTest(file=name, model=model):
                self.assertIn(want, family.FAMILIES)
                self.assertEqual(family.family(model), want)
        self.assertEqual(family.family("claude-nova-9"), "nova")
        self.assertEqual(family.family("claude-opus-4-5"), "opus")


if __name__ == "__main__":
    unittest.main()
