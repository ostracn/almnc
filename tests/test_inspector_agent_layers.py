import contextlib, importlib, inspect, io, json, os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import agents, cli, config, library, mcp, startup
from getalmnc.memory import Memory, MemoryLayer
from getalmnc.pipeline import Ctx, Pipeline
from getalmnc.store import Store

SECRET = "quagga"


def mem(path=None):
    return Memory(Store(Path(path or tempfile.mkdtemp()) / "almnc.db"))


def reply(text):
    return {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}


def work(prompt, tag, calls=6, skill=None):
    group = [{"role": "user", "content": prompt}]
    for i in range(calls):
        name, args = ("Skill", {"skill": skill}) if skill and i == 0 else ("Read", {"file_path": f"src/{tag}{i}.py"})
        group.append({"role": "assistant", "content": [{"type": "tool_use", "id": f"toolu_{tag}{i}", "name": name, "input": args}]})
        group.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"toolu_{tag}{i}", "content": f"{SECRET} output {tag} {i}"}]})
    return group


def stored(m, lane, group, answer, **owner):
    m.index(lane, "s1", "pp", group, reply(answer), finished=True, **owner)
    library.record(m, lane, group + [{"role": "assistant", "content": reply(answer)["content"]}], 0)


class EveryMcpToolFollowsTheLayers(unittest.TestCase):
    def setUp(self):
        self.m = mem()
        self.m.store.run("insert into project (key, name, root, first_seen, last_seen) values ('pp', 'pp', '', 0, 0)")
        stored(self.m, "L", work(f"owner {SECRET} payroll migration plan", "lead"), f"owner {SECRET} migration done")
        self.p = self.m.convo_of("L")
        stored(self.m, "Q", work(f"q7 {SECRET} vault audit task", "q"), f"q7 {SECRET} audit done", parent=self.p["id"], agent_type="q-7")
        stored(self.m, "Z", work("zed own wombat task", "z"), "zed wombat done", parent=self.p["id"], agent_type="zed")
        self.m.save_raw("Q", "toolu_q_raw", f"{SECRET} raw q7 result")
        self.m.save_raw("L", "toolu_lead_raw", f"{SECRET} raw lead result")
        self.q_convo = self.m.store.run("select id from convo where lane = 'Q'")[0][0]
        self.q_node = self.m.leaves("Q")[0]
        self.lead_node = self.m.leaves("L")[0]
        topic = self.m.store.run("select parent from node where id = ?", (self.q_node,))[0][0]
        self.calls = {
            "memory_search": [{"query": f"{SECRET} audit vault", "project": "all"}, {"query": f"{SECRET} payroll migration", "project": "all"},
                              {"conversation": self.q_convo}, {"conversation": self.p["id"]}, {"conversation": self.q_convo, "query": SECRET}],
            "memory_read": [{"id": self.q_node}, {"id": self.q_node, "full": True}, {"id": self.lead_node, "full": True},
                            {"id": topic or self.q_node, "full": True}, {"result": "toolu_q_raw"}, {"result": "toolu_lead_raw"}, {"result": "toolu_q0"}],
            "memory_projects": [{}],
            "memory_list": [{"project": "all"}],
            "memory_handover": [{"conversation": self.q_convo}, {"conversation": self.p["id"]}, {}],
            "memory_user_messages": [{"conversation": self.q_convo}, {"conversation": self.p["id"]}, {"project": "all", "query": SECRET}],
            "library_find": [{"query": f"{SECRET} payroll migration plan"}, {"query": f"{SECRET} vault audit task"}],
        }

    def call(self, name, args, agent):
        try:
            return mcp.call(self.m, name, args, os.getcwd(), agent)
        except ValueError as exc:
            return str(exc)

    def test_the_table_covers_every_tool_that_reads_stored_text(self):
        self.assertEqual({t["name"] for t in mcp.TOOLS} - set(self.calls), {"errors"})

    def test_no_tool_shows_another_layer_to_a_default_caller(self):
        for agent in ("zed", "Zed", "lead", ""):
            for name, variants in self.calls.items():
                for args in variants:
                    with self.subTest(agent=agent, tool=name, args=args):
                        self.assertNotIn(SECRET, self.call(name, args, agent).lower())

    def test_full_transcript_and_library_follow_a_grant(self):
        self.m.add_layer("zed", "user", "q-7,lead")
        self.assertIn(SECRET, self.call("memory_read", {"id": self.q_node, "full": True}, "zed"))
        self.assertIn(SECRET, self.call("library_find", {"query": f"{SECRET} payroll migration plan"}, "zed"))
        self.assertIn(SECRET, self.call("memory_read", {"id": self.q_node, "full": True}, None))
        self.assertIn(SECRET, self.call("library_find", {"query": f"{SECRET} payroll migration plan"}, None))

    def test_a_hidden_conversation_answers_like_a_missing_one(self):
        missing = 10 ** 9
        for hidden in (self.q_convo, self.p["id"]):
            for extra in ({}, {"query": SECRET}, {"query": "wombat"}):
                with self.subTest(hidden=hidden, extra=extra):
                    self.assertEqual(self.call("memory_search", {"conversation": hidden, **extra}, "zed"),
                                     self.call("memory_search", {"conversation": missing, **extra}, "zed"))
                    self.assertEqual(self.call("memory_handover", {"conversation": hidden}, "zed"),
                                     self.call("memory_handover", {"conversation": missing}, "zed"))


