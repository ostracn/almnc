import os, sys, tempfile, unittest, uuid
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import config, mcp, proxy


def msgs(text):
    return [{"role": "user", "content": text}]


def reply(text):
    return {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}


class Regress(unittest.TestCase):
    def setUp(self):
        _, self.m, self.store = proxy.build_layers(config.load())
        self.proj = "p-" + uuid.uuid4().hex[:6]
        self.lead = "lead-" + uuid.uuid4().hex
        self.m.index(self.lead, "s1", self.proj, msgs("lead zebra question"), reply("lead answer zebra"), finished=True)
        self.row = self.m.convo_of(self.lead)

    def row_of(self, lane):
        r = self.store.run("select * from convo where lane = ?", (lane,))
        return dict(r[0]) if r else None

    def sub(self, name, text):
        lane = f"sub-{name}-" + uuid.uuid4().hex
        n = self.m.index(lane, "s1", self.proj, msgs(text), reply(text + " done"), finished=True,
                         parent=self.row["id"], agent_type=name)
        return lane, n

    def test_subagent_rows_are_pending_children(self):
        lane, n = self.sub("builder", "build quokka feature")
        self.assertGreater(n, 0)
        c = self.row_of(lane)
        self.assertEqual((c["parent"], c["agent_type"], c["review"]), (self.row["id"], "builder", "pending"))

    def test_reviewer_work_is_not_stored(self):
        lane, n = self.sub("inspector", "inspect quokka")
        self.assertEqual(n, 0)
        self.assertIsNone(self.row_of(lane))

    def test_pass_signs_off_and_fail_does_not(self):
        lane, _ = self.sub("builder", "build narwhal")
        ctx = SimpleNamespace(lane=self.lead)
        ml = proxy.build_layers(config.load())[0][3]
        rep = lambda v: {"content": [{"type": "tool_use", "name": "mcp__almnc__memory_review", "input": {"verdict": v}}]}
        ml._review(ctx, {}, rep("FAIL: broken"))
        c = self.row_of(lane)
        self.assertEqual(c["review"], "pending")
        ml._review(ctx, {}, rep("PASS all good"))
        self.assertEqual(self.row_of(lane)["review"], "reviewed")

    def test_forgetting_lead_removes_children(self):
        lane, _ = self.sub("builder", "build okapi")
        self.m.forget(convo_id=self.row["id"], force=True)
        self.assertIsNone(self.row_of(lane))
        self.assertIsNone(self.m.convo_of(self.lead))
        self.assertEqual(self.store.run("select count(*) n from node where convo = ?", (self.row["id"],))[0]["n"], 0)

    def test_reviewer_search_skips_subagent_work(self):
        self.sub("builder", "build platypus widget")
        os.environ["ALMNC_ROLE"] = "reviewer"
        try:
            hits = self.m.search("platypus", project=self.proj, roots=True)
        finally:
            del os.environ["ALMNC_ROLE"]
        self.assertEqual(hits, [])

    def test_no_layer_tools_listed(self):
        names = {t["name"] for t in mcp.listed(config.load())}
        self.assertFalse({"layer_define", "record_write", "record_promote", "scope_register"} & names)

    def test_role_env_and_names(self):
        os.environ["ALMNC_ROLE"] = "builder"
        try:
            self.assertEqual(self.m.role(None), "builder")
        finally:
            del os.environ["ALMNC_ROLE"]
        self.assertEqual(self.m.role("Code-Reviewer"), "reviewer")


class Migration(unittest.TestCase):
    def test_old_tables_with_data_are_dropped_and_tree_kept(self):
        home = tempfile.mkdtemp()
        from getalmnc.store import Store
        from getalmnc.memory import Memory
        s = Store(Path(home) / "almnc.db")
        m = Memory(s)
        m.index("l1", "s", "pp", msgs("keep me aardvark"), reply("ok"), finished=True)
        s.run("create table records (id integer)"); s.run("insert into records values (1)")
        s.run("create table layers (name text)")
        s.run("insert or replace into meta values ('memory_version','4')")
        m2 = Memory(Store(Path(home) / "almnc.db"))
        names = {r[0] for r in m2.store.run("select name from sqlite_master")}
        self.assertFalse(names & {"records", "layers"})
        self.assertIsNotNone(m2.convo_of("l1"))


if __name__ == "__main__":
    unittest.main()
