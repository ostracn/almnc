import inspect, json, os, re, sqlite3, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import config, mcp, proxy
from getalmnc.memory import SHOWN_STATUS, Memory, MemoryLayer
from getalmnc.pipeline import Pipeline
from getalmnc.store import Store
from getalmnc.worker import Worker, identity

ROOT = Path(__file__).parent.parent
SRC = ROOT / "src" / "getalmnc"

BUILD = """
create table if not exists attempt (
    id integer primary key, feature text not null, session text not null default '', lead integer not null default 0,
    project text not null default '', branch text not null default '', status text not null default 'open',
    strikes integer not null default 0, started real not null, updated real not null, agent_type text not null default '',
    told integer not null default 0, try integer not null default 0);
create table if not exists identity (
    session text primary key, lead text not null default '', feature text not null default '',
    try integer not null default 0, role text not null default '', ts real not null);
create table if not exists buildconvo (
    id integer primary key, lane text unique not null, session text not null default '', project text not null default '',
    title text not null default '', lead integer not null default 0, agent_type text not null default '',
    attempt integer not null, started real not null, updated real not null, turns integer not null default 0);
create table if not exists buildnode (
    id integer primary key autoincrement, convo integer not null, project text not null default '', seq integer not null,
    ts real not null, title text not null default '', text text not null default '', mark text not null default '');
create virtual table if not exists buildnode_fts using fts5(title, text, tokenize='porter unicode61');
create table if not exists builddetail (node integer primary key, text text not null, search text not null);
create table if not exists buildedit (id integer primary key, attempt integer not null, node integer not null default 0, path text not null,
    tool text not null default '', ts real not null, lead integer not null default 0);
create table if not exists workedit (id integer primary key, attempt integer not null, convo integer not null default 0,
    node integer not null default 0, path text not null, tool text not null default '', ts real not null);
create table if not exists review (id integer primary key, attempt integer not null, verdict text not null, sha text not null default '',
    findings text not null default '', ts real not null, lessoned integer not null default 0);
create table if not exists reviewrun (id integer primary key, review integer not null, command text not null, exit integer not null,
    output text not null default '');
create table if not exists moved (old integer primary key, new integer not null);
"""
LEGACY = {"attempt", "identity", "buildconvo", "buildnode", "buildnode_fts", "builddetail", "buildedit", "workedit", "review", "reviewrun", "moved"}
EARLIER_V5_DROPPED = ("identity", "attempt", "buildedit", "workedit")
AGENTS = (("S0", "Builder", "builder"), ("S1", "", "agent"), ("S2", "lead", "agent"))


def reply(text):
    return {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}


def legacy_db(version):
    d = tempfile.mkdtemp()
    s = Store(Path(d) / "almnc.db")
    m = Memory(s)
    m.index("L", "s1", "pp", [{"role": "user", "content": "lead zebra question"}], reply("lead answer"), finished=True)
    lead = m.convo_of("L")["id"]
    s.db.executescript(BUILD)
    want = {}
    for i, (lane, header, _) in enumerate(AGENTS):
        s.run("insert into attempt (id, feature, lead, project, started, updated, agent_type) values (?, 'f', ?, 'pp', 1, 1, ?)", (i + 1, lead, header))
        s.run("insert into buildconvo (lane, session, project, title, lead, agent_type, attempt, started, updated, turns) "
              "values (?, 's1', 'pp', 'port the kiwi parser', ?, ?, ?, 1, 1, 2)", (lane, lead, header, i + 1))
        bc = s.run("select id from buildconvo where lane = ?", (lane,))[0][0]
        want[lane] = []
        for seq in range(2):
            text = f"User: port kiwi {lane} part {seq}\nAssistant: done"
            detail = f"User: port kiwi {lane} part {seq}\n[result] FAILED test_kiwi_{lane.lower()}_{seq} expected 3\nAssistant: done"
            node = s.db.execute("insert into buildnode (convo, project, seq, ts, title, text, mark) values (?, 'pp', ?, ?, ?, ?, ?)",
                                (bc, seq, 10 + seq, f"port kiwi {lane} {seq}", text, f"mark{lane}{seq}")).lastrowid
            s.run("insert into buildnode_fts (rowid, title, text) values (?, ?, ?)", (node, f"port kiwi {lane} {seq}", text))
            s.run("insert into builddetail (node, text, search) values (?, ?, ?)", (node, detail, detail))
            want[lane].append(detail)
        m.save_raw(lane, f"toolu_{lane}", f"kiwi raw output {lane}")
    s.run("insert into review (attempt, verdict, ts) values (1, 'FAIL', 1)")
    s.run("insert into moved (old, new) values (5, 1000000001)")
    if version != "4":
        for table in EARLIER_V5_DROPPED:
            s.run(f"drop table if exists {table}")
    s.run("insert or replace into meta values ('memory_version', ?)", (version,))
    s.close()
    m.state.close()
    return d, want


