import contextlib, io, json, os, re, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import agents, cli, config, mcp, proxy
from getalmnc.memory import OLD_TABLES, Memory, MemoryLayer
from getalmnc.pipeline import Pipeline
from getalmnc.store import Store
from test_agent_layers import layer_ctx

ROOT = Path(__file__).parent.parent
SECRET = {"zed": "okapi", "q-7": "narwhal", "plug:rev": "axolotl"}
BODY = {"zed": "You are zed. Port parsers carefully and test each one.",
        "q-7": "You are q-7. Audit vaults and report every gap.",
        "plug:rev": "You review pull requests for the plug plugin."}


def reply(text):
    return {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}


def agent_tree(home):
    (home / "agents").mkdir()
    for name in ("zed", "q-7"):
        (home / "agents" / f"{name}-file.md").write_text(f"---\nname: {name}\ndescription: d\nmodel: sonnet\n---\n{BODY[name]}\n", encoding="utf-8")
    plugin = home / "plugins" / "cache" / "mkt" / "plug" / "1.0.0"
    (plugin / "agents").mkdir(parents=True)
    (plugin / ".claude-plugin").mkdir()
    (plugin / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "plug"}), encoding="utf-8")
    (plugin / "agents" / "rev.md").write_text(f"---\nname: rev\ndescription: d\n---\n{BODY['plug:rev']}\n", encoding="utf-8")


class ScannedAgentsWriteToTheirOwnLayerInALiveSession(unittest.TestCase):
    """Claude Code sends x-claude-code-agent-type: custom for every agent defined in ~/.claude/agents, a project's
    .claude/agents or a plugin (only built-in agents such as general-purpose or Explore send their own name). The agent's
    name reaches the proxy only through the main thread's Agent call (subagent_type, prompt) and the agent's own system
    prompt. Each scanned agent must still write to, and recall from, the layer setup gave it."""

    def setUp(self):
        self.saved = {k: os.environ.get(k) for k in ("ALMNC_HOME", "CLAUDE_CONFIG_DIR")}
        self.cwd = os.getcwd()
        home, claude, proj = (Path(tempfile.mkdtemp()) for _ in range(3))
        agent_tree(claude)
        (proj / ".git").mkdir()
        self.proj = proj.as_posix()
        os.environ["ALMNC_HOME"], os.environ["CLAUDE_CONFIG_DIR"] = str(home), str(claude)
        os.chdir(proj)
        with contextlib.redirect_stdout(io.StringIO()):
            cli._setup([])
        cfg = config.load()
        cfg["memory"]["summary_model"] = ""
        self.layers, self.m, self.store = proxy.build_layers(cfg)
        self.pipe = Pipeline(cfg, state=self.m.state, memory_store=self.store, layers=self.layers, log=type("L", (), {"write": lambda s, r: None})())

    def tearDown(self):
        os.chdir(self.cwd)
        self.store.close()
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def send(self, headers, body, answer):
        ctx, sent, orig, _ = self.pipe.decide(json.dumps(body).encode(), headers, "messages")
        for layer in self.layers:
            if hasattr(layer, "observe"):
                layer.observe(ctx, orig, answer)
        return ctx, sent.decode("utf-8", "replace") if isinstance(sent, bytes) else sent

    def env(self):
        return "\n\nHere is useful information about the environment you are running in:\n<env>\n - Primary working directory: " + self.proj + "\n</env>"

    def spawn(self, name, n):
        prompt = f"Task {n} for {name}: port the kiwi parser module {n} and report"
        body = {"model": "claude-sonnet-4-5", "max_tokens": 64, "system": [{"type": "text", "text": BODY[name] + self.env()}],
                "tools": [{"name": "Read", "input_schema": {"type": "object"}}], "messages": [{"role": "user", "content": prompt}]}
        head = {"x-claude-code-session-id": "sess", "x-claude-code-agent-id": f"agent-{name}-{n}", "x-claude-code-agent-type": "custom"}
        return self.send(head, body, reply(f"{name} finished kiwi module {n}: {SECRET[name]} result"))

    def run_session(self):
        calls = [(name, n) for n in (1, 2) for name in ("zed", "q-7", "plug:rev")]
        tools = [{"name": "Read", "input_schema": {"type": "object"}}, {"name": "Agent", "input_schema": {"type": "object"}}]
        messages = [{"role": "user", "content": "earlier kiwi question"}, {"role": "assistant", "content": [{"type": "text", "text": "earlier answer"}]},
                    {"role": "user", "content": "port the kiwi parser with the agents"}]
        uses = [{"type": "tool_use", "id": f"toolu_{i}", "name": "Agent",
                 "input": {"subagent_type": name, "description": f"{name} {n}", "prompt": f"Task {n} for {name}: port the kiwi parser module {n} and report"}}
                for i, (name, n) in enumerate(calls)]
        main = {"model": "claude-opus-4-5", "max_tokens": 64, "system": [{"type": "text", "text": "You are Claude Code." + self.env()}],
                "tools": tools, "messages": messages}
        self.send({"x-claude-code-session-id": "sess"}, main, {"content": [{"type": "text", "text": "spawning"}] + uses, "stop_reason": "tool_use"})
        return {(name, n): self.spawn(name, n) for name, n in calls}

    def test_each_scanned_agent_stores_under_its_own_layer_and_reads_only_it(self):
        done = self.run_session()
        self.assertTrue(all(r["project"] for r in self.m.store.run("select project from convo")))
        names = {r["name"]: r["source"] for r in self.m.layers()}
        self.assertNotIn("custom", names, "every custom agent was filed under the header value 'custom', one layer shared by all of them")
        for (name, n), (ctx, _) in done.items():
            with self.subTest(agent=name, spawn=n):
                row = self.m.store.run("select agent_type from convo where lane = ?", (ctx.lane,))
                self.assertTrue(row, "the sub-agent's work was not stored")
                self.assertEqual(row[0]["agent_type"], agents.layer_name(name))
                self.assertEqual(names.get(agents.layer_name(name)), "scan")
        for name in SECRET:
            for other, word in SECRET.items():
                with self.subTest(reader=name, writer=other):
                    hits = [h for h in self.m.search(f"{word} result kiwi", layers=self.m.readable(name)) if word in h["text"]]
                    self.assertEqual(bool(hits), other == name, hits)

    def test_a_later_spawn_recalls_its_own_earlier_work_and_no_other_agents(self):
        done = self.run_session()
        for name in SECRET:
            with self.subTest(agent=name):
                _, sent = done[(name, 2)]
                self.assertIn(f"Earlier {agents.layer_name(name)} work", sent)
                for other, word in SECRET.items():
                    if other != name:
                        self.assertNotIn(word, sent)
                        self.assertNotIn(f"for {other}:", sent, f"{name} was shown {other}'s work")


