import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from getalmnc.launcher import one_prompt  # noqa: E402

CASES = [
    (["fix", "the", "bug"], ["fix the bug"]),
    (["fix the bug"], ["fix the bug"]),
    ([], []),
    (["-p", "say", "PONG", "only"], ["-p", "say PONG only"]),
    (["--model", "haiku", "fix", "it"], ["--model", "haiku", "fix it"]),
    (["fix", "--model", "haiku", "it"], ["--model", "haiku", "fix it"]),
    (["--add-dir", "a", "b", "--verbose", "fix", "it"], ["--add-dir", "a", "b", "--verbose", "fix it"]),
    (["--add-dir=x", "fix", "it"], ["--add-dir=x", "fix it"]),
    (["--mcp-config=m.json", "--setting-sources", "project,local", "a", "b"], ["--mcp-config=m.json", "--setting-sources", "project,local", "a b"]),
    (["--resume", "abc", "go", "on"], ["--resume", "abc", "go on"]),
    (["--system-prompt", "-odd", "hi", "there"], ["--system-prompt", "-odd", "hi there"]),
    (["--unknown", "value", "fix", "it"], ["--unknown", "value", "fix it"]),
    (["--", "fix", "the", "bug"], ["--", "fix the bug"]),
    (["fix", "--", "the", "bug"], ["--", "fix the bug"]),
    (["--model", "haiku", "--", "-x", "y"], ["--model", "haiku", "--", "-x y"]),
    (["mcp", "list"], ["mcp", "list"]),
    (["--model", "haiku", "doctor"], ["--model", "haiku", "doctor"]),
    (["a", "mcp"], ["a mcp"]),
    (["--model"], ["--model"]),
]


class OnePrompt(unittest.TestCase):
    def test_cases(self):
        for args, want in CASES:
            with self.subTest(args=args):
                self.assertEqual(one_prompt(args), want)

    def test_input_not_mutated(self):
        args = ["a", "b"]
        one_prompt(args)
        self.assertEqual(args, ["a", "b"])


if __name__ == "__main__":
    unittest.main()
