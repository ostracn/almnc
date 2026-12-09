import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import agents
from test_inspector_agent_layers_round5 import Live, answer, use, BODY


class Extra(Live):
    def test_body_not_at_block_start_names_nobody(self):
        ctx = self.run_sub("x-1", "Preamble. " + BODY["zed"], "Do the orchid thing now please.")
        self.assertEqual(ctx.agent_type, "")

    def test_first_name_kept_for_agent_id(self):
        prompt = "Port the orchid lexer to the new runtime and run its tests."
        a = self.run_sub("k-9", "Short.", prompt)
        self.main({"content": [use(0, "q-7", prompt)], "stop_reason": "tool_use"})
        b = self.run_sub("k-9", "Short.", prompt)
        self.assertEqual(self.stored(a), agents.layer_name(b.agent_type))

    def test_lead_layer_is_its_own(self):
        self.assertEqual(self.m.add_layer("Lead"), "lead")
        self.assertEqual(self.m.add_layer(""), "agent")
        self.assertIn("lead", {r["name"] for r in self.m.layers()})


if __name__ == "__main__":
    unittest.main()
