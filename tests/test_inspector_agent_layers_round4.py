import json, os, sys, tempfile, time, unittest, uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import config
from getalmnc.pipeline import Pipeline
from getalmnc.store import State

TOOLS = [{"name": n, "input_schema": {"type": "object"}} for n in ("Read", "Agent", "REPL")]
BODIES = {
    "zed": "You audit storage code for stale keys and leaked secrets.",
    "q-7": "You port parsers between languages, one verified unit at a time.",
    "general-purpose": "You are a general-purpose agent for researching questions.",
    "plug:alpha": "You review plans for implementation readiness.",
    "plug:beta": "You review plans for design quality.",
    "plug:gamma": "You review plans against codebase details.",
}
WRAP = ("[Code Mode - what the user asked] The user typed the request below to the conversation that started you.\n"
        "  please fix it\n\n[Workflow harness - computed task] The task text below was computed at runtime.\n  ")
SUMMARY = ("This session is being continued from a previous conversation that ran out of context. The summary below covers "
           "the earlier portion of the conversation.\n\nSummary: the agent read the vault code and found two stale keys.")


def agent_file(folder, name, body):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.md").write_text(f"---\nname: {name}\ndescription: d\n---\n\n{body}\n", encoding="utf-8")


def use(kind, prompt, name="Agent"):
    return {"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex, "name": name,
            "input": {"description": "d", "subagent_type": kind, "prompt": prompt}}