class UsageCountsUseTheStoredLayer(unittest.TestCase):
    NAMES = ("Explore", "Plan", "", "lead", "LEAD", "Zed", "builder", "Q" * 70, "a,b")

    def test_skills_and_tools_a_sub_agent_type_keeps_using_are_pinned(self):
        for name in self.NAMES:
            with self.subTest(name=name):
                m = mem()
                stored(m, "L", work("owner task", "lead"), "done")
                p = m.convo_of("L")
                for n in range(2):
                    stored(m, f"S{n}", work(f"sub task {n}", f"s{n}", skill="deep-dive"), "sub done", parent=p["id"], agent_type=name)
                ctx = SimpleNamespace(state=m.state, memory_store=m.store, thread="sub", agent_type=name, project="pp", cwd="", profile="", role="")
                self.assertIn("deep-dive", startup.SkillsLayer().pinned(ctx))
                used = library.recently_used(m.store, "tool", "pp", agent_type=startup._sub_type(ctx))
                self.assertEqual(used.get("Read"), 2)


BUILD_V4 = """
create table buildconvo (id integer primary key, lane text unique not null, session text not null default '', project text not null default '',
    title text not null default '', lead integer not null default 0, agent_type text not null default '', attempt integer not null,
    started real not null, updated real not null, turns integer not null default 0);
create table buildnode (id integer primary key autoincrement, convo integer not null, project text not null default '', seq integer not null,
    ts real not null, title text not null default '', text text not null default '', mark text not null default '');
create virtual table buildnode_fts using fts5(title, text, tokenize='porter unicode61');
create table builddetail (node integer primary key, text text not null, search text not null);
create table attempt (id integer primary key, feature text not null, session text not null default '', lead integer not null default 0,
    project text not null default '', branch text not null default '', status text not null default 'open', strikes integer not null default 0,
    started real not null, updated real not null, agent_type text not null default '', told integer not null default 0, try integer not null default 0);
"""