class FailOnNthNodeInsert:
    def __init__(self, db, nth):
        self.db, self.left = db, nth

    def execute(self, sql, *args):
        if sql.lstrip().lower().startswith("insert into node "):
            self.left -= 1
            if self.left == 0:
                raise sqlite3.OperationalError("disk I/O error")
        return self.db.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self.db, name)

    def __enter__(self):
        return self.db.__enter__()

    def __exit__(self, *exc):
        return self.db.__exit__(*exc)


class BuildLayerWorkMovesWhateverTheVersion(unittest.TestCase):
    def assert_moved(self, d, want):
        m = Memory(Store(Path(d) / "almnc.db"))
        try:
            left = LEGACY & {r[0] for r in m.store.run("select name from sqlite_master where type in ('table', 'view')")}
            self.assertEqual(left, set(), "old build and review tables are left in the store")
            lead = m.convo_of("L")["id"]
            for lane, _, layer in AGENTS:
                with self.subTest(lane=lane):
                    row = m.store.run("select parent, agent_type from convo where lane = ?", (lane,))
                    self.assertTrue(row, f"sub-agent work of {lane} was not moved into the main tree")
                    self.assertEqual((row[0]["parent"], row[0]["agent_type"]), (lead, layer))
                    leaves = m.leaves(lane)
                    self.assertEqual(len(leaves), len(want[lane]), f"exchanges of {lane} were lost")
                    self.assertEqual([m.detail(leaves[seq]) for seq in sorted(leaves)], want[lane])
                    hits = m.search(f"test_kiwi_{lane.lower()}_1 expected", project="pp", layers=m.readable(layer))
                    self.assertIn(leaves[1], [h["id"] for h in hits])
                    self.assertEqual(m.raw(f"toolu_{lane}", m.readable(layer)), f"kiwi raw output {lane}")
            self.assertEqual({r["name"] for r in m.layers()} - {"lead"}, {layer for _, _, layer in AGENTS})
        finally:
            m.close()

    def test_every_store_version_that_still_holds_build_tables_moves_them(self):
        for version in ("4", "5", "6"):
            with self.subTest(version=version):
                self.assert_moved(*legacy_db(version))

    def test_a_failure_part_way_loses_nothing_on_the_next_start(self):
        for nth in (2, 3, 4):
            with self.subTest(failing_insert=nth):
                d, want = legacy_db("4")
                s = Store(Path(d) / "almnc.db")
                s.db = FailOnNthNodeInsert(s.db, nth)
                with self.assertRaises(sqlite3.OperationalError):
                    Memory(s)
                s.db = s.db.db
                s.close()
                self.assert_moved(d, want)


def layer_ctx(m, thread, lane, agent=""):
    return SimpleNamespace(cfg=config.load(), thread=thread, lane=lane, session="sess", project="pp", agent_type=agent,
                           state=m.state, stats={}, proxy=SimpleNamespace(log=SimpleNamespace(write=lambda r: None)))