class SubAgentNoteOnlyPointsWhereTheAgentMayRead(unittest.TestCase):
    """The note added to a sub-agent's first message must not send it to a conversation its layer cannot read: through the
    memory tools that answers as missing (ALMNC_AGENT set) or shows every layer filed under it (unset)."""

    def note_for(self, reads):
        m = Memory(Store(Path(tempfile.mkdtemp()) / "almnc.db"))
        m.index("other", "sess", "pp", [{"role": "user", "content": "parent kiwi task"}], reply("ok"), finished=True)
        m.state.merge("main:sess", lane="other")
        lead = m.convo_of("other")["id"]
        m.index("Q", "sess", "pp", [{"role": "user", "content": "q-7 kiwi audit"}], reply(f"{SECRET['q-7']} kiwi"), finished=True, parent=lead, agent_type="q-7")
        if reads is not None:
            m.add_layer("zed", "user", reads)
        body = {"tools": [{"name": "Read", "input_schema": {"type": "object"}}], "messages": [{"role": "user", "content": "zed kiwi parser port"}]}
        MemoryLayer(m).transform(body, layer_ctx(m, "sub", "ZLANE", "zed"))
        text = "\n".join(b.get("text", "") for b in body["messages"][0]["content"] if isinstance(b, dict))
        return m, text

    def test_every_conversation_the_note_names_is_readable_by_the_agent(self):
        for reads in (None, "", "q-7", "lead", "*"):
            with self.subTest(reads=reads):
                m, text = self.note_for(reads)
                for number in {int(x) for x in re.findall(r"conversation\D{0,4}(\d+)", text)}:
                    answer = mcp.call(m, "memory_search", {"conversation": number}, os.getcwd(), "zed")
                    self.assertFalse(answer.startswith("No stored conversation"), f"the note sends zed to conversation {number}, which zed cannot read:\n{text}")


class DecisionRecordsMatchTheStore(unittest.TestCase):
    def test_no_current_decision_describes_a_removed_table(self):
        tick = chr(96)
        for path in sorted((ROOT / "docs" / "decisions").glob("*.md")):
            text = path.read_text(encoding="utf-8")
            head = "\n".join(text.splitlines()[:6]).lower()
            if "superseded" in head or "replaced by" in head:
                continue
            with self.subTest(doc=path.name):
                tables = OLD_TABLES - {"identity", "attempt", "review", "layers", "roles", "records"}
                named = set(re.findall(tick + r"([a-z_]+)" + tick, text)) & tables
                stored = set(re.findall(r"saved in the " + tick + r"([a-z_]+)" + tick + " table", text)) & OLD_TABLES
                self.assertFalse(stored, f"{path.name} says data is saved in {sorted(stored)}, which the store drops at every start")
                self.assertFalse(named, f"{path.name} is not marked superseded but describes removed tables {sorted(named)}")


if __name__ == "__main__":
    unittest.main()
