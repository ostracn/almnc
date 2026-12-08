import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from getalmnc.agents import layer_name
from test_inspector_agent_layers_round4 import Base, use, repl, BODIES


class SystemPromptNames(Base):
    def test_system_body_names_agent_without_any_parent_call(self):
        self.assertEqual(self.first("s1", "zed", "do the work here please"), "zed")

    def test_name_is_keyed_by_agent_id_not_first_message(self):
        self.assertEqual(self.first("s2", "q-7", "alpha task one"), "q-7")
        self.assertEqual(self.first("s3", "zed", "alpha task one"), "zed")
        self.assertEqual(self.first("s2", "q-7", "totally different first message"), "q-7")

    def test_unknown_body_falls_back_to_agent_not_custom(self):
        self.assertEqual(layer_name(self.first("s4", "nobody", "do the work here please")), "agent")

    def test_specific_header_claims_its_call_so_generic_agent_does_not_take_it(self):
        asked = "Find every place the vault module reads a key from disk."
        self.main_reply(use("general-purpose", asked))
        self.assertEqual(self.first("g1", "general-purpose", asked, header="general-purpose"), "general-purpose")
        self.assertEqual(layer_name(self.first("x1", "nobody", asked)), "agent")

    def test_prompt_tail_separates_long_shared_preamble_without_system(self):
        pre = " ".join(f"line {i} of shared context for the vault." for i in range(80))
        one, two = pre + " TASK audit keys.", pre + " TASK port parser."
        self.main_reply(use("zed", one), use("q-7", two))
        self.assertEqual(self.first("t2", "nobody", two), "q-7")
        self.assertEqual(self.first("t1", "nobody", one), "zed")

    def test_same_prompt_parallel_agents_named_by_system(self):
        prompt = "Review the plan at C:/plans/p.md. Read-only. At most 8 bullets."
        kinds = ("plug:alpha", "plug:beta", "plug:gamma")
        self.main_reply(*(use(k, prompt) for k in kinds))
        self.assertEqual([self.first(f"p{i}", k, prompt) for i, k in enumerate(kinds)], list(kinds))

    def test_repl_code_spawn_named_by_system(self):
        self.main_reply(repl('tools.Agent({subagent_type:"zed",prompt:`x ${W}`})'))
        self.assertEqual(self.first("r1", "zed", "x C:/w"), "zed")


if __name__ == "__main__":
    unittest.main()
