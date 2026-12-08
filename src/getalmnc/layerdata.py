"""Layers as data (see the memtree spec): a layer is a row in `layers`, a record is a row in `records`.

Build, review and work records live here. This module is additive: nothing calls it until layers.py is ported.
"""

import json
import os
import re
import time

SCHEMA = """
create table if not exists layers (
    name text primary key, version integer not null default 1, write_rule text not null default '',
    evidence text not null default '[]', promotes_to text not null default '', readable_by text not null default '"*"',
    writable_by text not null default '[]', created_at real not null
);
create table if not exists roles (
    name text primary key, agent_types text not null default '[]', note text not null default '', created_at real not null
);
create table if not exists records (
    id integer primary key, layer text not null references layers(name), role text not null default '',
    session text not null default '', lead_session text not null default '', feature text not null default '',
    attempt integer not null default 0, project text not null default '', worktree text not null default '',
    config_home text not null default '', request_id text not null default '', title text not null default '',
    agent_name text not null default '', body text not null default '', payload text not null default '{}', status text not null default 'open',
    strikes integer not null default 0, promoted_from integer not null default 0, created_at real not null,
    updated_at real not null
);
create unique index if not exists records_request on records (layer, request_id) where request_id != '';
create index if not exists records_scope on records (layer, project, feature, attempt);
create index if not exists records_role on records (layer, role);
create index if not exists records_status on records (layer, status);
create index if not exists records_kind on records (layer, json_extract(payload, '$.kind'), attempt);
create index if not exists records_lane on records (layer, json_extract(payload, '$.lane'), json_extract(payload, '$.seq'));
create virtual table if not exists records_fts using fts5(title, body, tokenize='porter unicode61');
create view if not exists attempts as select id rid, attempt id, feature, session, project, status, strikes, created_at started,
    updated_at updated, json_extract(payload, '$.lead') lead, json_extract(payload, '$.agent_type') agent_type,
    json_extract(payload, '$.told') told, json_extract(payload, '$.try') try, json_extract(payload, '$.branch') branch
    from records where layer = 'build' and json_extract(payload, '$.kind') = 'attempt';
create view if not exists reviews as select id, attempt, json_extract(payload, '$.verdict') verdict, json_extract(payload, '$.sha') sha,
    body findings, created_at ts, json_extract(payload, '$.lessoned') lessoned, payload from records where layer = 'review';
create view if not exists buildnodes as select id, attempt, json_extract(payload, '$.lane') lane, json_extract(payload, '$.seq') seq,
    project, title, body text, json_extract(payload, '$.mark') mark, session, json_extract(payload, '$.lead') lead, created_at ts, payload
    from records where layer = 'build' and json_extract(payload, '$.kind') = 'exchange';
create view if not exists buildedits as select id, attempt, json_extract(payload, '$.node') node, json_extract(payload, '$.path') path,
    json_extract(payload, '$.tool') tool, created_at ts, json_extract(payload, '$.lead') lead
    from records where layer = 'build' and json_extract(payload, '$.kind') = 'edit';
create view if not exists workedits as select id, attempt, json_extract(payload, '$.convo') convo, json_extract(payload, '$.node') node,
    json_extract(payload, '$.path') path, json_extract(payload, '$.tool') tool, created_at ts
    from records where layer = 'work' and json_extract(payload, '$.kind') = 'edit';
"""
VERSION = 1
BUILD_BASE = 1_000_000_000  # record ids start here, so one integer names one row in the memory layer or in records
NAME = re.compile(r"^[a-z_]{1,32}$")
BODY_LIMIT = 30000
# No layer is built in: almux defines them (layer_define), so the memtree is only a store. DEFAULT_LAYERS is the set almux sends;
# it lives here only so tests and the docs name one definition.
DEFAULT_LAYERS = (
    {"name": "build", "write_rule": "non-reviewer exchange with an identified parent, or a lead edit", "evidence": [],
     "promotes_to": "work", "readable_by": ["lead", "builder"], "writable_by": ["lead", "builder"]},
    {"name": "review", "write_rule": "reviewer verdict with evidence, or a lead note",
     "evidence": ["verdict", "sha", "runs", "commits", "tests_added"], "promotes_to": "", "readable_by": "*",
     "writable_by": ["reviewer", "lead"]},
    {"name": "work", "write_rule": "promotion only", "evidence": [], "promotes_to": "", "readable_by": "*",
     "writable_by": []},
)


