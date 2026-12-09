import contextlib, io, json, os, re, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import agents, cli, config, mcp
from getalmnc.memory import Memory, MemoryLayer
from getalmnc.store import Store

ROOT = Path(__file__).parent.parent


def msgs(text):
    return [{"role": "user", "content": text}]


def reply(text):
    return {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}


def mem():
    return Memory(Store(Path(tempfile.mkdtemp()) / "almnc.db"))


def lead(m, lane="L", text="lead zebra question"):
    m.index(lane, "s1", "pp", msgs(text), reply("lead answer " + text), finished=True)
    return m.convo_of(lane)


def sub(m, parent, name, text, lane=None):
    lane = lane or f"sub-{name}-{abs(hash(text))}"
    m.index(lane, "s1", "pp", msgs(text), reply(text + " done"), finished=True, parent=parent["id"], agent_type=name)
    return lane


def run(m, tool, args, agent=None):
    return mcp.call(m, tool, args, os.getcwd(), agent)


class Names(unittest.TestCase):
    def test_layer_name_cases(self):
        for given, want in (("zed", "zed"), ("Zed", "zed"), ("ZED ", "zed"), ("q-7", "q-7"), ("", "agent"), (None, "agent"),
                            ("lead", "agent"), ("Lead", "agent"), (" LEAD ", "agent"), ("a,b", "a-b"), ("*", "-"),
                            ("x" * 64, "x" * 64), ("x" * 70, "x" * 64), ("Ünï", "ünï")):
            self.assertEqual(agents.layer_name(given), want, repr(given))

    def test_long_name_is_a_layer_of_64(self):
        m = mem()
        p = lead(m)
        sub(m, p, "Q" * 90, "longname walrus")
        self.assertEqual([r["name"] for r in m.layers()], ["lead", "q" * 64])


class Gate(unittest.TestCase):
    def setUp(self):
        self.m = mem()

    def test_owner_reads_everything(self):
        self.assertIsNone(self.m.readable(None))

    def test_default_is_own_layer_only(self):
        for name, want in (("zed", {"zed"}), ("ZED", {"zed"}), ("q-7", {"q-7"}), ("", {"agent"}), ("lead", {"agent"}), ("Lead", {"agent"})):
            self.assertEqual(self.m.readable(name), want, name)

    def test_named_lead_is_not_the_owner(self):
        self.assertEqual(self.m.add_layer("lead", "user", "q-7"), "lead")
        self.assertEqual(self.m.readable("lead"), {"agent"})
        self.assertEqual(self.m.readable("Lead"), {"agent"})
        self.assertIsNone(self.m.readable(None))

    def test_grants_and_star(self):
        self.m.add_layer("zed", "user", "q-7, Lead ,")
        self.assertEqual(self.m.readable("zed"), {"zed", "q-7", "lead"})
        self.m.add_layer("zed", "user", "*")
        self.assertIsNone(self.m.readable("zed"))
        self.m.add_layer("zed", "user", "")
        self.assertEqual(self.m.readable("zed"), {"zed"})

    def test_unknown_agent_reads_itself(self):
        self.assertEqual(self.m.readable("never-seen"), {"never-seen"})


