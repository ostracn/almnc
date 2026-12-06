import copy
import unittest
from types import SimpleNamespace

from getalmnc.startup import AGENT_MARK, DEFER_MARK, AgentsLayer, ForceAgentsLayer, ToolsLayer, _collapse_names, parse_listing


class StartupListings(unittest.TestCase):
    def setUp(self):
        self.listing = AGENT_MARK + "\n- reviewer: " + "Review a change for correctness. " * 16
        self.context = SimpleNamespace(cfg={"startup":{"agent_chars":15},"skills":{"max_full":2}},
                                       stats={}, state=None, thread="main")

    def test_ordinary_user_and_assistant_text_survive(self):
        for role in ("user", "assistant"):
            with self.subTest(role=role):
                body = {"messages":[{"role":role,"content":[{"type":"text","text":"Explain this listing:\n"+self.listing}]}]}
                original = copy.deepcopy(body)
                AgentsLayer().transform(body, self.context)
                self.assertEqual(body,original)
                self.assertEqual(ForceAgentsLayer._allowed(body,{},{}),[])

    def test_shortening_preserves_reminder_boundary(self):
        text = "<system-reminder>\n"+self.listing.rstrip()+"\n</system-reminder>"
        end = parse_listing(text,AGENT_MARK)[1]
        self.assertEqual(text[end:],"\n</system-reminder>")
        block = {"type":"text","text":text}
        body = {"messages":[{"role":"user","content":[block,{"type":"text","text":"hello"}]}]}
        AgentsLayer().transform(body,self.context)
        self.assertNotEqual(block["text"], text)
        self.assertTrue(block["text"].endswith("\n</system-reminder>"))
        self.assertEqual(ForceAgentsLayer._allowed(body,{},{}),["reviewer"])

    def test_deferred_tool_updates_keep_user_text_and_close_the_reminder(self):
        listing = DEFER_MARK + ":\n" + "\n".join(f"mcp__demo__tool{i}" for i in range(8))
        user = {"type":"text","text":"Discuss this example:\n"+listing}
        reminder = {"type":"text","text":"<system-reminder>\n"+listing+"\n</system-reminder>"}
        messages = [{"role":"user","content":[user,reminder]}]
        _collapse_names(messages)
        ToolsLayer._announce(messages,[0],["Artifact"])
        self.assertEqual(user["text"],"Discuss this example:\n"+listing)
        self.assertIn("mcp__demo__* (8 tools",reminder["text"])
        self.assertTrue(reminder["text"].endswith("Artifact\n</system-reminder>"))


if __name__ == "__main__":
    unittest.main()
