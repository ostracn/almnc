import copy
import unittest
from types import SimpleNamespace

from getalmnc.startup import DEFER_MARK, SKILL_MARK
from getalmnc.strip import StripLayer


class StripListingScope(unittest.TestCase):
    """The profile strip cuts an off plugin from Claude Code's startup listings, never from what a person or the model wrote."""

    def setUp(self):
        self.listing = (SKILL_MARK + "\n- keep: A skill that stays.\n- offkit:tidy: A skill from an off plugin.\n\n"
                        + DEFER_MARK + "\nmcp__keep__tool\nmcp__plugin_offkit_tidy__run")
        self.kept = (SKILL_MARK + "\n- keep: A skill that stays.\n\n" + DEFER_MARK + "\nmcp__keep__tool\n")
        self.ctx = SimpleNamespace(thread="main", cfg={"profile": {"enabled": True, "off_plugins": ["offkit@market"],
                                                                   "off_skills": [], "off_hook_text": []}})

    def test_ordinary_user_and_assistant_text_survive(self):
        typed = "Explain this listing:\n" + self.listing
        cases = [("user", [{"type": "text", "text": typed}]), ("assistant", [{"type": "text", "text": typed}]), ("user", typed)]
        for role, content in cases:
            with self.subTest(role=role, form=type(content).__name__):
                body = {"messages": [{"role": role, "content": content}]}
                original = copy.deepcopy(body)
                StripLayer().transform(body, self.ctx)
                self.assertEqual(body, original)

    def test_listings_in_a_reminder_are_still_cut(self):
        block = {"type": "text", "text": "<system-reminder>\n" + self.listing + "\n</system-reminder>"}
        body = {"messages": [{"role": "user", "content": [block, {"type": "text", "text": "hello"}]}]}
        StripLayer().transform(body, self.ctx)
        self.assertEqual(block["text"], "<system-reminder>\n" + self.kept + "</system-reminder>")


if __name__ == "__main__":
    unittest.main()