class Writes(unittest.TestCase):
    def test_first_write_creates_an_auto_layer_with_default_reads(self):
        m = mem()
        p = lead(m)
        sub(m, p, "Zed", "wombat task")
        self.assertEqual(m.layers(), [{"name": "lead", "reads": "", "source": "auto"}, {"name": "zed", "reads": "", "source": "auto"}])

    def test_owner_rows_are_lead_and_make_the_lead_layer(self):
        m = mem()
        p = lead(m)
        self.assertEqual(m.store.run("select agent_type from convo where id = ?", (p["id"],))[0][0], "lead")
        self.assertEqual(m.layers(), [{"name": "lead", "reads": "", "source": "auto"}])

    def test_sub_named_lead_or_empty_is_stored_under_agent(self):
        m = mem()
        p = lead(m)
        for name in ("lead", "LEAD", "", "  "):
            lane = sub(m, p, name, "task " + name.strip() + "x", lane="l-" + repr(name))
            self.assertEqual(m.store.run("select agent_type from convo where lane = ?", (lane,))[0][0], "agent")
        self.assertEqual([r["name"] for r in m.layers()], ["agent", "lead"])

    def test_later_writes_keep_user_edits(self):
        m = mem()
        p = lead(m)
        m.add_layer("zed", "user", "q-7")
        sub(m, p, "zed", "again wombat")
        self.assertEqual([l for l in m.layers() if l["name"] != "lead"], [{"name": "zed", "reads": "q-7", "source": "user"}])

    def test_roles_and_config_names_do_not_skip_a_sub_agent(self):
        m = mem()
        p = lead(m)
        for name in ("inspector", "Code-Reviewer", "judge"):
            lane = sub(m, p, name, f"{name} kiwi work")
            self.assertNotIn("review", {r["name"] for r in m.store.run("pragma table_info(convo)")})
            self.assertTrue(m.leaves(lane))

    def test_role_env_has_no_effect(self):
        m = mem()
        p = lead(m)
        sub(m, p, "zed", "emu work")
        os.environ["ALMNC_ROLE"] = "reviewer"
        try:
            self.assertEqual(len(m.search("emu", project="pp", layers=m.readable(None))), 1)
        finally:
            del os.environ["ALMNC_ROLE"]


