import copy
import json
import unittest
from unittest import mock

from helpers import Rig

from getalmanac import config, startup
from getalmanac.strip import StripLayer

CFG = copy.deepcopy(config.DEFAULTS)
MEM = "mcp__plugin_claude-mem_mcp-search__"


def request():
    skills = {"logbook": "Read and write the shared memory.", "claude-mem:build": "Build it.", "pocketbook:note": "Notes.",
              "council": "Convene a council.", "keeper:core": "Lazy."}
    agents = {"editor": "Edits. (Tools: Read)", "claude-mem:helper": "Helps. (Tools: *)"}
    hook = ("SessionStart:startup hook success: KEPT TEXT\n\nSessionStart hook additional context: # claude-mem status\n\n"
            "No memory yet.\n\nLive activity: http://localhost:1\n\n# Environment\n - cwd: /r\n\n"
            "The following deferred tools are now available via ToolSearch. Use it:\nWebFetch\n" + MEM + "search\n" + MEM + "timeline\nmcp__other__x\n\n"
            + startup.SKILL_MARK + "\n\n" + "\n".join(f"- {n}: {d}" for n, d in skills.items()) + "\n\n"
            + startup.AGENT_MARK + "\n" + "\n".join(f"- {n}: {d}" for n, d in agents.items()) + "\n\nToday is Monday.")
    prompt = ("UserPromptSubmit hook additional context: <logbook-notes>\nnote one\n</logbook-notes>\n\nfix the bug")
    return {"model": "m",
            "system": [{"type": "text", "text": "You are Claude.\n\n# MCP Server Instructions\n\n## plugin:claude-mem:mcp-search\n# Work state\nuse it\n\n## other\nkeep me\n"}],
            "tools": [{"name": "Bash", "input_schema": {}}, {"name": MEM + "search", "input_schema": {}}],
            "messages": [{"role": "user", "content": [{"type": "text", "text": hook},
                                                       {"type": "tool_addition", "tool": {"type": "tool_definition", "definition": {"name": MEM + "smart_search"}}},
                                                       {"type": "tool_addition", "tool": {"type": "tool_definition", "definition": {"name": "mcp__other__x"}}},
                                                       {"type": "text", "text": prompt}]}]}


class StripTest(unittest.TestCase):
    def setUp(self):
        self.body = request()
        ctx = mock.Mock(cfg=CFG)
        StripLayer().transform(self.body, ctx)
        self.text = self.body["messages"][0]["content"][0]["text"]

    def test_off_skills_and_agents_leave_the_listings(self):
        listing = startup.parse_listing(self.text, startup.SKILL_MARK)[2]
        self.assertEqual([n for n, _ in listing], ["council", "keeper:core"])
        self.assertEqual([n for n, _ in startup.parse_listing(self.text, startup.AGENT_MARK)[2]], ["editor"])

    def test_off_tools_leave_the_tool_list_the_deferred_list_and_the_additions(self):
        self.assertEqual([t["name"] for t in self.body["tools"]], ["Bash"])
        self.assertNotIn("mcp__plugin_claude-mem", json.dumps(self.body))
        self.assertIn("mcp__other__x", self.text)
        self.assertEqual([b.get("tool", {}).get("definition", {}).get("name") for b in self.body["messages"][0]["content"][1:2]],
                         ["mcp__other__x"])

    def test_hook_text_of_an_off_plugin_goes_and_the_text_around_it_stays(self):
        self.assertNotIn("claude-mem", self.text)
        self.assertIn("KEPT TEXT", self.text)
        self.assertIn("# Environment\n - cwd: /r", self.text)
        self.assertNotIn("logbook", json.dumps(self.body["messages"][0]["content"][-1]))
        self.assertIn("fix the bug", self.body["messages"][0]["content"][-1]["text"])

    def test_mcp_instructions_of_an_off_plugin_go(self):
        system = self.body["system"][0]["text"]
        self.assertNotIn("claude-mem", system)
        self.assertIn("## other\nkeep me", system)

    def test_a_clean_request_is_left_alone_and_the_result_is_stable(self):
        clean = {"messages": [{"role": "user", "content": "hello"}], "tools": [{"name": "Bash"}]}
        before = json.dumps(clean)
        StripLayer().transform(clean, mock.Mock(cfg=CFG))
        self.assertEqual(json.dumps(clean), before)
        again = request()
        StripLayer().transform(again, mock.Mock(cfg=CFG))
        self.assertEqual(again, self.body)

    def test_switched_off_in_config(self):
        cfg = copy.deepcopy(CFG)
        cfg["profile"]["enabled"] = False
        body = request()
        StripLayer().transform(body, mock.Mock(cfg=cfg))
        self.assertEqual(body, request())