class V4DatabaseKeepsSubAgentWork(unittest.TestCase):
    def test_build_layer_work_keeps_its_transcript_and_tool_output(self):
        d = tempfile.mkdtemp()
        m = mem(d)
        m.index("L", "s1", "pp", [{"role": "user", "content": "lead zebra question"}], reply("lead answer"), finished=True)
        lead = m.convo_of("L")["id"]
        m.store.db.executescript(BUILD_V4)
        transcripts = {}
        for i, name in enumerate(("Builder", "", "lead")):
            m.store.run("insert into attempt (id, feature, lead, project, started, updated, agent_type) values (?, 'f', ?, 'pp', 1, 1, ?)", (i + 1, lead, name))
            m.store.run("insert into buildconvo (lane, session, project, title, lead, agent_type, attempt, started, updated, turns) "
                        "values (?, 's1', 'pp', 'port the kiwi parser', ?, ?, ?, 1, 1, 1)", (f"S{i}", lead, name, i + 1))
            bc = m.store.run("select id from buildconvo where lane = ?", (f"S{i}",))[0][0]
            node = m.store.db.execute("insert into buildnode (convo, project, seq, ts, title, text, mark) values (?, 'pp', 0, 1, ?, ?, '')",
                                      (bc, f"port kiwi {i}", f"User: port kiwi {i}\nAssistant: done")).lastrowid
            m.store.run("insert into buildnode_fts (rowid, title, text) values (?, ?, ?)", (node, f"port kiwi {i}", f"User: port kiwi {i}\nAssistant: done"))
            transcripts[f"S{i}"] = f"User: port kiwi {i}\n[tool Bash] pytest\n[result]\n  | FAILED test_kiwi_{SECRET}{i} expected 3\nAssistant: done"
            m.store.run("insert into builddetail (node, text, search) values (?, ?, ?)", (node, transcripts[f"S{i}"], transcripts[f"S{i}"]))
        m.store.run("insert or replace into meta values ('memory_version', '4')")
        m.store.close()
        m2 = mem(d)
        self.assertEqual(m2.store.run("select value from meta where key = 'memory_version'")[0][0], "6")
        for lane, want in transcripts.items():
            with self.subTest(lane=lane):
                leaves = m2.leaves(lane)
                self.assertEqual(len(leaves), 1)
                self.assertEqual(m2.detail(leaves[0]), want)
                layer = m2.store.run("select agent_type from convo where lane = ?", (lane,))[0][0]
                self.assertIn(leaves[0], [h["id"] for h in m2.search(f"test_kiwi_{SECRET}{lane[1:]} expected", layers={layer})])
        m3 = mem(d)
        self.assertEqual(m3.store.run("select count(*) from convo")[0][0], 4)


class SetupNamesLayersAsClaudeCodeNamesAgents(unittest.TestCase):
    def tree(self):
        home, proj = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        (home / "agents").mkdir()
        (home / "agents" / "file-stem.md").write_text("---\nname: real-name\ndescription: d\n---\nbody\n")
        (proj / ".claude" / "agents").mkdir(parents=True)
        (proj / ".claude" / "agents" / "proj-file.md").write_text("---\ndescription: d\nname: proj-real\n---\nbody\n")
        plugin = home / "plugins" / "cache" / "mkt" / "plug" / "1.0.0"
        (plugin / "agents").mkdir(parents=True)
        (plugin / ".claude-plugin").mkdir()
        (plugin / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "plug"}))
        (plugin / "agents" / "rev.md").write_text("---\nname: rev\ndescription: d\n---\nbody\n")
        return home, proj

    def test_scan_uses_the_frontmatter_name_and_the_plugin_namespace(self):
        home, proj = self.tree()
        os.environ["CLAUDE_CONFIG_DIR"] = str(home)
        try:
            found = set(agents.scan(proj))
        finally:
            del os.environ["CLAUDE_CONFIG_DIR"]
        self.assertTrue({"real-name", "proj-real", "plug:rev"} <= found, found)
        self.assertFalse({"file-stem", "proj-file", "rev"} & found, found)

    def test_the_layer_setup_made_is_the_one_the_agent_writes_to(self):
        home, proj = self.tree()
        os.environ["CLAUDE_CONFIG_DIR"] = str(home)
        cwd = os.getcwd()
        os.chdir(proj)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                cli._setup([])
        finally:
            os.chdir(cwd)
            del os.environ["CLAUDE_CONFIG_DIR"]
        m = cli._memory_handle()
        m.index("LP", "s1", "pp", [{"role": "user", "content": "parent"}], reply("ok"), finished=True)
        p = m.convo_of("LP")
        for header in ("real-name", "proj-real", "plug:rev"):
            with self.subTest(header=header):
                m.index(f"lane-{header}", "s1", "pp", [{"role": "user", "content": f"work {header}"}], reply("ok"), finished=True,
                        parent=p["id"], agent_type=header)
                rows = {r["name"]: r["source"] for r in m.layers()}
                self.assertEqual(rows.get(agents.layer_name(header)), "scan")


