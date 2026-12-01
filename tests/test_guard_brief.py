import os
import sys
import unittest

SCRIPTS = os.path.join(os.path.dirname(__file__), "..", "src", "getalmnc", "bundle", "guard", "scripts")
sys.path.insert(0, SCRIPTS)

import brief_guard  # noqa: E402
import pre_tool  # noqa: E402

GOOD = "FILE: src/app.py\nTEST: test_app\nCHANGE: add a flag\n"


def check(prompt, subagent_type="almnc:builder", tool="Agent"):
    return brief_guard.check(tool, {"subagent_type": subagent_type, "prompt": prompt}, {})


class BriefGuard(unittest.TestCase):
    def test_valid_brief_is_allowed(self):
        self.assertIsNone(check(GOOD))
        self.assertIsNone(check(GOOD + "CHANGE: second step\n"))
        self.assertIsNone(check("Context.\n" + GOOD, "builder"))

    def test_missing_or_repeated_lines_are_blocked_with_the_format(self):
        bad = ("TEST: t\nCHANGE: c\n",
               "FILE: a.py\nCHANGE: c\n",
               "FILE: a.py\nTEST: t\n",
               "FILE: a.py\nFILE: b.py\nTEST: t\nCHANGE: c\n",
               "FILE: a.py\nTEST: t\nTEST: u\nCHANGE: c\n")
        for prompt in bad:
            reason = check(prompt)
            self.assertIsInstance(reason, str, prompt)
            for word in ("FILE:", "TEST:", "CHANGE:", "one builder"):
                self.assertIn(word, reason)

    def test_file_line_must_hold_one_path(self):
        for file_line in ("a.py, b.py", "a.py b.py", "a.py,b.py", "FILE:"):
            prompt = "FILE: " + file_line.removeprefix("FILE:").lstrip() + "\nTEST: t\nCHANGE: c\n"
            self.assertIsInstance(check(prompt), str, file_line)

    def test_other_tools_and_agents_are_ignored(self):
        self.assertIsNone(check("no format", "almnc:architect"))
        self.assertIsNone(check("no format", "general-purpose"))
        self.assertIsNone(check("no format", tool="Bash"))
        self.assertIsNone(brief_guard.check("Agent", {"prompt": "no format"}, {}))

    def test_bad_input_is_allowed(self):
        self.assertIsNone(brief_guard.check("Agent", None, {}))
        self.assertIsNone(brief_guard.check("Agent", {"subagent_type": "builder"}, {}))
        self.assertIsNone(brief_guard.check("Agent", {"subagent_type": "builder", "prompt": 5}, {}))
        self.assertIsNone(brief_guard.check("Agent", {"subagent_type": 7, "prompt": "x"}, {}))

    def test_pre_tool_blocks_a_bad_builder_brief_and_allows_a_good_one(self):
        reason = pre_tool.check("Agent", {"subagent_type": "almnc:builder", "prompt": "do things"}, {})
        self.assertEqual(reason, brief_guard.check("Agent", {"subagent_type": "almnc:builder", "prompt": "do things"}, {}))
        self.assertIsInstance(reason, str)
        self.assertIsNone(pre_tool.check("Agent", {"subagent_type": "almnc:builder", "prompt": GOOD}, {}))


if __name__ == "__main__":
    unittest.main()