class BannerTest(unittest.TestCase):
    """A plugin that stays installed but whose rules Almanac now supplies: its mode banner is cut, its skills stay listed."""

    def test_a_mode_banner_and_its_rules_are_cut_from_every_kind_of_hook_text(self):
        cfg = copy.deepcopy(CFG)
        cfg["profile"]["off_hook_text"] = ["ZED MODE"]
        for header in ("SessionStart:startup hook success: ", "SubagentStart hook additional context: ",
                       "UserPromptSubmit hook success: "):
            text = ("Intro.\n\n" + header + "ZED MODE ACTIVE \u2014 level: full\n\n# Zed\n\nrules rules\n\nmore rules\n"
                    "SessionStart hook additional context: kept note\n\n# Environment\n - cwd: /r")
            body = {"model": "m", "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}]}
            StripLayer().transform(body, mock.Mock(cfg=cfg))
            out = body["messages"][0]["content"][0]["text"]
            self.assertNotIn("rules rules", out)
            self.assertNotIn("MODE ACTIVE", out)
            self.assertIn("Intro.", out)
            self.assertIn("kept note", out)
            self.assertIn("# Environment\n - cwd: /r", out)

    def test_the_owners_own_hooks_are_never_cut_by_a_generic_mode_word(self):
        owner = "SessionStart:startup hook success: DEBUG MODE ACTIVE, MODE CHANGED, MODE OFF\n\nowner rules\n\n# Environment\n - cwd: /r"
        for markers in (None, ["ZED MODE"]):  # the default settings, and a marker for another plugin
            cfg = copy.deepcopy(CFG)
            if markers:
                cfg["profile"]["off_hook_text"] = markers
            body = {"model": "m", "messages": [{"role": "user", "content": [{"type": "text", "text": owner}]}]}
            StripLayer().transform(body, mock.Mock(cfg=cfg))
            self.assertEqual(body["messages"][0]["content"][0]["text"], owner)

    def test_a_marker_must_open_the_hook_output(self):
        cfg = copy.deepcopy(CFG)
        cfg["profile"]["off_hook_text"] = ["ZED MODE"]
        text = "SessionStart:startup hook success: our notes\n\nthe ZED MODE banner is cut elsewhere\n\n# Environment\n - cwd: /r"
        body = {"model": "m", "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}]}
        StripLayer().transform(body, mock.Mock(cfg=cfg))
        self.assertEqual(body["messages"][0]["content"][0]["text"], text)

    def test_a_cut_banner_stops_at_the_next_hook_and_leaves_the_owners_hook_and_the_prompt(self):
        cfg = copy.deepcopy(CFG)
        cfg["profile"]["off_hook_text"] = ["ZED MODE"]
        text = ("UserPromptSubmit hook success: ZED MODE CHANGED level full\n\n# Zed\n\nrules rules\n\n"
                "UserPromptSubmit hook success: DEBUG MODE ACTIVE owner hook\n\n<system-reminder>kept</system-reminder>")
        body = {"model": "m", "messages": [{"role": "user", "content": [{"type": "text", "text": text}, {"type": "text", "text": "fix the bug"}]}]}
        StripLayer().transform(body, mock.Mock(cfg=cfg))
        out = body["messages"][0]["content"]
        self.assertNotIn("rules rules", out[0]["text"])
        self.assertIn("DEBUG MODE ACTIVE owner hook", out[0]["text"])
        self.assertIn("<system-reminder>kept</system-reminder>", out[0]["text"])
        self.assertEqual(out[1]["text"], "fix the bug")

    def _strip(self, messages):
        cfg = copy.deepcopy(CFG)
        cfg["profile"]["off_hook_text"] = ["ZED MODE"]
        body = {"model": "m", "messages": messages}
        StripLayer().transform(body, mock.Mock(cfg=cfg))
        return body["messages"]

    BANNER = "UserPromptSubmit hook success: ZED MODE CHANGED level full"
    CC = {"type": "ephemeral", "ttl": "1h"}

    def test_an_emptied_first_block_hands_its_cache_mark_to_the_next_text_block_of_its_message(self):
        # an empty text block with a cache mark is a 400 upstream, and the proxy then sends the request unstripped
        tool = {"type": "tool_addition", "tool": {"type": "tool_definition", "definition": {"name": "mcp__other__x"}}}
        out = self._strip([{"role": "user", "content": [{"type": "text", "text": self.BANNER, "cache_control": self.CC}, tool,
                                                         {"type": "text", "text": "fix the bug"}]}])
        self.assertEqual(out, [{"role": "user", "content": [tool, {"type": "text", "text": "fix the bug", "cache_control": self.CC}]}])

    def test_a_message_that_was_only_a_banner_stays_as_a_placeholder_that_keeps_the_mark_and_the_order(self):
        msgs = [{"role": "user", "content": [{"type": "text", "text": "fix the bug"}]},
                {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
                {"role": "user", "content": [{"type": "text", "text": self.BANNER, "cache_control": self.CC}]}]
        out = self._strip(msgs)
        self.assertEqual([m["role"] for m in out], ["user", "assistant", "user"])  # never two in a row, never ends on the assistant
        block = out[2]["content"][0]
        self.assertTrue(block["text"].strip())
        self.assertNotIn("ZED MODE", block["text"])
        self.assertEqual(block["cache_control"], self.CC)

    def test_a_string_message_that_was_only_a_banner_is_not_left_empty(self):
        out = self._strip([{"role": "user", "content": self.BANNER}])
        self.assertTrue(out[0]["content"].strip())
        self.assertNotIn("ZED MODE", out[0]["content"])

    def test_other_hook_text_and_the_skill_listing_stay(self):
        text = ("SessionStart:startup hook success: hello from a hook\n\n" + startup.SKILL_MARK + "\n\n- zed:core: Does things.\n\nEnd.")
        body = {"model": "m", "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}]}
        StripLayer().transform(body, mock.Mock(cfg=CFG))
        self.assertEqual(body["messages"][0]["content"][0]["text"], text)

    def test_the_markers_are_settings(self):
        cfg = copy.deepcopy(CFG)
        cfg["profile"]["off_hook_text"] = ["HELLO FROM"]
        text = "SessionStart:startup hook success: hello from a hook\n\n# Environment\n - cwd: /r"
        body = {"model": "m", "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}]}
        StripLayer().transform(body, mock.Mock(cfg=cfg))
        self.assertEqual(body["messages"][0]["content"][0]["text"].strip(), "# Environment\n - cwd: /r")


class ThroughTheProxyTest(unittest.TestCase):
    def test_the_proxy_sends_the_clean_request(self):
        rig = Rig(layers=[StripLayer()], overrides={"profile.enabled": True})
        self.addCleanup(rig.close)
        rig.messages(request())
        self.assertNotIn("claude-mem", json.dumps(rig.sent()))
        self.assertIn("council", json.dumps(rig.sent()))


ADVISOR_SECTION = "# Advisor Tool\n\nYou have an advisor.\n\n"
ADVISOR_TOOL = {"type": "advisor_20260301", "name": "advisor", "model": "claude-opus-5-5", "defer_loading": True}
CC_1H = {"type": "ephemeral", "ttl": "1h"}


def advisor_request():
    return {"model": "m",
            "system": [{"type": "text", "text": "You are Claude.\n\nRules.\n\n"},
                       {"type": "text", "text": ADVISOR_SECTION + "# Environment\n - cwd: /r", "cache_control": CC_1H}],
            "tools": [{"name": "Bash", "input_schema": {}}, dict(ADVISOR_TOOL), {"name": "Read", "input_schema": {}, "cache_control": CC_1H}],
            "messages": [{"role": "user", "content": [{"type": "text", "text": "# Advisor Tool\n\nquoted by the user"}]},
                         {"role": "assistant", "content": [{"type": "tool_use", "id": "1", "name": "advisor", "input": {}}]},
                         {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "1", "content": "advice"}]}]}


def marks(body):
    out = [(i, b["cache_control"]) for i, b in enumerate(body["system"]) if "cache_control" in b]
    out += [("tool", i, t["cache_control"]) for i, t in enumerate(body["tools"]) if "cache_control" in t]
    return out


class AdvisorTest(unittest.TestCase):
    def strip(self, body, thread):
        StripLayer().transform(body, mock.Mock(cfg=CFG, thread=thread))
        return body

    def test_sub_request_loses_the_advisor_tool_and_section(self):
        body = self.strip(advisor_request(), "sub")
        self.assertEqual([t["name"] for t in body["tools"]], ["Bash", "Read"])
        self.assertNotIn("advisor_", json.dumps(body["tools"]))
        self.assertNotIn("# Advisor Tool", body["system"][1]["text"])
        self.assertEqual(body["system"][1]["text"], "# Environment\n - cwd: /r")

    def test_sub_request_keeps_other_system_text_and_cache_positions(self):
        before = advisor_request()
        body = self.strip(advisor_request(), "sub")
        self.assertEqual(body["system"][0], before["system"][0])
        self.assertEqual(body["system"][1]["cache_control"], CC_1H)
        self.assertEqual(marks(body), [(1, CC_1H), ("tool", 1, CC_1H)])

    def test_sub_request_leaves_messages_alone(self):
        before = advisor_request()
        body = self.strip(advisor_request(), "sub")
        self.assertEqual(body["messages"], before["messages"])

    def test_main_and_fork_lose_the_advisor_too(self):
        for thread in ("main", "fork"):
            self.assertEqual(dump(self.strip(advisor_request(), thread)), dump(self.strip(advisor_request(), "sub")))

    def test_sub_request_without_advisor_is_unchanged(self):
        body = advisor_request()
        body["tools"] = [t for t in body["tools"] if "advisor_" not in t.get("type", "")]
        body["system"] = body["system"][:1] + [{"type": "text", "text": "# Environment\n - cwd: /r", "cache_control": CC_1H}]
        self.assertEqual(dump(self.strip(copy.deepcopy(body), "sub")), dump(body))

    def test_same_input_gives_the_same_bytes(self):
        self.assertEqual(dump(self.strip(advisor_request(), "sub")), dump(self.strip(advisor_request(), "sub")))

    def test_advisor_section_as_a_plain_string_system_is_cut(self):
        body = {"model": "m", "system": ADVISOR_SECTION + "# Environment\n - cwd: /r",
                "tools": [dict(ADVISOR_TOOL)], "messages": []}
        self.strip(body, "sub")
        self.assertEqual(body["system"], "# Environment\n - cwd: /r")
        self.assertEqual(body["tools"], [])


def dump(x):
    return json.dumps(x, sort_keys=True)


if __name__ == "__main__":
    unittest.main()