class Reads(unittest.TestCase):
    def setUp(self):
        self.m = mem()
        self.p = lead(self.m)
        self.m.store.run("insert into project (key, name, root, first_seen, last_seen) values ('pp', 'pp', '', 0, 0)")
        self.zed = sub(self.m, self.p, "zed", "zedword narwhal plan")
        self.q = sub(self.m, self.p, "q-7", "qword narwhal plan")
        self.m.save_raw(self.q, "toolu_q7", "q7 secret output")
        self.m.save_raw(self.zed, "toolu_zed", "zed own output")
        self.q_node = self.m.leaves(self.q)[0]
        self.q_convo = self.m.convo_of(self.q) or self.m.store.run("select id from convo where lane = ?", (self.q,))[0]

    def grant(self):
        self.m.add_layer("zed", "user", "q-7")

    def test_search_default_and_granted(self):
        for layers_of in ("zed", "Zed"):
            texts = [h["text"] for h in self.m.search("narwhal", layers=self.m.readable(layers_of))]
            self.assertTrue(any("zedword" in t for t in texts))
            self.assertFalse(any("qword" in t for t in texts))
        self.grant()
        texts = [h["text"] for h in self.m.search("narwhal", layers=self.m.readable("zed"))]
        self.assertTrue(any("qword" in t for t in texts))

    def test_search_deep_transcript_path(self):
        self.m.index("deepq", "s1", "pp", [{"role": "user", "content": "go"}], reply("done"), finished=True, parent=self.p["id"], agent_type="q-7")
        hits = self.m.search("narwhal", layers=self.m.readable("zed"), deep=True)
        self.assertFalse(any(h["cagent"] == "q-7" for h in hits))

    def test_search_in_a_conversation_and_within(self):
        pid = self.p["id"]
        self.assertEqual({h["cagent"] for h in self.m.within(pid, 20, self.m.readable("zed"))}, {"zed"})
        self.assertEqual({h["cagent"] for h in self.m.within(pid, 20, self.m.readable(None))}, {"lead", "zed", "q-7"})
        self.grant()
        self.assertEqual({h["cagent"] for h in self.m.within(pid, 20, self.m.readable("zed"))}, {"zed", "q-7"})
        hits = self.m.search("narwhal", convo=pid, layers=self.m.readable("zed"))
        self.assertEqual({h["cagent"] for h in hits}, {"zed", "q-7"})

    def test_read_by_id(self):
        self.assertIsNone(self.m.read(self.q_node, self.m.readable("zed")))
        self.assertIsNotNone(self.m.read(self.q_node, self.m.readable(None)))
        self.grant()
        self.assertIsNotNone(self.m.read(self.q_node, self.m.readable("zed")))

    def test_raw_result_by_call_id(self):
        self.assertIsNone(self.m.raw("toolu_q7", self.m.readable("zed")))
        self.assertEqual(self.m.raw("toolu_zed", self.m.readable("zed")), "zed own output")
        self.assertEqual(self.m.raw("toolu_q7"), "q7 secret output")
        self.grant()
        self.assertEqual(self.m.raw("toolu_q7", self.m.readable("zed")), "q7 secret output")

    def test_recent_user_messages_and_standing(self):
        self.assertEqual(self.m.recent(layers=self.m.readable("zed")), [])
        self.assertEqual(len(self.m.recent(layers=self.m.readable(None))), 1)
        self.m.add_layer("zed", "user", "lead")
        self.assertEqual(len(self.m.recent(layers=self.m.readable("zed"))), 1)
        cid = self.q_convo["id"]
        self.m.add_layer("zed", "user", "")
        self.assertEqual(self.m.user_messages(convo_id=cid, layers=self.m.readable("zed")), [])
        self.assertEqual(len(self.m.user_messages(convo_id=cid, layers=self.m.readable(None))), 1)

    def test_recall_note(self):
        note = self.m.recall("pp", "narwhal plan", "askerlane", 4000, agent_type="zed")
        self.assertIn("zedword", note)
        self.assertNotIn("qword", note)
        self.assertNotIn("lead zebra", note)
        self.m.add_layer("zed", "user", "q-7,lead")
        note = self.m.recall("pp", "narwhal plan", "askerlane", 4000, agent_type="zed")
        self.assertIn("qword", note)
        self.assertIn("lead zebra", note)
        owner = self.m.recall("pp", "narwhal plan", "askerlane", 4000)
        self.assertIn("lead zebra", owner)
        self.assertNotIn("unproven", owner)
        self.assertNotIn("unreviewed", owner)
        self.assertNotIn("zzz", self.m.recall("pp", "narwhal plan", "askerlane", 4000, agent_type="Lead"))

    def test_recall_for_unnamed_and_lead_named_agents_reads_only_agent_layer(self):
        sub(self.m, self.p, "", "unnamedword narwhal plan", lane="un1")
        for who in ("", "lead", "LEAD"):
            note = self.m.recall("pp", "narwhal plan", "askerlane", 4000, agent_type=who)
            self.assertIn("unnamedword", note, who)
            self.assertNotIn("zedword", note, who)
            self.assertNotIn("lead zebra", note, who)

    def test_mcp_tools_restricted_and_granted(self):
        qid, pid = self.q_node, self.p["id"]
        qc = self.q_convo["id"]
        nothing = run(self.m, "memory_search", {"query": "qword", "project": "all"}, "zed")
        self.assertEqual(nothing, "Nothing stored matches.")
        self.assertIn("qword", run(self.m, "memory_search", {"query": "qword", "project": "all"}))
        self.assertEqual(run(self.m, "memory_read", {"id": qid}, "zed"), "No stored item has that id.")
        self.assertEqual(run(self.m, "memory_read", {"id": 10 ** 6}, "zed"), "No stored item has that id.")
        self.assertIn("qword", run(self.m, "memory_read", {"id": qid}))
        self.assertIn("No stored tool result", run(self.m, "memory_read", {"result": "toolu_q7"}, "zed"))
        self.assertIn("q7 secret", run(self.m, "memory_read", {"result": "toolu_q7"}))
        self.assertNotIn("qword", run(self.m, "memory_search", {"conversation": pid}, "zed"))
        self.assertIn("qword", run(self.m, "memory_search", {"conversation": pid}))
        self.assertEqual(run(self.m, "memory_list", {"project": "all"}, "zed"), "No conversation is stored for that.")
        self.assertIn("lead zebra", run(self.m, "memory_list", {"project": "all"}))
        self.assertEqual(run(self.m, "memory_handover", {"conversation": pid}, "zed"), "No stored conversation matches. memory_list shows them.")
        self.assertEqual(run(self.m, "memory_handover", {"conversation": qc}, "zed"), "No stored conversation matches. memory_list shows them.")
        self.assertEqual(run(self.m, "memory_user_messages", {"conversation": qc}, "zed"), "Nothing the person typed matches.")
        self.assertIn("qword", run(self.m, "memory_user_messages", {"conversation": qc}))
        self.assertEqual(run(self.m, "memory_projects", {}, "zed"), "No conversations are stored yet.")
        self.grant()
        self.m.add_layer("zed", "user", "q-7,lead")
        self.assertIn("qword", run(self.m, "memory_search", {"query": "qword", "project": "all"}, "zed"))
        self.assertIn("qword", run(self.m, "memory_read", {"id": qid}, "zed"))
        self.assertIn("q7 secret", run(self.m, "memory_read", {"result": "toolu_q7"}, "zed"))
        self.assertIn("lead zebra", run(self.m, "memory_list", {"project": "all"}, "zed"))
        self.assertIn("Handover", run(self.m, "memory_handover", {"conversation": pid}, "zed"))
        self.assertIn("qword", run(self.m, "memory_user_messages", {"conversation": qc}, "zed"))
        self.assertIn("lead zebra", run(self.m, "memory_projects", {}, "zed"))

    def test_mcp_star_reads_everything(self):
        self.m.add_layer("zed", "user", "*")
        self.assertIn("qword", run(self.m, "memory_search", {"query": "qword", "project": "all"}, "zed"))

    def test_mcp_server_reads_the_caller_from_the_environment(self):
        home = tempfile.mkdtemp()
        before = os.environ["ALMNC_HOME"]
        os.environ["ALMNC_HOME"] = home
        try:
            m = Memory(Store(Path(home) / "almnc.db"))
            p = lead(m)
            sub(m, p, "q-7", "qword narwhal plan")
            m.store.close()
            call = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": "memory_search", "arguments": {"query": "qword", "project": "all"}}}) + "\n"

            def served(agent):
                if agent is None:
                    os.environ.pop("ALMNC_AGENT", None)
                else:
                    os.environ["ALMNC_AGENT"] = agent
                out = io.BytesIO()
                mcp.serve(io.BytesIO(call.encode()), out)
                return json.loads(out.getvalue())["result"]["content"][0]["text"]

            try:
                self.assertIn("qword", served(None))
                self.assertIn("qword", served("q-7"))
                self.assertEqual(served("zed"), "Nothing stored matches.")
                self.assertEqual(served(""), "Nothing stored matches.")
                self.assertEqual(served("lead"), "Nothing stored matches.")
            finally:
                os.environ.pop("ALMNC_AGENT", None)
        finally:
            os.environ["ALMNC_HOME"] = before