class LayerError(ValueError):
    pass


def setup(store):
    with store.lock:
        store.db.executescript(SCHEMA)
        store.run("insert or ignore into meta (key, value) values ('layers_version', ?)", (str(VERSION),))
        cols = {r["name"] for r in store.run("pragma table_info(records)")}
        if "agent_name" not in cols:
            store.run("alter table records add column agent_name text not null default ''")


def have(store, *names) -> bool:
    """Whether every named layer is defined. Without them the worker records nothing for that layer."""
    return all(store.run("select 1 from layers where name = ?", (n,)) for n in names)


def define_defaults(store):
    for layer in DEFAULT_LAYERS:
        define(store, **layer)


def _name(value, what="name"):
    if not isinstance(value, str) or not NAME.match(value):
        raise LayerError(f"bad {what}: {value!r}")
    return value


def _roles(value):
    if value == "*":
        return "*"
    if not isinstance(value, (list, tuple)):
        raise LayerError("roles must be a list or '*'")
    return [_name(r, "role") for r in value]


def define(store, name, write_rule="", evidence=(), promotes_to="", readable_by="*", writable_by=(), version=1):
    """Add a layer, or raise when it exists with other settings. Same settings again is a no-op."""
    _name(name)
    if promotes_to:
        _name(promotes_to, "promotes_to")
    row = dict(name=name, version=int(version), write_rule=str(write_rule)[:500],
               evidence=json.dumps([_name(e, "evidence") for e in evidence]), promotes_to=promotes_to,
               readable_by=json.dumps(_roles(readable_by)), writable_by=json.dumps(_roles(writable_by)))
    with store.lock:
        old = store.run("select * from layers where name = ?", (name,))
        if old:
            if all(old[0][k] == v for k, v in row.items()):
                return name
            raise LayerError(f"layer {name} exists with other settings")
        store.run("insert into layers (name, version, write_rule, evidence, promotes_to, readable_by, writable_by, created_at) "
                  "values (:name,:version,:write_rule,:evidence,:promotes_to,:readable_by,:writable_by,:t)",
                  {**row, "t": time.time()})
    return name


def get(store, name):
    rows = store.run("select * from layers where name = ?", (name,))
    if not rows:
        raise LayerError(f"no layer {name}")
    d = dict(rows[0])
    for k in ("evidence", "readable_by", "writable_by"):
        d[k] = json.loads(d[k])
    return d


def listing(store):
    return [get(store, r["name"]) for r in store.run("select name from layers order by name")]


def can_read(layer, role) -> bool:
    return layer["readable_by"] == "*" or role in layer["readable_by"]


def can_write(layer, role) -> bool:
    return layer["writable_by"] == "*" or role in layer["writable_by"]


import contextlib


@contextlib.contextmanager
def txn(store):
    """A write transaction that also excludes other processes. Joins one already open."""
    with store.lock:
        if store.db.in_transaction:
            yield
            return
        store.run("begin immediate")
        try:
            yield
        except BaseException:
            store.run("rollback")
            raise
        store.run("commit")