class SubAgentWorkIsNeverOpen(unittest.TestCase):
    def test_no_write_path_leaves_a_sub_agent_exchange_open(self):
        m = Memory(Store(Path(tempfile.mkdtemp()) / "almnc.db"))
        m.index("other", "sess", "pp", [{"role": "user", "content": "parent task"}], reply("ok"), finished=True)
        m.state.merge("main:sess", lane="other")
        layer = MemoryLayer(m)
        tools = [{"name": "Read", "input_schema": {"type": "object"}}]
        first = [{"role": "user", "content": "what is still to do in the yak parser?"}]
        call = {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_1", "name": "Read", "input": {"path": "a.py"}}]}
        result = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "yak line\n" * 6000}]}
        second = {"role": "user", "content": "and is anything left open? please continue"}
        ctx = layer_ctx(m, "sub", "SUBLANE", "zed")
        layer.observe(ctx, {"tools": tools, "messages": first}, {"content": call["content"], "stop_reason": "tool_use"})
        layer.observe(ctx, {"tools": tools, "messages": first + [call, result]}, reply("TODO: still open, what next?"))
        convo = m.store.run("select id from convo where lane = 'SUBLANE'")[0]["id"]
        follow = first + [call, result, {"role": "assistant", "content": reply("TODO: still open, what next?")["content"]}, second, call, result]
        layer.observe(ctx, {"tools": tools, "messages": follow}, {"content": call["content"], "stop_reason": "tool_use"})

        def shown():
            return {r["seq"]: r["s"] for r in m.store.run(
                f"select n.seq, {SHOWN_STATUS} s from node n where n.convo = ? and n.kind = 'leaf'", (convo,))}
        self.assertEqual(sorted(shown()), [0, 1], "the running exchange must be kept as a partial record")
        for step in ("while it runs", "after model summaries"):
            with self.subTest(step=step):
                now = shown()
                self.assertNotIn("open", now.values(), now)
                self.assertNotIn("decision", now.values(), now)
                self.assertIn("Open work: none recorded.", mcp.call(m, "memory_handover", {"conversation": convo}, os.getcwd(), "zed"))
            for node in m.leaves("SUBLANE").values():
                m.set_summary(node, "t", "still open work", status="open")


