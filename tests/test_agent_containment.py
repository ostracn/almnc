import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import agents
from getalmnc.store import State


def use(i, kind, prompt):
    return {"type": "tool_use", "id": f"t{i}", "name": "Agent", "input": {"subagent_type": kind, "prompt": prompt}}


class Containment(unittest.TestCase):
    def setUp(self):
        self.state = State(Path(tempfile.mkdtemp()) / "state.db")

    def calls(self, *pairs):
        agents.note_calls(self.state, "s", {"content": [use(i, k, p) for i, (k, p) in enumerate(pairs)]})

    def name(self, lane, text):
        return agents.resolve(self.state, "s", lane, "custom", text)

    def test_exact(self):
        self.calls(("zed", "audit the vault carefully"))
        self.assertEqual(self.name("a", "audit  the vault\ncarefully"), "zed")

    def test_prepended_wrapper_even_when_long(self):
        self.calls(("zed", "audit the vault carefully"))
        self.assertEqual(self.name("a", "(quoted) " + "x " * 600 + "audit the vault carefully"), "zed")

    def test_appended_text(self):
        self.calls(("zed", "audit the vault carefully"))
        self.assertEqual(self.name("a", "audit the vault carefully and report back"), "zed")

    def test_short_prompt_never_matches(self):
        self.calls(("zed", "ok"))
        self.assertEqual(self.name("a", "ok, so look at this okay"), "")

    def test_longest_prompt_wins_when_one_is_a_prefix(self):
        self.calls(("short", "review the change in src"), ("long", "review the change in src and the tests"))
        self.assertEqual(self.name("a", "wrap review the change in src and the tests"), "long")
        self.assertEqual(self.name("b", "wrap review the change in src only"), "short")

    def test_identical_prompts_different_types_are_ambiguous(self):
        self.calls(("one", "do the same job now"), ("two", "do the same job now"))
        self.assertEqual(self.name("a", "do the same job now"), "")

    def test_identical_prompts_same_type_claimed_once_each(self):
        self.calls(("one", "do the same job now"), ("one", "do the same job now"))
        self.assertEqual(self.name("a", "do the same job now"), "one")
        self.assertEqual(self.name("b", "do the same job now"), "one")
        self.assertEqual(self.name("c", "do the same job now"), "")

    def test_many_calls_each_matched_uniquely(self):
        self.calls(*((f"t{i}", f"task number {i} with enough words") for i in range(40)))
        for i in range(40):
            self.assertEqual(self.name(f"L{i}", f"wrapper >> task number {i} with enough words << end"), f"t{i}")


if __name__ == "__main__":
    unittest.main()