def write(store, role, layer, *, session="", lead_session="", feature="", attempt=0, project="", worktree="",
          config_home="", agent_name="", request_id="", title="", body="", payload=None, status="open", promoted_from=0, system=False,
          strikes=0, index=True):
    """Insert a record and return its id. Same (layer, request_id) returns the id already stored."""
    spec = get(store, layer)
    if not system and not can_write(spec, role):
        raise LayerError(f"role {role!r} cannot write layer {layer}")
    payload = dict(payload or {})
    missing = [e for e in spec["evidence"] if e not in payload]
    if missing:
        raise LayerError(f"layer {layer} needs evidence: {', '.join(missing)}")
    if (spec["evidence"] or spec["name"] in ("build", "work")) and attempt < 1 and not system:
        raise LayerError(f"layer {layer} needs an attempt")
    if "runs" in payload and not isinstance(payload["runs"], list):
        raise LayerError("runs must be a list")
    if isinstance(payload.get("runs"), list):  # invariant 8: run output is capped here, whatever the caller
        payload["runs"] = [dict(r, output=str(r["output"])[-4000:]) if isinstance(r, dict) and "output" in r else r
                           for r in payload["runs"]]
    now = time.time()
    with txn(store):
        if request_id:
            hit = store.run("select id from records where layer = ? and request_id = ?", (layer, request_id))
            if hit:
                return hit[0]["id"]
        rid = max(BUILD_BASE, store.run("select coalesce(max(id), 0) n from records")[0]["n"]) + 1
        store.db.execute(
            "insert into records (id, layer, role, session, lead_session, feature, attempt, project, worktree, config_home, "
            "agent_name, request_id, title, body, payload, status, strikes, promoted_from, created_at, updated_at) "
            "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rid, layer, role, session, lead_session, feature, attempt, project, worktree, config_home, agent_name[:80], request_id,
             title[:300], body[:BODY_LIMIT], json.dumps(payload), status, strikes, promoted_from, now, now))
        if index:
            store.run("insert into records_fts (rowid, title, body) values (?,?,?)", (rid, title[:300], body[:BODY_LIMIT]))
    return rid


def read(store, role, record_id):
    """The record, or None when it is missing or the role may not read its layer. A promoted record's old id resolves."""
    rows = store.run("select * from records where id = ?", (record_id,))
    if not rows:
        return None
    layer = get(store, rows[0]["layer"])
    if layer["promotes_to"]:
        new = store.run("select id from records where layer = ? and promoted_from = ? order by id desc limit 1",
                        (layer["promotes_to"], record_id))
        if new:
            return read(store, role, new[0]["id"]) or (dict(rows[0]) if can_read(layer, role) else None)
    return dict(rows[0]) if can_read(layer, role) else None


def search(store, role, query, layer=None, project=None, limit=6):
    if layer:
        _name(layer, "layer")
    words = re.findall(r"[A-Za-z0-9_]{2,}", query or "")
    if not words:
        return []
    match = " OR ".join('"' + w + '"' for w in words[:24])
    sql = ("select r.* from records_fts f join records r on r.id = f.rowid where records_fts match ?")
    args = [match]
    if layer:
        sql, args = sql + " and r.layer = ?", args + [_name(layer, "layer")]
    if project:
        sql, args = sql + " and r.project = ?", args + [project]
    ok = [x["name"] for x in listing(store) if can_read(x, role)]
    if not ok:
        return []
    sql += " and r.layer in (" + ",".join("?" * len(ok)) + ")"
    return [dict(r) for r in store.run(sql + " order by rank limit ?", args + ok + [limit])]


def promote(store, record_id) -> int:
    """Copy a record into the layer it promotes to, once. Returns the new id; a retry returns the same id."""
    with store.lock:
        store.run("begin immediate")
        try:
            src = store.run("select * from records where id = ?", (record_id,))
            if not src:
                raise LayerError("no such record")
            src = dict(src[0])
            target = get(store, src["layer"])["promotes_to"]
            if not target:
                raise LayerError(f"layer {src['layer']} promotes nowhere")
            done = store.run("select id from records where layer = ? and promoted_from = ?", (target, record_id))
            if done:
                store.run("commit")
                return done[0]["id"]
            keep = {k: src[k] for k in ("session", "lead_session", "feature", "attempt", "project", "worktree",
                                        "config_home", "title", "body")}
            new = write(store, src["role"], target, **keep, payload=json.loads(src["payload"]), status="done",
                        promoted_from=record_id, system=True)
            store.run("update records set status = 'passed', updated_at = ? where id = ?", (time.time(), record_id))
            store.run("commit")
            return new
        except BaseException:
            store.run("rollback")
            raise


# ---- migration from the 0.3 tables ----------------------------------------------------------------------------

OLD_TABLES = ("buildconvo", "buildnode_fts", "builddetail", "buildnode", "buildedit", "workedit", "reviewrun", "review",
              "attempt", "moved")