class LayerComesFromTheHeaderOnly(unittest.TestCase):
    def test_a_system_prompt_line_does_not_pick_the_layer(self):
        pipe = Pipeline(config.load())
        for given in ("", "custom"):
            for marker in ("Almnc role: almnc:zed", "Almnc role: almnc:q-7"):
                with self.subTest(given=given, marker=marker):
                    ctx = Ctx(pipe, {"x-claude-code-session-id": "s", "x-claude-code-agent-id": "a1", "x-claude-code-agent-type": given}, "messages")
                    body = {"model": "m", "system": f"You help.\n{marker}\n", "tools": [{"name": "Read", "input_schema": {"type": "object"}}],
                            "messages": [{"role": "user", "content": "hi"}]}
                    pipe.rewrite(json.dumps(body).encode(), ctx)
                    self.assertEqual(ctx.thread, "sub")
                    self.assertEqual(ctx.agent_type, "")
                    self.assertEqual(agents.layer_name(ctx.agent_type), "agent")


class NoHostOrReviewLeftovers(unittest.TestCase):
    def test_worker_is_gone(self):
        with self.assertRaises(ImportError):
            importlib.import_module("getalmnc.worker")
        err = io.StringIO()
        with mock.patch.object(cli.launcher, "run", return_value=0) as run, contextlib.redirect_stderr(err):
            for word in ("worker", "route", "cloud"):  # retired words exit 1 and never start Claude Code
                self.assertEqual(cli.main([word]), 1)
                self.assertIn(f"almnc {word}: this command was removed", err.getvalue())
            run.assert_not_called()
        self.assertNotIn("worker", cli.USAGE.split("almnc report")[0])

    def test_memory_layer_has_no_strike_notes(self):
        src = inspect.getsource(MemoryLayer)
        self.assertNotIn("memory:strikes", src)
        self.assertNotIn("told", src)


class BaseWorkIsKept(unittest.TestCase):
    RULE = ("**Do not spawn agents unless the user asks.** Each spawn starts cold and re-derives context you already have "
            "\u2014 it's the expensive path on this plan. A task with \"multiple angles,\" \"thorough,\" or several parts is not a "
            "request to spawn; handle it inline with your own tools. Only use this tool when the user explicitly says to use a "
            "subagent, or names one of the available agent types.")

    def test_neutral_profile_defaults_and_opt_in_strip(self):
        d = config.DEFAULTS
        self.assertEqual((d["profile"]["off_plugins"], d["profile"]["off_skills"], d["profile"]["off_hooks"]), ([], [], []))
        for key in ("hooks", "strip_markers", "disable_claudeai_connectors"):
            self.assertIn(key, d["profile"])
        self.assertIs(d["startup"]["strip_spawn_rule"], False)

    def test_spawn_rule_is_cut_in_either_wording(self):
        for tail in ("", " This does not cover the `web-fetch` agent type where it is listed."):
            body = {"tools": [{"name": "Agent", "description": "Head.\n\n" + self.RULE + tail + "\n\nTail."}]}
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                startup.ForceAgentsLayer._strip_spawn_rule(body, SimpleNamespace(stats={}, proxy=None))
            self.assertEqual(body["tools"][0]["description"], "Head.\n\nTail.")
            self.assertEqual(err.getvalue(), "")

    def test_launch_joins_prompt_words_and_passes_flags_as_one_argument(self):
        from getalmnc import launcher
        self.assertEqual(launcher.one_prompt(["--model", "haiku", "fix", "the", "bug"]), ["--model", "haiku", "fix the bug"])
        cfg = config.load()
        self.assertTrue(launcher.with_memory_tools([], cfg)[0].startswith("--mcp-config="))

    def test_removed_features_stay_removed(self):
        import importlib
        for name in ("cheatsheet", "skills", "lessons"):
            with self.subTest(module=name):
                with self.assertRaises(ImportError):
                    importlib.import_module("getalmnc." + name)
        for name in ("cheatsheet", "skill", "lessons"):
            self.assertNotIn(name, cli.COMMANDS)
        self.assertNotIn("lessons", config.DEFAULTS)
        self.assertNotIn("cheatsheet", config.DEFAULTS)


if __name__ == "__main__":
    unittest.main()