class Migration(unittest.TestCase):
    def test_existing_database_gets_layers_and_lead_rows(self):
        d = tempfile.mkdtemp()
        m = Memory(Store(Path(d) / "almnc.db"))
        p = lead(m)
        sub(m, p, "x", "oldwork aardvark", lane="s-a")
        sub(m, p, "x", "oldwork badger", lane="s-b")
        sub(m, p, "x", "oldwork cobra", lane="s-c")
        m.store.run("update convo set agent_type = '' where parent = 0")
        m.store.run("update convo set agent_type = 'Mixed-CASE' where lane = 's-a'")
        m.store.run("update convo set agent_type = '' where lane = 's-b'")
        m.store.run("update convo set agent_type = 'lead' where lane = 's-c'")
        m.store.run("delete from layer")
        m.store.run("insert or replace into meta values ('memory_version','5')")
        m2 = Memory(Store(Path(d) / "almnc.db"))
        got = {r[0]: r[1] for r in m2.store.run("select lane, agent_type from convo")}
        self.assertEqual(got, {"L": "lead", "s-a": "mixed-case", "s-b": "agent", "s-c": "agent"})
        self.assertEqual({r["name"]: (r["reads"], r["source"]) for r in m2.layers()},
                         {"mixed-case": ("", "auto"), "agent": ("", "auto")})
        self.assertEqual(m2.store.run("select value from meta where key = 'memory_version'")[0][0], "6")
        self.assertIsNotNone(m2.convo_of("L"))
        self.assertEqual({h["cagent"] for h in m2.search("oldwork", layers=m2.readable("Mixed-CASE"))}, {"mixed-case"})

    def test_migration_runs_once_and_keeps_user_layers(self):
        d = tempfile.mkdtemp()
        m = Memory(Store(Path(d) / "almnc.db"))
        m.add_layer("zed", "user", "q-7")
        m2 = Memory(Store(Path(d) / "almnc.db"))
        self.assertEqual(m2.layers(), [{"name": "zed", "reads": "q-7", "source": "user"}])

    def test_fresh_database_is_current(self):
        m = mem()
        self.assertEqual(m.store.run("select value from meta where key = 'memory_version'")[0][0], "6")
        self.assertEqual(m.layers(), [])