def _has(store, table) -> bool:
    return bool(store.run("select 1 from sqlite_master where name = ? and type in ('table')", (table,)))


def backup(store):
    import sqlite3
    dest = str(store.path) + ".pre-0.4.0"
    if os.path.exists(dest):
        return dest
    out = sqlite3.connect(dest)
    try:
        store.db.backup(out)
    finally:
        out.close()
    return dest


def migrate_old(store) -> dict:
    """Copy the 0.3 attempt, build, review and work tables into records, check the counts, drop the old tables.
    One transaction: a failed check leaves the old tables and the database as they were. Returns the counts."""
    setup(store)
    if not _has(store, "attempt"):  # old tables that reappear (a 0.3 run after a downgrade) are migrated again
        return {}
    define_defaults(store)  # an old database carries data for these three layers
    backup(store)
    q = lambda sql, a=(): [dict(r) for r in store.run(sql, a)]
    with store.lock:
        store.run("begin immediate")
        try:
            def counts():
                return {
                    "attempt": q("select count(*) n from records where layer='build' and json_extract(payload,'$.kind')='attempt'")[0]["n"],
                    "exchange": q("select count(*) n from records where layer='build' and json_extract(payload,'$.kind')='exchange'")[0]["n"],
                    "build_edit": q("select count(*) n from records where layer='build' and json_extract(payload,'$.kind')='edit'")[0]["n"],
                    "work_edit": q("select count(*) n from records where layer='work' and json_extract(payload,'$.kind')='edit'")[0]["n"],
                    "review": q("select count(*) n from records where layer='review'")[0]["n"],
                    "run": sum(len(json.loads(r["payload"])["runs"]) for r in q("select payload from records where layer='review'")),
                    "ref": q("select count(*) n from records where layer='work' and json_extract(payload,'$.kind')='ref'")[0]["n"],
                    }
            before = counts()
            top = [max(BUILD_BASE, q("select coalesce(max(id), 0) n from records")[0]["n"])]
            def fresh():
                top[0] += 1
                return top[0]
            used = {r["id"] for r in q("select id from records")}
            nmap = {}
            for n in q("select id from buildnode order by id"):
                nmap[n["id"]] = n["id"] if n["id"] not in used else fresh()
            taken = {r["attempt"] for r in q("select attempt from records where layer = 'build'")}
            amap = {}
            for a in q("select id from attempt order by id"):
                amap[a["id"]] = a["id"] if a["id"] not in taken else max(taken | set(amap.values())) + 1
            want = {"attempt": 0, "exchange": 0, "build_edit": 0, "work_edit": 0, "review": 0, "run": 0, "ref": 0}
            feature = {a["id"]: a for a in q("select * from attempt")}
            convos = {c["id"]: c for c in q("select * from buildconvo")} if _has(store, "buildconvo") else {}
            ins = ("insert into records (id, layer, role, session, lead_session, feature, attempt, project, title, body, payload, "
                   "status, strikes, promoted_from, created_at, updated_at) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)")
            for n in q("select * from buildnode order by id"):
                c = convos.get(n["convo"], {})
                a = feature.get(c.get("attempt"), {})
                det = q("select text, search from builddetail where node = ?", (n["id"],))
                pay = {"kind": "exchange", "lane": c.get("lane", ""), "seq": n["seq"], "mark": n["mark"], "convo": n["convo"],
                       "lead": c.get("lead", 0), "agent_type": c.get("agent_type", ""), "ctitle": c.get("title", ""),
                       "detail": det[0]["text"] if det else n["text"], "search": det[0]["search"] if det else n["text"]}
                store.db.execute(ins, (nmap[n["id"]], "build", "builder", c.get("session", ""), c.get("session", ""), a.get("feature", ""),
                                       amap.get(c.get("attempt"), c.get("attempt", 0)), n["project"], n["title"], n["text"], json.dumps(pay), "open", 0, 0,
                                       n["ts"], n["ts"]))
                store.run("insert into records_fts (rowid, title, body) values (?,?,?)", (nmap[n["id"]], n["title"], n["text"]))
                want["exchange"] += 1
            for a in feature.values():
                pay = {"kind": "attempt", "branch": a["branch"], "agent_type": a["agent_type"], "told": a["told"], "try": a["try"],
                       "lead": a["lead"]}
                store.db.execute(ins.replace("(id, ", "(", 1).replace("values (?,", "values (", 1),
                                 ("build", "lead", a["session"], a["session"], a["feature"], amap[a["id"]], a["project"], a["feature"][:300],
                                  "", json.dumps(pay), a["status"], a["strikes"], 0, a["started"], a["updated"]))
                want["attempt"] += 1
            for tbl, layer, key in (("buildedit", "build", "build_edit"), ("workedit", "work", "work_edit")):
                for e in q(f"select * from {tbl}"):
                    pay = {"kind": "edit", "path": e["path"], "tool": e["tool"], "node": nmap.get(e["node"], e["node"])}
                    pay.update({"lead": e.get("lead", 0)} if tbl == "buildedit" else {"convo": e["convo"]})
                    store.db.execute(ins.replace("(id, ", "(", 1).replace("values (?,", "values (", 1),
                                     (layer, "builder", "", "", "", amap.get(e["attempt"], e["attempt"]), "", e["path"][:300], "", json.dumps(pay),
                                      "done", 0, 0, e["ts"], e["ts"]))
                    want[key] += 1
            for r in q("select * from review"):
                runs = [{"command": x["command"], "exit": x["exit"], "output": x["output"]}
                        for x in q("select * from reviewrun where review = ? order by id", (r["id"],))]
                pay = {"kind": "review", "verdict": r["verdict"], "sha": r["sha"], "runs": runs, "lessoned": r["lessoned"],
                       "commits": [r["sha"]] if r["sha"] else [], "tests_added": []}
                store.db.execute(ins.replace("(id, ", "(", 1).replace("values (?,", "values (", 1),
                                 ("review", "reviewer", "", "", "", amap.get(r["attempt"], r["attempt"]), "", r["verdict"], r["findings"], json.dumps(pay),
                                  "done", 0, 0, r["ts"], r["ts"]))
                want["review"] += 1
                want["run"] += len(runs)
            for m in q("select * from moved"):
                store.db.execute(ins.replace("(id, ", "(", 1).replace("values (?,", "values (", 1),
                                 ("work", "", "", "", "", 0, "", "", "", json.dumps({"kind": "ref", "node": nmap.get(m["new"], m["new"])}),
                                  "done", 0, m["old"], time.time(), time.time()))
                want["ref"] += 1
            old = {"attempt": len(feature), "exchange": q("select count(*) n from buildnode")[0]["n"],
                   "build_edit": q("select count(*) n from buildedit")[0]["n"], "work_edit": q("select count(*) n from workedit")[0]["n"],
                   "review": q("select count(*) n from review")[0]["n"],
                   "run": q("select count(*) n from reviewrun")[0]["n"], "ref": q("select count(*) n from moved")[0]["n"]}
            got = {k: v - before[k] for k, v in counts().items()}
            if got != old or want != old:
                raise LayerError(f"migration counts differ: old {old}, new {got}")
            for t in OLD_TABLES:
                store.run(f"drop table if exists {t}")
            store.run("insert or replace into meta (key, value) values ('layers_migrated', ?)", (json.dumps(old),))
            store.run("commit")
            return old
        except BaseException:
            store.run("rollback")
            raise


def define_role(store, name, agent_types=(), note=""):
    """Register a role and the sub-agent names that act in it. Same settings again is a no-op."""
    _name(name, "role")
    types = json.dumps([str(t)[:80] for t in agent_types])
    with store.lock:
        old = store.run("select * from roles where name = ?", (name,))
        if old:
            store.run("update roles set agent_types = ?, note = ? where name = ?", (types, str(note)[:300], name))
        else:
            store.run("insert into roles (name, agent_types, note, created_at) values (?,?,?,?)", (name, types, str(note)[:300], time.time()))
    return name


def role_of(store, agent_type):
    """The registered role a sub-agent name acts in, or ''."""
    for r in store.run("select name, agent_types from roles"):
        if agent_type in json.loads(r["agent_types"]):
            return r["name"]
    return ""
