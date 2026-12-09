import json, os, re, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import agents, config, mcp
from getalmnc.memory import Memory, MemoryLayer
from getalmnc.pipeline import Ctx, Pipeline
from getalmnc.store import State, Store
from test_agent_layers import layer_ctx

TOOLS = [{"name": "Read", "input_schema": {"type": "object"}}]


def use(i, kind, prompt):
    return {"type": "tool_use", "id": f"t{i}", "name": "Agent", "input": {"subagent_type": kind, "prompt": prompt}}


class Resolve(unittest.TestCase):
    def setUp(self):
        self.state = State(Path(tempfile.mkdtemp()) / "state.db")

    def test_specific_header_is_authoritative_even_when_a_call_matches(self):
        agents.note_calls(self.state, "s", {"content": [use(1, "zed", "do the work")]})
        for header in ("Explore", "almnc:inspector", "zed"):
            self.assertEqual(agents.resolve(self.state, "s", "L" + header, header, "do the work"), header)

    def test_generic_header_takes_the_name_from_the_parents_call_once(self):
        agents.note_calls(self.state, "s", {"content": [use(1, "Q-7", "audit  the\nvault"), use(2, "plug:rev", "review it for bugs")]})
        agents.note_calls(self.state, "s", {"content": [use(1, "Q-7", "audit the vault")]})
        self.assertEqual(len(self.state.get("agentcalls:s")), 2)
        self.assertEqual(agents.resolve(self.state, "s", "L-custom", "custom", "audit the vault"), "q-7")
        self.assertEqual(agents.resolve(self.state, "s", "L-custom", "custom", "other text"), "q-7", "a lane keeps the name it was given")
        for i, header in enumerate(("", "CUSTOM")):
            agents.note_calls(self.state, "s", {"content": [use(10 + i, "zed", f"do the job number {i}")]})
            self.assertEqual(agents.resolve(self.state, "s", f"M{i}", header, f"do the job number {i}"), "zed")
        self.assertEqual(agents.resolve(self.state, "s", "L2", "", "review it for bugs"), "plug:rev")

    def test_unresolved_stays_empty_so_the_layer_is_agent(self):
        for header, text in (("custom", "nothing matches"), ("", ""), ("custom", "x")):
            name = agents.resolve(self.state, "s", "Lx", header, text)
            self.assertEqual(agents.layer_name(name), "agent")

    def test_same_prompt_for_two_different_types_is_not_guessed(self):
        agents.note_calls(self.state, "s", {"content": [use(1, "zed", "same prompt here"), use(2, "q-7", "same prompt here")]})
        self.assertEqual(agents.layer_name(agents.resolve(self.state, "s", "L1", "custom", "same prompt here")), "agent")

    def test_same_prompt_twice_for_one_type_claims_one_call_per_lane(self):
        agents.note_calls(self.state, "s", {"content": [use(1, "zed", "same prompt here"), use(2, "zed", "same prompt here")]})
        self.assertEqual(agents.resolve(self.state, "s", "L1", "custom", "same prompt here"), "zed")
        self.assertEqual(agents.resolve(self.state, "s", "L2", "custom", "same prompt here"), "zed")
        self.assertEqual(agents.layer_name(agents.resolve(self.state, "s", "L3", "custom", "same prompt here")), "agent")

    def test_other_sessions_and_non_agent_tools_do_not_match(self):
        agents.note_calls(self.state, "s", {"content": [{"type": "tool_use", "id": "x", "name": "Bash", "input": {"subagent_type": "zed", "prompt": "p"}}, use(2, "zed", "p")]})
        self.assertEqual(agents.resolve(self.state, "other", "L", "custom", "p"), "")
        self.assertEqual(len(self.state.get("agentcalls:s")), 1)

    def test_junk_replies_and_missing_state_never_raise(self):
        for reply in (None, {}, {"content": "x"}, {"content": [None, {"type": "tool_use", "name": "Agent", "input": "x"}, use(1, "", "p"), use(2, "zed", "")]}):
            agents.note_calls(self.state, "s", reply)
        agents.note_calls(None, "s", {"content": [use(1, "zed", "p")]})
        self.assertIsNone(self.state.get("agentcalls:s"))
        self.assertEqual(agents.resolve(None, "s", "L", "custom", "p"), "")
        self.assertEqual(agents.resolve(self.state, "s", "", "custom", "p"), "")

    def test_old_calls_are_capped(self):
        for i in range(agents.CALLS + 10):
            agents.note_calls(self.state, "s", {"content": [use(i, "zed", f"p{i}")]})
        self.assertEqual(len(self.state.get("agentcalls:s")), agents.CALLS)


class RewriteUsesTheResolvedName(unittest.TestCase):
    def test_ctx_agent_type_is_resolved_in_rewrite_for_sub_threads_only(self):
        state = State(Path(tempfile.mkdtemp()) / "state.db")
        pipe = Pipeline(config.load(), state=state)
        agents.note_calls(state, "s", {"content": [use(1, "zed", "port it to rust now")]})

        def go(headers, text):
            ctx = Ctx(pipe, {"x-claude-code-session-id": "s", **headers}, "messages")
            pipe.rewrite(json.dumps({"model": "m", "tools": TOOLS, "messages": [{"role": "user", "content": text}]}).encode(), ctx)
            return ctx
        self.assertEqual(go({"x-claude-code-agent-id": "a1", "x-claude-code-agent-type": "custom"}, "port it to rust now").agent_type, "zed")
        self.assertEqual(go({"x-claude-code-agent-id": "a2", "x-claude-code-agent-type": "custom"}, "unrelated").agent_type, "")
        self.assertEqual(go({"x-claude-code-agent-id": "a3", "x-claude-code-agent-type": "Explore"}, "port it to rust now").agent_type, "Explore")
        self.assertEqual(go({}, "port it to rust now").agent_type, "")


class NoteOnlyPointsAtReadableConversations(unittest.TestCase):
    def test_parent_pointer_only_when_the_lead_layer_is_readable(self):
        for reads, pointer in ((None, False), ("", False), ("q-7", False), ("lead", True), ("*", True), ("Lead, q-7", True)):
            with self.subTest(reads=reads):
                m = Memory(Store(Path(tempfile.mkdtemp()) / "almnc.db"))
                m.index("other", "sess", "pp", [{"role": "user", "content": "parent kiwi task"}], {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}, finished=True)
                m.state.merge("main:sess", lane="other")
                if reads is not None:
                    m.add_layer("zed", "user", reads)
                body = {"tools": TOOLS, "messages": [{"role": "user", "content": "zed kiwi parser port"}]}
                MemoryLayer(m).transform(body, layer_ctx(m, "sub", "ZLANE", "zed"))
                text = json.dumps(body)
                self.assertEqual("You are a subagent of conversation" in text, pointer)
                if pointer:
                    number = int(re.search(r"conversation (\d+)", text).group(1))
                    self.assertFalse(mcp.call(m, "memory_search", {"conversation": number}, os.getcwd(), "zed").startswith("No stored conversation"))


if __name__ == "__main__":
    unittest.main()
