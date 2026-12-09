import contextlib, io, json, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import agents, cli, config, proxy
from getalmnc.pipeline import Pipeline

TOOLS = [{"name": "Read", "input_schema": {"type": "object"}}, {"name": "Agent", "input_schema": {"type": "object"}}]
NOTES = ("\n\nNotes:\n- Agent threads always have their cwd reset between bash calls, as a result please only use absolute file paths.\n"
         "- In your final response, share file paths (always absolute, never relative) that are relevant to the task.\n"
         "- For clear communication with the user the assistant MUST avoid using emojis.")
HOUSE = "Agent threads always have their cwd reset between bash calls, as a result please only use absolute file paths."
BODY = {"zed": "You audit storage code for stale keys and leaked secrets.",
        "q-7": "You port parsers between languages, one unit at a time."}


def agent_file(folder, name, body):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name.replace(':', '-')}.md").write_text(f"---\nname: {name}\ndescription: d\n---\n\n{body}\n", encoding="utf-8")


def plugin_agent(home, plugin, name, body):
    version = home / "plugins" / "cache" / "mkt" / plugin.lower() / "1.0.0"
    (version / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    (version / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": plugin}), encoding="utf-8")
    agent_file(version / "agents", name, body)


def use(i, kind, prompt):
    return {"type": "tool_use", "id": f"toolu_{kind}_{i}", "name": "Agent", "input": {"subagent_type": kind, "description": "d", "prompt": prompt}}


def answer(text, stop="end_turn"):
    return {"content": [{"type": "text", "text": text}], "stop_reason": stop}


class Live(unittest.TestCase):
    def setUp(self):
        self.saved = {k: os.environ.get(k) for k in ("ALMNC_HOME", "CLAUDE_CONFIG_DIR")}
        self.cwd = os.getcwd()
        home, self.claude, proj = (Path(tempfile.mkdtemp()) for _ in range(3))
        (proj / ".git").mkdir()
        self.proj = proj
        for name, body in BODY.items():
            agent_file(self.claude / "agents", name, body)
        os.environ["ALMNC_HOME"], os.environ["CLAUDE_CONFIG_DIR"] = str(home), str(self.claude)
        os.chdir(proj)
        cfg = config.load()
        cfg["memory"]["summary_model"] = ""
        self.layers, self.m, self.store = proxy.build_layers(cfg)
        self.pipe = Pipeline(cfg, state=self.m.state, memory_store=self.store, layers=self.layers, log=type("L", (), {"write": lambda s, r: None})())
        self.history = [{"role": "user", "content": "earlier ledger question"}]
        self.main(answer("earlier answer"))

    def tearDown(self):
        os.chdir(self.cwd)
        self.store.close()
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def env(self):
        return "\n\nHere is useful information about the environment you are running in:\n<env>\n - Primary working directory: " + self.proj.as_posix() + "\n</env>"

    def decide(self, headers, body):
        ctx, _, orig, _ = self.pipe.decide(json.dumps(body).encode(), headers, "messages")
        return ctx, orig

    def observe(self, ctx, orig, reply):
        for layer in self.layers:
            if hasattr(layer, "observe"):
                layer.observe(ctx, orig, reply)

    def main_request(self):
        body = {"model": "claude-opus-4-5", "max_tokens": 64, "system": [{"type": "text", "text": "You are Claude Code." + self.env()}],
                "tools": TOOLS, "messages": list(self.history)}
        return self.decide({"x-claude-code-session-id": "sess"}, body)

    def main(self, reply):
        ctx, orig = self.main_request()
        self.observe(ctx, orig, reply)
        self.history += [{"role": "assistant", "content": reply["content"]}, {"role": "user", "content": "next step"}]

    def sub(self, agent_id, body, messages, header="custom", lead=()):
        system = [{"type": "text", "text": "You are Claude Code, Anthropic's official CLI for Claude."}]
        system += [{"type": "text", "text": text} for text in lead]
        system.append({"type": "text", "text": body + NOTES + self.env()})
        req = {"model": "claude-sonnet-4-5", "max_tokens": 64, "system": system, "tools": TOOLS, "messages": messages}
        ctx, orig = self.decide({"x-claude-code-session-id": "sess", "x-claude-code-agent-id": agent_id, "x-claude-code-agent-type": header}, req)
        self.assertEqual(ctx.thread, "sub")
        return ctx, orig

    def run_sub(self, agent_id, body, prompt, lead=()):
        ctx, orig = self.sub(agent_id, body, [{"role": "user", "content": prompt}], lead=lead)
        self.observe(ctx, orig, answer(f"{agent_id} done"))
        return ctx

    def stored(self, ctx):
        row = self.m.store.run("select agent_type from convo where lane = ?", (ctx.lane,))
        self.assertTrue(row, "the sub-agent's work was not stored")
        return row[0]["agent_type"]


class MixedCaseNamesClaimTheirCall(Live):
    """A body-named agent must use up its parent's Agent call whatever the case of its name: Agent calls are stored keyed
    (lower case) while the scanned name keeps the file's case, so the call stays free and the next generic agent whose
    first message holds that prompt (a REPL spawn, an agent whose body is too short to scan) takes the other agent's
    layer and reads its memory."""

    def cases(self):
        agent_file(self.claude / "agents", "Vex", "You inspect the payment ledger for rounding drift.")
        agent_file(self.proj / ".claude" / "agents", "KiteRunner", "You trace flaky tests back to their shared fixtures.")
        plugin_agent(self.claude, "MyPlug", "Rev", "You review pull requests for the plug plugin carefully.")
        agent_file(self.claude / "agents", "lower-one", "You check release notes against the merged changes.")
        return {"Vex": "You inspect the payment ledger for rounding drift.",
                "KiteRunner": "You trace flaky tests back to their shared fixtures.",
                "MyPlug:Rev": "You review pull requests for the plug plugin carefully.",
                "lower-one": "You check release notes against the merged changes."}

    def test_each_agent_source_and_case(self):
        named = self.cases()
        prompts = {name: f"Work item for {name}: inspect the module named orchid and list each site." for name in named}
        self.main({"content": [use(i, name, prompts[name]) for i, name in enumerate(named)], "stop_reason": "tool_use"})
        for i, name in enumerate(named):
            with self.subTest(agent=name):
                first = self.run_sub(f"named-{i}", named[name], prompts[name])
                self.assertEqual(agents.layer_name(first.agent_type), agents.layer_name(name))
                self.assertEqual(self.stored(first), agents.layer_name(name))
                other = self.run_sub(f"other-{i}", "Short.", prompts[name])
                self.assertEqual(agents.layer_name(other.agent_type), "agent",
                                 f"the call {name} was spawned by is used twice: an unrelated agent took the layer {name}")
                self.assertEqual(self.stored(other), "agent")


class SharedSystemTextNamesNoAgent(Live):
    """Every sub-agent's system prompt carries text besides its own body (Claude Code's Notes and environment, text a
    hook or --append-system-prompt adds). A scanned body found only in that shared text is not the running agent's
    definition: matching the longest body anywhere in the prompt files every agent with a shorter body, and every
    unscanned one, under that agent's layer, where it also reads that agent's memory."""

    def test_body_inside_shared_text(self):
        agent_file(self.claude / "agents", "house", HOUSE)
        self.assertGreater(len(HOUSE), max(len(b) for b in BODY.values()))
        prompts = {"zed": "Audit the orchid vault for stale keys now.", "q-7": "Port the orchid lexer and run its tests.",
                   "nobody": "Summarise the orchid changelog for the release."}
        self.main({"content": [use(i, k, prompts[k]) for i, k in enumerate(prompts)], "stop_reason": "tool_use"})
        for where, lead in (("notes after the body", ()), ("a block before the body", (HOUSE,))):
            for kind, prompt in prompts.items():
                with self.subTest(shared=where, agent=kind):
                    ctx = self.run_sub(f"{kind}-{len(lead)}", BODY.get(kind, "Short."), prompt, lead)
                    self.assertNotEqual(agents.layer_name(ctx.agent_type), "house", "named from text every sub-agent carries")
                    if kind in BODY:
                        self.assertEqual(ctx.agent_type, kind)


class NameIsStableForStoredWork(Live):
    """The layer a sub-agent's conversation is stored under must be the layer it later reads. Claude Code can start an
    Agent call before the proxy has noted the parent's reply (the tool starts as its block arrives); the first request
    then has no name and its conversation row is created under `agent`, and once the call is noted the next request
    resolves the real name, so the agent reads a layer that does not hold its own conversation."""

    def test_first_request_before_parent_reply_is_noted(self):
        prompt = "Port the orchid lexer to the new runtime and run its tests."
        main_ctx, main_orig = self.main_request()
        early, orig = self.sub("k-1", "Short.", [{"role": "user", "content": prompt}])
        reply = {"content": [use(0, "q-7", prompt)], "stop_reason": "tool_use"}
        self.observe(main_ctx, main_orig, reply)
        self.observe(early, orig, answer("reading", "tool_use"))
        later, orig = self.sub("k-1", "Short.", [{"role": "user", "content": prompt},
                                                 {"role": "assistant", "content": [{"type": "text", "text": "reading"}]},
                                                 {"role": "user", "content": "continue"}])
        self.observe(later, orig, answer("done"))
        self.assertEqual(early.lane, later.lane)
        readable = self.m.readable(later.agent_type)
        stored = self.stored(later)
        self.assertTrue(readable is None or stored in readable,
                        f"conversation stored under {stored!r} but the agent now reads {sorted(readable)}")


class OwnerLayerIsListed(Live):
    """The owner's conversations are the layer `lead` (decision 0005); `almnc layers` must list every layer."""

    def test_lead_listed_after_owner_writes(self):
        self.assertTrue(self.m.store.run("select 1 from convo where parent = 0 and agent_type = 'lead'"))
        self.assertIn("lead", {row["name"] for row in self.m.layers()})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli._layers([])
        self.assertIn("lead", out.getvalue())


if __name__ == "__main__":
    unittest.main()
