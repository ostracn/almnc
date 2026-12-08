"""Layers as data (see the memtree spec): a layer is a row in `layers`, a record is a row in `records`.

Build, review and work records live here. This module is additive: nothing calls it until layers.py is ported.
"""

import json
import re
import time

SCHEMA = """
create table if not exists layers (
    name text primary key, version integer not null default 1, write_rule text not null default '',
    evidence text not null default '[]', promotes_to text not null default '', readable_by text not null default '"*"',
    writable_by text not null default '[]', created_at real not null
);
create table if not exists records (
    id integer primary key, layer text not null references layers(name), role text not null default '',
    session text not null default '', lead_session text not null default '', feature text not null default '',
    attempt integer not null default 0, project text not null default '', worktree text not null default '',
    config_home text not null default '', request_id text not null default '', title text not null default '',
    body text not null default '', payload text not null default '{}', status text not null default 'open',
    strikes integer not null default 0, promoted_from integer not null default 0, created_at real not null,
    updated_at real not null
);
create unique index if not exists records_request on records (layer, request_id) where request_id != '';
create index if not exists records_scope on records (layer, project, feature, attempt);
create index if not exists records_role on records (layer, role);
create index if not exists records_status on records (layer, status);
create virtual table if not exists records_fts using fts5(title, body, tokenize='porter unicode61');
"""
VERSION = 1
NAME = re.compile(r"^[a-z_]{1,32}$")
BODY_LIMIT = 30000
BUILTIN = (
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
        for layer in BUILTIN:
            if not store.run("select 1 from layers where name = ?", (layer["name"],)):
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


def write(store, role, layer, *, session="", lead_session="", feature="", attempt=0, project="", worktree="",
          config_home="", request_id="", title="", body="", payload=None, status="open", promoted_from=0, system=False):
    """Insert a record and return its id. Same (layer, request_id) returns the id already stored."""
    spec = get(store, layer)
    if not system and not can_write(spec, role):
        raise LayerError(f"role {role!r} cannot write layer {layer}")
    payload = dict(payload or {})
    missing = [e for e in spec["evidence"] if e not in payload]
    if missing:
        raise LayerError(f"layer {layer} needs evidence: {', '.join(missing)}")
    if spec["name"] in ("build", "work") and attempt < 1 and not system:
        raise LayerError(f"layer {layer} needs an attempt")
    now = time.time()
    with store.lock:
        if request_id:
            hit = store.run("select id from records where layer = ? and request_id = ?", (layer, request_id))
            if hit:
                return hit[0]["id"]
        rid = store.db.execute(
            "insert into records (layer, role, session, lead_session, feature, attempt, project, worktree, config_home, "
            "request_id, title, body, payload, status, promoted_from, created_at, updated_at) "
            "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (layer, role, session, lead_session, feature, attempt, project, worktree, config_home, request_id,
             title[:300], body[:BODY_LIMIT], json.dumps(payload), status, promoted_from, now, now)).lastrowid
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
    out = []
    for r in store.run(sql + " order by rank limit ?", args + [limit * 4]):
        if can_read(get(store, r["layer"]), role):
            out.append(dict(r))
    return out[:limit]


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