def layer_ctx(m, thread, lane, agent=""):
    return SimpleNamespace(cfg=config.load(), thread=thread, lane=lane, session="sess", project="pp", agent_type=agent,
                           state=m.state, stats={}, proxy=SimpleNamespace(log=SimpleNamespace(write=lambda r: None)))


def exchange_bodies(big):
    tools = [{"name": "Read", "input_schema": {"type": "object"}}]
    first = msgs("inspect the parser please")
    call = {"role": "assistant", "content": [{"type": "text", "text": "reading"}, {"type": "tool_use", "id": "toolu_1", "name": "Read", "input": {"path": "a.py"}}]}
    result = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": big}]}
    tool_reply = {"content": call["content"], "stop_reason": "tool_use"}
    final = reply("the parser is fine")
    return ({"tools": tools, "messages": first}, tool_reply), ({"tools": tools, "messages": first + [call, result]}, final)


class Parity(unittest.TestCase):
    def store(self, m, thread, lane):
        layer = MemoryLayer(m)
        ctx = layer_ctx(m, thread, lane, "zed" if thread == "sub" else "")
        for orig, rep in exchange_bodies("line of output\n" * 2500):
            layer.observe(ctx, orig, rep)

    def rows(self, m, lane):
        c = m.store.run("select * from convo where lane = ?", (lane,))[0]
        nodes = m.store.run("select id, kind, seq, title, text, mark, mstatus, facts, tries from node where convo = ? order by id", (c["id"],))
        base = {(n["kind"], n["seq"], n["title"], n["text"], n["mark"], n["mstatus"], n["facts"], n["tries"]) for n in nodes}
        detail = sorted(m.detail(n["id"]) for n in nodes if n["kind"] == "leaf")
        search = sorted(r[0] for n in nodes for r in m.store.run("select text from detail_fts where rowid = ?", (n["id"],)))
        raw = sorted((r["tool_use_id"], r["size"], m.raw(r["tool_use_id"])) for r in m.store.run("select tool_use_id, size from raw where lane = ?", (lane,)))
        shape = {k: c[k] for k in ("title", "turns", "summary", "last_user", "last_reply", "project", "sumturns", "closecheck")}
        return shape, base, detail, search, raw

    def test_main_and_sub_exchange_store_the_same_rows(self):
        m = mem()
        p = lead(m, "other", "parent task")
        m.state.merge("main:sess", lane="other")
        self.store(m, "main", "MAINLANE")
        self.store(m, "sub", "SUBLANE")
        main, subrows = self.rows(m, "MAINLANE"), self.rows(m, "SUBLANE")
        self.assertEqual(main, subrows)
        self.assertTrue(main[1] and main[2] and main[4], "the exchange must include nodes, a transcript and the kept tool result")
        self.assertIn("toolu_1", [r[0] for r in main[4]])
        c = dict(m.store.run("select * from convo where lane = 'SUBLANE'")[0])
        self.assertEqual((c["parent"], c["agent_type"], c["session"]), (p["id"], "zed", "sess"))
        d = dict(m.store.run("select * from convo where lane = 'MAINLANE'")[0])
        self.assertEqual((d["parent"], d["agent_type"], d["session"]), (0, "lead", "sess"))

    def test_sub_tool_request_reply_is_stored_before_it_ends(self):
        m = mem()
        lead(m, "other", "parent task")
        m.state.merge("main:sess", lane="other")
        layer = MemoryLayer(m)
        orig = exchange_bodies("x\n" * 40000)[1][0]
        rep = {"content": [{"type": "tool_use", "id": "toolu_2", "name": "Read", "input": {"path": "b.py"}}], "stop_reason": "tool_use"}
        for thread, lane in (("main", "MAINLANE"), ("sub", "SUBLANE")):
            layer.observe(layer_ctx(m, thread, lane, "zed" if thread == "sub" else ""), orig, rep)
            self.assertEqual(len(m.leaves(lane)), 1, thread)
            self.assertEqual(m.store.run("select mark from node where convo = (select id from convo where lane = ?) and kind = 'leaf'", (lane,))[0][0], "partial")

    def test_sub_without_a_stored_parent_conversation_stores_nothing(self):
        m = mem()
        layer = MemoryLayer(m)
        layer.observe(layer_ctx(m, "sub", "SUBLANE", "zed"), *exchange_bodies("o")[1])
        self.assertEqual(m.store.run("select count(*) from convo")[0][0], 0)

    def test_forks_and_other_threads_are_not_stored(self):
        m = mem()
        lead(m, "other", "parent task")
        m.state.merge("main:sess", lane="other")
        layer = MemoryLayer(m)
        for thread in ("fork", None):
            layer.observe(layer_ctx(m, thread, "F", "zed"), *exchange_bodies("o")[1])
        self.assertEqual(m.store.run("select count(*) from convo where lane = 'F'")[0][0], 0)

    def test_handback_reply_files_the_report_as_the_answer(self):
        m = mem()
        lead(m, "other", "parent task")
        m.state.merge("main:sess", lane="other")
        layer = MemoryLayer(m)
        orig = exchange_bodies("o")[1][0]
        rep = {"content": [{"type": "tool_use", "id": "t9", "name": "SubagentHandback", "input": {"message": "handed report wolverine"}}], "stop_reason": "tool_use"}
        layer.observe(layer_ctx(m, "sub", "SUBLANE", "zed"), orig, rep)
        self.assertTrue(m.search("wolverine", layers=m.readable("zed")))