def repl(code):
    return {"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex, "name": "REPL", "input": {"code": code}}


class Base(unittest.TestCase):
    def setUp(self):
        home = Path(tempfile.mkdtemp())
        for name, body in BODIES.items():
            if ":" in name:
                plugin, short = name.split(":")
                version = home / "plugins" / "cache" / "mk" / plugin / "1.0.0"
                (version / ".claude-plugin").mkdir(parents=True, exist_ok=True)
                (version / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": plugin}), encoding="utf-8")
                agent_file(version / "agents", short, body)
            elif name != "general-purpose":
                agent_file(home / "agents", name, body)
        self.old = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = str(home)
        self.pipeline = Pipeline(config.load(), state=State(Path(tempfile.mkdtemp()) / "state.db"))
        self.open = {}
        self.session = "s-" + uuid.uuid4().hex

    def tearDown(self):
        if self.old is None:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = self.old

    def system(self, kind):
        return [{"type": "text", "text": "You are Claude Code, Anthropic's official CLI for Claude."},
                {"type": "text", "text": BODIES.get(kind, "") + "\n\nNotes:\n- Agent threads always have their cwd reset between bash calls."}]

    def rewrite(self, rid, body, headers):
        """What proxy.py does for one request: decide, then keep what finish needs."""
        raw = json.dumps(body).encode("utf-8")
        started = time.time()
        ctx, sent, orig, refusal = self.pipeline.decide(raw, headers, "messages", started)
        self.assertIsNone(refusal)
        self.open[rid] = (ctx, orig, raw, sent, started)
        return ctx

    def observe(self, rid, reply):
        ctx, orig, raw, sent, started = self.open.pop(rid)
        self.pipeline.finish(ctx, orig, raw, sent, 200, json.dumps(reply).encode("utf-8"), started)

    def main_reply(self, *blocks):
        rid = uuid.uuid4().hex
        body = {"model": "m", "system": self.system(""), "tools": TOOLS, "messages": [{"role": "user", "content": "go ahead and do the work"}]}
        self.assertTrue(self.rewrite(rid, body, {"x-claude-code-session-id": self.session}))
        reply = {"type": "message", "model": "m", "content": list(blocks), "stop_reason": "tool_use", "usage": {"input_tokens": 1}}
        self.observe(rid, reply)

    def sub(self, agent_id, kind, messages, header="custom"):
        rid = uuid.uuid4().hex
        body = {"model": "m", "system": self.system(kind), "tools": TOOLS, "messages": messages}
        headers = {"x-claude-code-session-id": self.session, "x-claude-code-agent-id": agent_id, "x-claude-code-agent-type": header}
        ctx = self.rewrite(rid, body, headers)
        self.assertEqual(ctx.thread, "sub")
        self.observe(rid, {"type": "message", "model": "m", "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn", "usage": {}})
        return ctx.agent_type

    def first(self, agent_id, kind, text, header="custom"):
        return self.sub(agent_id, kind, [{"role": "user", "content": text}], header)


class ReplSpawnedAgentsGetTheirName(Base):
    def test_literal_prompt_in_repl_code(self):
        prompt = "Audit the vault module for stale keys and report each with file and line."
        self.main_reply(repl(f'const r = tools.Agent({{description:"Audit",subagent_type:"zed",prompt:`{prompt}`}});\nr'))
        self.assertEqual(self.first("a1", "zed", prompt), "zed")

    def test_interpolated_prompt_and_harness_wrapper(self):
        code = ('const W="C:/work/repo-wt/feat-x";\n'
                'const b=tools.Agent({description:"Port",subagent_type:"q-7",prompt:`Work ONLY in worktree ${W} (branch feat/x). '
                'Port the tokenizer unit and run the tests.`}).then(r=>self.log("B",r));\nawait b')
        text = WRAP + "Work ONLY in worktree C:/work/repo-wt/feat-x (branch feat/x). Port the tokenizer unit and run the tests."
        self.main_reply(repl(code))
        self.assertEqual(self.first("a2", "q-7", text), "q-7")

    def test_two_spawns_in_one_repl_block(self):
        code = ('const a=tools.Agent({description:"A",subagent_type:"zed",prompt:"Audit the cache layer for leaked secrets now."});\n'
                'const b=tools.Agent({description:"B",subagent_type:"q-7",prompt:"Port the lexer to the new runtime and test it."});\n'
                'await Promise.all([a,b])')
        self.main_reply(repl(code))
        self.assertEqual(self.first("b2", "q-7", "Port the lexer to the new runtime and test it."), "q-7")
        self.assertEqual(self.first("b1", "zed", "Audit the cache layer for leaked secrets now."), "zed")

    def test_repl_spawn_never_takes_an_earlier_builtin_calls_layer(self):
        asked = "Find every place the vault module reads a key from disk."
        self.main_reply(use("general-purpose", asked))
        self.assertEqual(self.first("g1", "general-purpose", asked, header="general-purpose"), "general-purpose")
        prompt = asked + " Then fix each stale key you find and add a test."
        self.main_reply(repl(f'tools.Agent({{description:"Fix",subagent_type:"zed",prompt:`{prompt}`}})'))
        self.assertEqual(self.first("z1", "zed", prompt), "zed")


class SamePromptForDifferentAgents(Base):
    def test_each_parallel_agent_with_one_prompt_keeps_its_own_name(self):
        prompt = "Review the plan at C:/plans/p.md. Read-only. At most 8 bullets, each with file:line and a fix."
        kinds = ("plug:alpha", "plug:beta", "plug:gamma")
        self.main_reply(*(use(k, prompt) for k in kinds))
        got = {k: self.first(f"p{i}", k, prompt) for i, k in enumerate(kinds)}
        self.assertEqual(got, {k: k for k in kinds})


class LongSharedPreamble(Base):
    def test_prompts_that_differ_only_after_a_long_common_start(self):
        preamble = " ".join(f"context line {i} about the vault, the parser and the tests." for i in range(60))
        self.assertGreater(len(preamble), 2500)
        one, two = preamble + " Your task: audit the vault for stale keys.", preamble + " Your task: port the parser to the new runtime."
        self.main_reply(use("zed", one), use("q-7", two))
        self.assertEqual(self.first("l2", "q-7", two), "q-7")
        self.assertEqual(self.first("l1", "zed", one), "zed")


class NameSurvivesCompaction(Base):
    def test_a_compacted_sub_agent_keeps_its_name(self):
        prompt = "Audit the vault module for stale keys and report each with file and line."
        self.main_reply(use("zed", prompt))
        self.assertEqual(self.first("c1", "zed", prompt), "zed")
        after = [{"role": "user", "content": SUMMARY},
                 {"role": "assistant", "content": [{"type": "text", "text": "continuing"}]},
                 {"role": "user", "content": "Continue with the remaining keys."}]
        self.assertEqual(self.sub("c1", "zed", after), "zed")


if __name__ == "__main__":
    unittest.main()
