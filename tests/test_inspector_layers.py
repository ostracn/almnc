import os, sys, tempfile, unittest, uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import config, proxy
from getalmnc.memory import Memory
from getalmnc.store import Store

OLD = """
create table attempt (id integer primary key, feature text not null, session text not null default '', lead integer not null default 0,
    project text not null default '', branch text not null default '', status text not null default 'open',
    strikes integer not null default 0, started real not null, updated real not null, agent_type text not null default '',
    told integer not null default 0, try integer not null default 0);
create table buildconvo (id integer primary key, lane text unique not null, session text not null default '', project text not null default '',
    title text not null default '', lead integer not null default 0, agent_type text not null default '',
    attempt integer not null, started real not null, updated real not null, turns integer not null default 0);
create table buildnode (id integer primary key autoincrement, convo integer not null, project text not null default '', seq integer not null,
    ts real not null, title text not null default '', text text not null default '', mark text not null default '');
create virtual table buildnode_fts using fts5(title, text, tokenize='porter unicode61');
create table builddetail (node integer primary key, text text not null, search text not null);
create table review (id integer primary key, attempt integer not null, verdict text not null, sha text not null default '',
    findings text not null default '', ts real not null, lessoned integer not null default 0);
create table reviewrun (id integer primary key, review integer not null, command text not null, exit integer not null, output text not null default '');
create table moved (old integer primary key, new integer not null);
"""


def msgs(text):
    return [{"role": "user", "content": text}]


def reply(text):
    return {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}


def v4_db():
    home = tempfile.mkdtemp()
    s = Store(Path(home) / "almnc.db")
    m = Memory(s)
    m.index("lead1", "s", "pp", msgs("lead question"), reply("ok"), finished=True)
    lead = m.convo_of("lead1")["id"]
    s.db.executescript(OLD)
    s.run("insert into attempt (id, feature, session, lead, project, started, updated, agent_type) values (1, 'f', 's', ?, 'pp', 1, 1, 'builder')", (lead,))
    s.run("insert into buildconvo (id, lane, session, project, title, lead, agent_type, attempt, started, updated, turns) "
          "values (1, 'sublane1', 's', 'pp', 'wombat work', ?, 'builder', 1, 1, 1, 1)", (lead,))
    s.run("insert into buildnode (convo, project, seq, ts, title, text) values (1, 'pp', 0, 1, 'wombat', 'pending wombat work')")
    s.run("insert or replace into meta values ('memory_version','4')")
    return home


class InspectorLayers(unittest.TestCase):
    def test_v5_drops_every_old_layer_table(self):
        home = v4_db()
        m = Memory(Store(Path(home) / "almnc.db"))
        names = {r[0] for r in m.store.run("select name from sqlite_master")}
        left = names & {"buildconvo", "buildnode", "buildnode_fts", "builddetail", "review", "reviewrun", "moved", "attempt"}
        self.assertEqual(left, set())

    def test_v5_moves_pending_build_work_into_main_tree(self):
        home = v4_db()
        m = Memory(Store(Path(home) / "almnc.db"))
        row = m.store.run("select parent, agent_type from convo where lane = 'sublane1'")
        self.assertTrue(row, "sub-agent work in the build layer was not migrated into convo")
        self.assertEqual(row[0]["agent_type"], "builder")
        self.assertEqual([r["name"] for r in m.layers()], ["builder", "lead"])
        self.assertEqual(m.store.run("select agent_type from convo where lane = 'lead1'")[0][0], "lead")

    def test_scrub_still_checkpoints_wal(self):
        _, m, store = proxy.build_layers(config.load())
        seen = []
        real = store.run
        store.run = lambda sql, *a, **k: (seen.append(sql), real(sql, *a, **k))[1]
        try:
            m._scrub()
        finally:
            del store.run
        self.assertIn("pragma wal_checkpoint(TRUNCATE)", seen)

    def test_reviewers_in_config_no_longer_skip_work(self):
        cfg = config.load()
        cfg["memory"]["reviewers"] = ["judge"]
        _, m, _ = proxy.build_layers(cfg)
        m.index("lead9", "s", "pp", msgs("lead question"), reply("ok"), finished=True)
        n = m.index("judge9", "s", "pp", msgs("judge work"), reply("ok"), finished=True, parent=m.convo_of("lead9")["id"], agent_type="judge")
        self.assertGreater(n, 0)


if __name__ == "__main__":
    unittest.main()