BODY = json.dumps({"model": "claude-sonnet-4-5", "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}]})
SURROGATE = json.loads('"\\ud800"')


class WorkerIdentityStaysSanitised(unittest.TestCase):
    def test_identity_keeps_only_well_formed_fields(self):
        for raw in (None, "s", 5, [], {}, {"role": "x"}, {"session": 5}, {"session": ""}, {"session": SURROGATE}, {"session": None}):
            with self.subTest(raw=repr(raw)):
                self.assertIsNone(identity(raw))
        self.assertEqual(identity({"session": "s", "attempt": "2", "feature": 5}), {"session": "s"})
        self.assertEqual(identity({"session": "s", "feature": SURROGATE, "lead": "", "worktree": "C:/w"}), {"session": "s"})
        self.assertEqual(identity({"session": "s", "role": "r" * 500})["role"], "r" * 200)
        for attempt, kept in ((1, True), (999_999_999, True), (0, False), (-1, False), (True, False), (10 ** 20, False), (2.0, False)):
            with self.subTest(attempt=attempt):
                self.assertEqual("attempt" in identity({"session": "s", "attempt": attempt}), kept)

    def test_a_rewrite_with_any_identity_sends_the_same_bytes_and_logs(self):
        home = tempfile.mkdtemp()
        old = os.environ.get("ALMNC_HOME")
        os.environ["ALMNC_HOME"] = home
        try:
            cfg = config.load()
            layers, memory, store = proxy.build_layers(cfg)
            pipe = Pipeline(cfg, state=memory.state, memory_store=store, layers=layers)
            worker = Worker(pipe)
            head = {"x-claude-code-session-id": "s"}
            plain = worker.handle({"call": "rewrite", "request_id": "plain", "headers": head, "body": BODY})
            self.assertNotIn("identity", worker.open["plain"][0].stats)
            shapes = ({"session": "s", "role": "worker", "feature": "f", "attempt": 1, "config_home": "C:/h"},
                      {"session": "s", "role": "worker", "feature": SURROGATE}, {"session": 5, "role": "worker"},
                      {"session": "s", "attempt": 10 ** 20}, {"session": SURROGATE}, "not a dict")
            for i, raw in enumerate(shapes):
                with self.subTest(identity=repr(raw)):
                    rid = f"r{i}"
                    out = worker.handle({"call": "rewrite", "request_id": rid, "headers": head, "body": BODY, "identity": raw})
                    self.assertEqual((out.get("ok"), out.get("body")), (True, plain["body"]), out)
                    stats = worker.open[rid][0].stats
                    self.assertEqual(stats.get("identity"), identity(raw))
                    done = worker.handle({"call": "observe", "request_id": rid, "status": 200,
                                          "reply_body": json.dumps({"type": "message", "role": "assistant", "content": [{"type": "text", "text": "ok"}],
                                                                    "stop_reason": "end_turn", "usage": {"input_tokens": 1, "output_tokens": 1}})})
                    self.assertTrue(done.get("ok"))
            pipe.drain()
            log = Path(home) / "logs" / "requests.jsonl"
            records = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual([r for r in records if r.get("kind") == "error"], [])
            store.close()
        finally:
            if old is None:
                os.environ.pop("ALMNC_HOME", None)
            else:
                os.environ["ALMNC_HOME"] = old


def unreleased():
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    head, _, rest = text.partition("\n## Unreleased\n")
    notes, _, released = rest.partition("\n## ")
    return notes, released


class ChangelogMatchesTheCode(unittest.TestCase):
    def shipped(self):
        _, released = unreleased()
        docs = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "docs").rglob("*.md") if "0005" not in p.name)
        return released + (ROOT / "README.md").read_text(encoding="utf-8") + docs

    def test_every_removed_setting_and_dropped_file_once_shipped(self):
        notes, _ = unreleased()
        shipped = self.shipped()
        named = set()
        for bullet in re.split(r"\n(?=- )", notes):
            if bullet.startswith("- Removed"):
                named |= {t for t in re.findall(r"`([a-z_]+\.[a-z_]+)`", bullet)}
        named |= set(re.findall(r"no longer (?:writes|reads|keeps) `?([\w.]*\w)", notes))
        self.assertTrue(named)
        for name in sorted(named):
            with self.subTest(name=name):
                self.assertIn(name, shipped, f"the Unreleased notes say {name} was removed or dropped, but no release or doc ever had it")

    def test_lessons_claims_agree_with_the_code(self):
        notes, _ = unreleased()
        readers = [p.name for p in SRC.glob("*.py") if p.name != "migrate.py" and re.search(r"lesson", p.read_text(encoding="utf-8"))]
        if re.search(r"lessons?[^.]*still added|stored ones are still added", notes, re.I):
            self.assertTrue(readers, "the Unreleased notes say stored lessons are still added to sub-agents, but no module reads them")


class NoUnusedMemorySettings(unittest.TestCase):
    def test_every_memory_constructor_argument_is_used(self):
        package = "\n".join(p.read_text(encoding="utf-8") for p in SRC.glob("*.py"))
        own = inspect.getsource(Memory)
        for name in list(inspect.signature(Memory.__init__).parameters)[1:]:
            with self.subTest(argument=name):
                uses = re.findall(rf"\bself\.{name}\b(?!\s*=[^=])", own) + re.findall(rf"\bmemory\.{name}\b", package)
                self.assertTrue(uses, f"Memory takes {name} and keeps it as self.{name}, but nothing reads it")


if __name__ == "__main__":
    unittest.main()
