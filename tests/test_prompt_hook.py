import io
import json
import unittest
from unittest import mock

from getalmanac import prompt_hook


def run(stdin_text):
    out = io.StringIO()
    with mock.patch("sys.stdin", io.StringIO(stdin_text)), mock.patch("sys.stdout", out):
        code = prompt_hook.main()
    return code, out.getvalue()


def event(prompt, **extra):
    return json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": prompt, **extra})


class PromptHookTest(unittest.TestCase):
    def test_prompt_gets_fixed_context(self):
        code, text = run(event("fix the failing test " * 20))
        self.assertEqual(code, 0)
        out = json.loads(text)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "UserPromptSubmit")
        self.assertIn("almanac:prompt-optimizer", out["additionalContext"])
        self.assertIn("never stop at the rewrite", out["additionalContext"])
        self.assertEqual(text, run(event("something else " * 30))[1])

    def test_skipped_prompts_print_nothing(self):
        for prompt in ("/commit", "Another Claude session sent a message: hi", "done <task-notification>x</task-notification>"):
            self.assertEqual(run(event(prompt)), (0, ""))

    def test_prompt_under_300_chars_prints_nothing(self):
        self.assertEqual(run(event("x" * 299)), (0, ""))
        self.assertNotEqual(run(event("x" * 300))[1], "")

    def test_subagent_event_prints_nothing(self):
        self.assertEqual(run(event("hello", agent_id="a1")), (0, ""))

    def test_bad_input_fails_open(self):
        for raw in ("not json", "[]", "{}", json.dumps({"prompt": 5})):
            self.assertEqual(run(raw), (0, ""))

    def test_hook_is_registered(self):
        from pathlib import Path
        path = Path(__file__).resolve().parent.parent / "src" / "getalmanac" / "bundle" / "almanac" / "hooks" / "hooks.json"
        commands = [h["command"] for g in json.loads(path.read_text(encoding="utf-8"))["hooks"]["UserPromptSubmit"] for h in g["hooks"]]
        self.assertIn('"${ALMANAC_PYTHON:-python}" -m getalmanac.prompt_hook', commands)


if __name__ == "__main__":
    unittest.main()