class SetupAndConfig(unittest.TestCase):
    def agents_dir(self, names):
        d = tempfile.mkdtemp()
        (Path(d) / "agents").mkdir()
        for n in names:
            (Path(d) / "agents" / (n + ".md")).write_text("x")
        return d

    def cli(self, fn, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fn(list(args))
        return code, out.getvalue()

    def test_setup_creates_a_layer_per_agent_and_no_agents_json(self):
        d = self.agents_dir(["Zed-Setup", "q-7-setup", "my-judge-setup"])
        os.environ["CLAUDE_CONFIG_DIR"] = d
        try:
            code, out = self.cli(cli._setup)
        finally:
            del os.environ["CLAUDE_CONFIG_DIR"]
        self.assertEqual(code, 0)
        rows = {r["name"]: r for r in cli._memory_handle().layers()}
        for name in ("zed-setup", "q-7-setup", "my-judge-setup"):
            self.assertEqual((rows[name]["reads"], rows[name]["source"]), ("", "scan"))
        self.assertFalse((config.home() / "agents.json").exists())

    def test_setup_rerun_keeps_user_edits_and_adds_new_agents(self):
        d = self.agents_dir(["rerun-a"])
        os.environ["CLAUDE_CONFIG_DIR"] = d
        try:
            self.cli(cli._setup)
            self.cli(cli.COMMANDS["config"], "layer", "rerun-a", "reads", "rerun-b")
            (Path(d) / "agents" / "rerun-c.md").write_text("x")
            self.cli(cli._setup)
        finally:
            del os.environ["CLAUDE_CONFIG_DIR"]
        rows = {r["name"]: r for r in cli._memory_handle().layers()}
        self.assertEqual((rows["rerun-a"]["reads"], rows["rerun-a"]["source"]), ("rerun-b", "user"))
        self.assertEqual(rows["rerun-c"]["source"], "scan")

    def test_setup_finds_project_and_plugin_agents(self):
        d = tempfile.mkdtemp()
        plug = Path(d) / "plugins" / "cache" / "mkt" / "plug" / "1.0.0" / "agents"
        plug.mkdir(parents=True)
        (plug / "plug-agent.md").write_text("x")
        proj = Path(tempfile.mkdtemp())
        (proj / ".claude" / "agents").mkdir(parents=True)
        (proj / ".claude" / "agents" / "proj-agent.md").write_text("x")
        os.environ["CLAUDE_CONFIG_DIR"] = d
        try:
            self.assertEqual({"plug:plug-agent", "proj-agent"}, set(agents.scan(proj)))
        finally:
            del os.environ["CLAUDE_CONFIG_DIR"]

    def test_config_layer_sets_reads_and_layers_lists_them(self):
        code, out = self.cli(cli.COMMANDS["config"], "layer", "Cfg-Zed", "reads", "Q-7, lead")
        self.assertEqual(code, 0)
        self.assertIn("cfg-zed: reads q-7,lead", out)
        code, out = self.cli(cli.COMMANDS["layers"])
        self.assertIn("cfg-zed: reads q-7,lead (user)", out)
        self.cli(cli.COMMANDS["config"], "layer", "cfg-zed", "reads", "*")
        self.assertIn("cfg-zed: reads * (user)", self.cli(cli.COMMANDS["layers"])[1])
        self.cli(cli.COMMANDS["config"], "layer", "cfg-zed", "reads", "")
        self.assertIn("cfg-zed: reads itself only (user)", self.cli(cli.COMMANDS["layers"])[1])

    def test_layers_lists_lead_as_owner_reading_all(self):
        self.cli(cli.COMMANDS["config"], "layer", "cfg-y", "reads", "")
        out = self.cli(cli.COMMANDS["layers"])[1]
        self.assertIn("cfg-y: reads itself only (user)", out)
        out = self.cli(cli.COMMANDS["config"], "layer", "lead", "reads", "")[1]
        self.assertIn("lead: reads all (owner)", out)
        self.assertIn("lead: reads all (owner)", self.cli(cli.COMMANDS["layers"])[1])
        self.assertNotIn("lead: reads itself only", self.cli(cli.COMMANDS["layers"])[1])

    def test_config_layer_usage_error(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = cli.COMMANDS["config"](["layer", "zed"])
        self.assertEqual(code, 2)


class ReviewIsGone(unittest.TestCase):
    def test_tool_list_has_no_review(self):
        names = {t["name"] for t in mcp.TOOLS} | {t["name"] for t in mcp.listed(config.load())}
        self.assertNotIn("memory_review", names)
        self.assertFalse(any("review" in t["description"].lower() for t in mcp.TOOLS))

    def test_calling_it_is_an_unknown_tool(self):
        with self.assertRaises(KeyError):
            mcp.call(mem(), "memory_review", {"verdict": "PASS"}, os.getcwd())

    def test_search_results_carry_no_unreviewed_tag(self):
        m = mem()
        p = lead(m)
        sub(m, p, "zed", "tagged okapi work")
        text = run(m, "memory_search", {"query": "okapi", "project": "all"})
        self.assertIn("sub-agent of conversation", text)
        self.assertNotIn("unreviewed", text)

    def test_review_kind_is_gone(self):
        self.assertIn("Unknown kind", run(mem(), "memory_search", {"query": "x", "kind": "review"}))

    def test_memory_has_no_gate_or_review_hooks(self):
        m = mem()
        for name in ("gate", "role", "is_reviewer"):
            self.assertFalse(hasattr(m, name), name)
        self.assertFalse(hasattr(MemoryLayer, "_review"))

    def test_source_names_no_roles_or_review_state(self):
        banned = re.compile(r"inspector|builder|reviewer|ALMNC_ROLE|memory_review|unproven|unreviewed", re.I)
        hits = []
        for path in (ROOT / "src").rglob("*"):
            if path.suffix in (".py", ".md", ".json") and "__pycache__" not in path.parts:
                for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                    if banned.search(line):
                        hits.append(f"{path.relative_to(ROOT)}:{n}")
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
