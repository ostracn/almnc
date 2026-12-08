"""The build and review layers of almnc.db (see docs/decisions/0001-memory-layers.md).

Sub-agent work is written here, never into `node`, until the inspector passes the commit it is part of. A PASS
promotes it into the work layer (the `node` rows of conversations with a parent); a FAIL adds a strike.
"""

import os
import re
import time

from . import report

SCHEMA = """
create table if not exists attempt (
    id integer primary key, feature text not null, session text not null default '', lead integer not null default 0,
    project text not null default '', branch text not null default '', status text not null default 'open',
    strikes integer not null default 0, started real not null, updated real not null, agent_type text not null default '',
    told integer not null default 0, try integer not null default 0
);
create table if not exists identity (
    session text primary key, lead text not null default '', feature text not null default '',
    try integer not null default 0, role text not null default '', ts real not null
);
create index if not exists attempt_session on attempt (session, status);
create table if not exists buildconvo (
    id integer primary key, lane text unique not null, session text not null default '', project text not null default '',
    title text not null default '', lead integer not null default 0, agent_type text not null default '',
    attempt integer not null, started real not null, updated real not null, turns integer not null default 0
);
create table if not exists buildnode (
    id integer primary key autoincrement, convo integer not null, project text not null default '', seq integer not null,
    ts real not null, title text not null default '', text text not null default '', mark text not null default ''
);
create index if not exists buildnode_convo on buildnode (convo, seq);
create virtual table if not exists buildnode_fts using fts5(title, text, tokenize='porter unicode61');
create table if not exists builddetail (node integer primary key, text text not null, search text not null);
create table if not exists buildedit (
    id integer primary key, attempt integer not null, node integer not null default 0, path text not null,
    tool text not null default '', ts real not null
);
create index if not exists buildedit_attempt on buildedit (attempt);
create table if not exists workedit (
    id integer primary key, attempt integer not null, convo integer not null default 0, node integer not null default 0,
    path text not null, tool text not null default '', ts real not null
);
create table if not exists review (
    id integer primary key, attempt integer not null, verdict text not null, sha text not null default '',
    findings text not null default '', ts real not null, lessoned integer not null default 0
);
create index if not exists review_attempt on review (attempt);
create table if not exists reviewrun (
    id integer primary key, review integer not null, command text not null, exit integer not null, output text not null default ''
);
create table if not exists moved (old integer primary key, new integer not null);
"""
BUILD_BASE = 1_000_000_000  # build ids start here, so one integer names one row across the build and work layers
DROP_AT = 3  # strikes on one attempt before it is dropped and a fresh builder starts
HANDOFF_AT = 6  # strikes on one feature before it goes to the owner
STALE_DAYS = 14  # an open attempt untouched this long is dropped
RUN_OUTPUT = 4000  # most characters of one run's output kept
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
ROLES = ("lead", "builder", "reviewer")
REVIEWERS = {"inspector", "almnc:inspector"}


def setup(store):
    store.db.executescript(SCHEMA)
    cols = {r["name"] for r in store.run("pragma table_info(attempt)")}
    if "told" not in cols:
        store.run("alter table attempt add column told integer not null default 0")
    if "try" not in cols:
        store.run("alter table attempt add column try integer not null default 0")
    if "lead" not in {r["name"] for r in store.run("pragma table_info(buildedit)")}:
        store.run("alter table buildedit add column lead integer not null default 0")
    store.run("insert into sqlite_sequence (name, seq) select 'buildnode', ? "
              "where not exists (select 1 from sqlite_sequence where name = 'buildnode')", (BUILD_BASE,))


def role(agent_type=None, sub=False) -> str:
    """lead, builder or reviewer. ALMNC_ROLE (set by the profile) wins; otherwise the main thread leads, the inspector
    reviews and every other sub-agent builds."""
    named = os.environ.get("ALMNC_ROLE", "").strip().lower()
    if named in ROLES:
        return named
    if agent_type in REVIEWERS:
        return "reviewer"
    return "builder" if sub or agent_type else "lead"


def is_build(node_id) -> bool:
    return isinstance(node_id, int) and node_id >= BUILD_BASE


# ---- writing -----------------------------------------------------------------

def remember(store, ident):
    """Keep a host pane's identity, so a verdict filed from that session keys on its feature and attempt."""
    with store.lock:
        store.db.execute("pragma busy_timeout=0")
        try:
            store.run("insert or replace into identity (session, lead, feature, try, role, ts) values (?,?,?,?,?,?)",
                      (ident["session"], ident.get("lead") or "", ident.get("feature") or "", ident.get("attempt") or 1,
                      ident.get("role") or "", time.time()))
        finally:
            store.db.execute("pragma busy_timeout=5000")


def _linked(ident):
    """(feature, lead session, attempt) a pane's work belongs to, or None when it has no feature."""
    if not ident or not ident.get("feature"):
        return None
    return ident["feature"], ident.get("lead") or ident["session"], ident.get("attempt") or 1


def _attempt(store, feature, session, lead, project, now, agent_type="", try_=0) -> int:
    sql, args = "select id from attempt where feature = ? and session = ? and status = 'open'", [feature, session]
    if try_:
        sql, args = sql + " and try = ?", args + [try_]
    if feature == "lead edits":  # each lead conversation owns its own edits, so forgetting one never touches another's
        sql, args = sql + " and lead = ?", args + [lead]
    rows = store.run(sql + " order by id desc limit 1", args)
    if rows:
        return rows[0]["id"]
    return store.db.execute("insert into attempt (feature, session, lead, project, started, updated, agent_type, try) "
                            "values (?,?,?,?,?,?,?,?)", (feature, session, lead, project, now, now, agent_type, try_)).lastrowid


def _edits(group):
    for msg in group:
        if msg.get("role") != "assistant" or not isinstance(msg.get("content"), list):
            continue
        for block in msg["content"]:
            if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") in EDIT_TOOLS:
                inp = block.get("input") if isinstance(block.get("input"), dict) else {}
                path = inp.get("file_path") or inp.get("notebook_path")
                if isinstance(path, str) and path:
                    yield block["name"], path


def record(memory, lane, session, project, title, lead, agent_type, exchanges, identity=None):
    """Store a sub-agent's finished exchanges in the build layer. `exchanges` is [(seq, record, texts, group)].
    An exchange already stored with the same text is left alone; a later one that changed replaces it."""
    store, now = memory.store, time.time()
    lead_session = store.run("select session from convo where id = ?", (lead,))
    lead_session = lead_session[0]["session"] if lead_session else session
    rows = store.run("select * from buildconvo where lane = ?", (lane,))
    if rows:
        convo = dict(rows[0])
    else:
        linked = _linked(identity)
        attempt = _attempt(store, linked[0], linked[1], lead, project, now, agent_type, linked[2]) if linked else \
            _attempt(store, title, lead_session, lead, project, now, agent_type)
        store.run("insert into buildconvo (lane, session, project, title, lead, agent_type, attempt, started, updated) "
                  "values (?,?,?,?,?,?,?,?,?)", (lane, lead_session, project, title, lead, agent_type, attempt, now, now))
        convo = dict(store.run("select * from buildconvo where lane = ?", (lane,))[0])
    written = 0
    for seq, rec, texts, group in exchanges:
        old = store.run("select id, mark from buildnode where convo = ? and seq = ?", (convo["id"], seq))
        if old and old[0]["mark"] == rec["mark"]:
            continue
        _drop_nodes(store, [r["id"] for r in old])
        node = store.db.execute("insert into buildnode (convo, project, seq, ts, title, text, mark) values (?,?,?,?,?,?,?)",
                                (convo["id"], project, seq, now, rec["title"], rec["text"], rec["mark"])).lastrowid
        store.run("insert into buildnode_fts (rowid, title, text) values (?, ?, ?)", (node, rec["title"], rec["text"]))
        store.run("insert into builddetail (node, text, search) values (?, ?, ?)", (node, texts["detail"], texts["search"]))
        for call_id, text in texts.get("raw", []):
            try:
                memory.save_raw(lane, call_id, text, cleaned=True)
            except Exception as exc:
                report.log_error("layers:save_raw", exc)
        for tool, path in _edits(group or []):
            store.run("insert into buildedit (attempt, node, path, tool, ts) values (?,?,?,?,?)",
                      (convo["attempt"], node, path, tool, now))
        written += 1
    store.run("update buildconvo set updated = ?, turns = max(turns, ?) where id = ?",
              (now, 1 + max((e[0] for e in exchanges), default=-1), convo["id"]))
    store.run("update attempt set updated = ? where id = ?", (now, convo["attempt"]))
    return written


def record_lead_edits(store, session, project, lead, group, identity=None):
    """Main-thread edits go to the build layer too, under an attempt the lead owns, until a review passes them."""
    edits = list(_edits(group))
    if not edits:
        return
    now = time.time()
    linked = _linked(identity)
    if linked and linked[1] != session:  # a child pane: its edits belong to the lead's feature and attempt
        attempt = _attempt(store, linked[0], linked[1], lead, project, now, try_=linked[2])
    else:
        attempt = _attempt(store, "lead edits", session, lead, project, now)
    store.many("insert into buildedit (attempt, path, tool, ts, lead) values (?,?,?,?,?)",
               [(attempt, path, tool, now, lead) for tool, path in edits])
    store.run("update attempt set updated = ? where id = ?", (now, attempt))


def _drop_nodes(store, ids):
    for node in ids:
        store.run("delete from buildnode_fts where rowid = ?", (node,))
        store.run("delete from builddetail where node = ?", (node,))
        store.run("delete from buildedit where node = ?", (node,))
        store.run("delete from buildnode where id = ?", (node,))


def _drop_attempt(store, attempt, status):
    for convo in store.run("select id from buildconvo where attempt = ?", (attempt,)):
        _drop_nodes(store, [r["id"] for r in store.run("select id from buildnode where convo = ?", (convo["id"],))])
    store.run("delete from buildconvo where attempt = ?", (attempt,))
    store.run("delete from buildedit where attempt = ?", (attempt,))
    store.run("update attempt set status = ?, updated = ? where id = ?", (status, time.time(), attempt))


def forget(store, lead) -> list:
    """Drop every attempt a forgotten lead conversation owns. Returns the build lanes, for their saved tool results."""
    convos = [dict(r) for r in store.run("select id, lane, attempt from buildconvo where lead = ?", (lead,))]
    for c in convos:  # this lead's lanes, even inside an attempt another lead started
        nodes = [r["id"] for r in store.run("select id from buildnode where convo = ?", (c["id"],))]
        _drop_nodes(store, nodes)
        store.many("delete from buildedit where node = ?", [(n,) for n in nodes])
        store.run("delete from buildconvo where id = ?", (c["id"],))
    store.run("delete from buildedit where lead = ?", (lead,))
    ids = {c["attempt"] for c in convos} | {r["id"] for r in store.run("select id from attempt where lead = ?", (lead,))}
    for aid in ids:
        other = store.run("select lead from buildconvo where attempt = ? union all select lead from buildedit "
                          "where attempt = ? and lead not in (0, ?) limit 1", (aid, aid, lead))
        if other:  # another lead's work is still in it: hand the attempt over
            store.run("update attempt set lead = ? where id = ? and lead = ?", (other[0]["lead"], aid, lead))
            continue
        store.run("delete from buildedit where attempt = ?", (aid,))
        store.run("delete from reviewrun where review in (select id from review where attempt = ?)", (aid,))
        store.run("delete from review where attempt = ?", (aid,))
        store.run("delete from attempt where id = ?", (aid,))
    return [c["lane"] for c in convos]


# ---- reviewing ---------------------------------------------------------------

def _norm(path) -> str:
    return os.path.normcase(str(path)).replace("\\", "/").rstrip("/")


def matching(store, session, project, changed) -> list:
    """The open attempts a verdict on these changed files is about: in the inspector's session (or, when none is open
    there, the project), and among those the ones that edited a changed file. When none of them edited one, all of them."""
    ident = store.run("select lead, feature, try from identity where session = ? and feature != ''", (session,)) if session else []
    open_ = []
    if ident:
        i = ident[0]
        open_ = [dict(r) for r in store.run(
            "select * from attempt where status = 'open' and (session = ? or (feature = ? and try = ? and session = ?"
            " and (? = '' or project = ?)))", (session, i["feature"], i["try"], i["lead"] or session, project or "", project or ""))]
    if not open_ and session:
        open_ = [dict(r) for r in store.run("select * from attempt where status = 'open' and session = ?", (session,))]
    if not open_ and project:
        open_ = [dict(r) for r in store.run("select * from attempt where status = 'open' and project = ?", (project,))]
    changed = [_norm(c) for c in changed or []]
    if not changed:
        return open_
    hit = []
    for att in open_:
        paths = [_norm(r["path"]) for r in store.run("select distinct path from buildedit where attempt = ?", (att["id"],))]
        if any(p == c or p.endswith("/" + c) for p in paths for c in changed):
            hit.append(att)
    edited = [a for a in open_ if store.run("select 1 from buildedit where attempt = ? limit 1", (a["id"],))]
    return hit if hit or edited else open_


def _runs(runs) -> list:
    out = []
    for run in runs or []:
        if isinstance(run, dict) and isinstance(run.get("command"), str) and run["command"].strip() \
                and type(run.get("exit")) is int:
            out.append((run["command"][:1000], run["exit"], str(run.get("output") or "")[-RUN_OUTPUT:]))
    return out


def verdict(memory, session, project, sha, verdict, findings, runs, changed=()) -> dict:
    """File an inspector verdict. PASS promotes the matching attempts into the work layer; FAIL adds a strike to each.
    Returns {"attempts": [...], "promoted": n, "dropped": [...], "handoff": [...]}."""
    store = memory.store
    note = "; ".join(f"{f.get('path')}:{f.get('line')} {f.get('issue')}" for f in findings or [])[:2000]
    out = {"attempts": [], "promoted": 0, "dropped": [], "handoff": []}
    with store.lock:
        attempts = matching(store, session, project, changed)
        for att in attempts:
            out["attempts"].append(att["id"])
            if sha and store.run("select 1 from review where attempt = ? and sha = ? and verdict = ?", (att["id"], sha, verdict)):
                continue  # this verdict for this commit is already filed: no second strike
            with store.db:
                store.run("begin immediate")
                rid = store.db.execute("insert into review (attempt, verdict, sha, findings, ts) values (?,?,?,?,?)",
                                       (att["id"], verdict, sha, note, time.time())).lastrowid
                store.many("insert into reviewrun (review, command, exit, output) values (?,?,?,?)",
                           [(rid, *r) for r in _runs(runs)])
                if verdict == "PASS":
                    out["promoted"] += _promote(memory, att, f"PASS {sha[:12]}" + (f": {note}" if note else ""))
                    continue
                strikes = att["strikes"] + 1
                store.run("update attempt set strikes = ?, updated = ? where id = ?", (strikes, time.time(), att["id"]))
                total = store.run("select coalesce(sum(strikes), 0) n from attempt where feature = ? and session = ?",
                                  (att["feature"], att["session"]))[0]["n"]
                if total >= HANDOFF_AT:
                    _drop_attempt(store, att["id"], "handoff")
                    out["handoff"].append(att["feature"])
                elif strikes >= DROP_AT:
                    _drop_attempt(store, att["id"], "dropped")
                    out["dropped"].append(att["feature"])
    if out["promoted"]:
        try:
            memory.embed_pending()
        except Exception as exc:
            report.log_error("layers:embed", exc)
    return out


def _promote(memory, att, note) -> int:
    """Copy one attempt's build rows into the work layer, keep their earlier ids readable, then drop them from build.
    Runs inside the caller's transaction."""
    store, moved = memory.store, 0
    for bc in [dict(r) for r in store.run("select * from buildconvo where attempt = ? order by id", (att["id"],))]:
        convo = memory._convo(bc["lane"], bc["session"], bc["project"], bc["title"], parent=bc["lead"] or -1,
                              agent_type=bc["agent_type"])
        store.run("update convo set review = 'reviewed', review_note = ?, lessoned = 0 where id = ?", (note[:500], convo["id"]))
        topics = set()
        for bn in [dict(r) for r in store.run("select n.*, d.text detail, d.search search from buildnode n "
                                              "left join builddetail d on d.node = n.id where n.convo = ? order by n.seq", (bc["id"],))]:
            old = store.run("select id, parent from node where convo = ? and kind = 'leaf' and seq = ?", (convo["id"], bn["seq"]))
            memory._drop_nodes([r["id"] for r in old])
            topics |= {r["parent"] for r in old}
            rec = {"title": bn["title"], "text": bn["text"], "mark": bn["mark"]}
            texts = {"detail": bn["detail"] or bn["text"], "search": bn["search"] or bn["text"], "raw": []}
            leaf, topic = memory._store_leaf(convo, bn["project"], bn["seq"], rec, None, texts)
            store.run("update node set ts = ? where id = ?", (bn["ts"], leaf))
            store.run("insert or replace into moved (old, new) values (?, ?)", (bn["id"], leaf))
            store.run("insert into workedit (attempt, convo, node, path, tool, ts) "
                      "select attempt, ?, ?, path, tool, ts from buildedit where node = ?", (convo["id"], leaf, bn["id"]))
            topics.add(topic)
            moved += 1
        for topic in topics - {None}:
            memory._refresh_topic(topic)
        store.run("update convo set turns = max(turns, ?), updated = ? where id = ?", (bc["turns"], bc["updated"], convo["id"]))
    store.run("insert into workedit (attempt, path, tool, ts) select attempt, path, tool, ts from buildedit "
              "where attempt = ? and node = 0", (att["id"],))  # the lead's own edits
    _drop_attempt(store, att["id"], "passed")
    return moved


def note(store, session, lead, text):
    """The lead's memory_review note: kept in the review layer against its open attempts. It never promotes."""
    rows = store.run("select id from attempt where status = 'open' and (lead = ? or session = ?)", (lead or 0, session or ""))
    store.many("insert into review (attempt, verdict, findings, ts) values (?, 'NOTE', ?, ?)",
               [(r["id"], text[:2000], time.time()) for r in rows])
    return len(rows)


def prune(store, days=STALE_DAYS) -> int:
    """Drop open attempts untouched for `days`. Their review rows stay."""
    cut = time.time() - days * 86400
    with store.lock:
        rows = store.run("select id from attempt where status = 'open' and updated < ?", (cut,))
        for row in rows:
            _drop_attempt(store, row["id"], "stale")
    return len(rows)


# ---- reading -----------------------------------------------------------------

def search(store, query, project=None, session=None, limit=6) -> list:
    """Open build exchanges that match `query`, for the lead only. Each hit carries its attempt."""
    words = re.findall(r"[A-Za-z0-9_]{2,}", query)
    if not words:
        return []
    match = " OR ".join('"' + w.replace('"', "") + '"' for w in words[:24])
    sql = ("select n.id, n.title, n.text, n.ts, c.attempt, a.strikes, a.feature from buildnode_fts f "
           "join buildnode n on n.id = f.rowid join buildconvo c on c.id = n.convo join attempt a on a.id = c.attempt "
           "where buildnode_fts match ? and a.status = 'open'")
    args = [match]
    if project:
        sql, args = sql + " and n.project = ?", args + [project]
    if session:
        sql, args = sql + " and c.session = ?", args + [session]
    try:
        return [dict(r) for r in store.run(sql + " order by rank limit ?", args + [limit])]
    except Exception as exc:
        report.log_error("layers:search", exc)
        return []


def read(store, node_id):
    """(title, text) of a build exchange, or None."""
    rows = store.run("select n.title, coalesce(d.text, n.text) text, c.attempt from buildnode n "
                     "join buildconvo c on c.id = n.convo left join builddetail d on d.node = n.id where n.id = ?", (node_id,))
    return dict(rows[0]) if rows else None


def moved_to(store, node_id):
    rows = store.run("select new from moved where old = ?", (node_id,))
    return rows[0]["new"] if rows else None


def fresh_note(store, project, feature, limit_chars=3000) -> str:
    """What a fresh builder gets for a feature whose earlier attempts were dropped: the reviewer's failing runs and
    one line per failed attempt. Not the reviewer's reasoning, nor the old builder's."""
    if not feature:
        return ""
    dropped = store.run("select id, strikes from attempt where feature = ? and project = ? and status in ('dropped', 'handoff') "
                        "order by id", (feature, project))
    if not dropped:
        return ""
    lines = ["Earlier attempts at this feature were rejected by the reviewer and dropped. Start from the original "
             "brief. These runs failed against them; make them pass:"]
    for att in dropped:
        last = store.run("select id, sha from review where attempt = ? and verdict = 'FAIL' order by id desc limit 1", (att["id"],))
        lines.append(f"- attempt {att['id']}: {att['strikes']} failed reviews" + (f", last at {last[0]['sha'][:12]}" if last else ""))
        for run in store.run("select command, exit, output from reviewrun where review = ? and exit != 0", (last[0]["id"],)) if last else []:
            lines.append(f"  $ {run['command']} (exit {run['exit']})\n  " + " ".join(run["output"].split())[-400:])
    return "\n".join(lines)[:limit_chars]


def open_attempts(store, lead=None, session=None) -> list:
    sql, args = "select * from attempt where status = 'open'", []
    if lead is not None or session:
        sql, args = sql + " and (lead = ? or session = ?)", args + [lead or 0, session or ""]
    return [dict(r) for r in store.run(sql + " order by id", args)]


def status(store, session=None) -> list:
    """Every attempt with its strikes and last verdict, newest first."""
    sql, args = ("select a.*, (select verdict from review r where r.attempt = a.id and r.verdict != 'NOTE' "
                 "order by r.id desc limit 1) last from attempt a"), []
    if session:
        sql, args = sql + " where a.session = ?", [session]
    return [dict(r) for r in store.run(sql + " order by a.id desc limit 50", args)]


def migrate(memory):
    """memory_version 4: sub-agent work still pending review moves from `node` into the build layer."""
    store = memory.store
    for c in [dict(r) for r in store.run("select * from convo where parent != 0 and review = 'pending'")]:
        if c["agent_type"] in REVIEWERS:
            continue  # an inspector transcript is never an attempt; it stays where it is
        lead = store.run("select session from convo where id = ?", (c["parent"],))
        session = lead[0]["session"] if lead else c["session"]
        attempt = _attempt(store, c["title"], session, c["parent"], c["project"], time.time(), c["agent_type"])  # now, so prune does not drop moved work at once
        cid = store.db.execute("insert or ignore into buildconvo (lane, session, project, title, lead, agent_type, attempt, started, updated, turns) "
                               "values (?,?,?,?,?,?,?,?,?,?)", (c["lane"], session, c["project"], c["title"], c["parent"],
                                                                 c["agent_type"], attempt, c["started"], c["updated"], c["turns"])).lastrowid
        leaves = [dict(r) for r in store.run("select n.*, d.text detail from node n left join detail d on d.node = n.id "
                                             "where n.convo = ? and n.kind = 'leaf' order by n.seq", (c["id"],))]
        for n in leaves:
            new = store.db.execute("insert into buildnode (convo, project, seq, ts, title, text, mark) values (?,?,?,?,?,?,?)",
                                   (cid, n["project"], n["seq"], n["ts"], n["title"], n["text"], n["mark"])).lastrowid
            store.run("insert into buildnode_fts (rowid, title, text) values (?, ?, ?)", (new, n["title"], n["text"]))
            store.run("insert into builddetail (node, text, search) values (?, ?, ?)", (new, n["detail"] or n["text"], n["detail"] or n["text"]))
            store.run("insert or replace into moved (old, new) values (?, ?)", (n["id"], new))
        memory._drop_nodes([r["id"] for r in store.run("select id from node where convo = ?", (c["id"],))])
        store.run("delete from convo where id = ?", (c["id"],))
    return True



def actions(store, session) -> str:
    """What the lead must do about attempts the reviewer struck out, said once per attempt: start a fresh builder at
    3 strikes, stop and ask the owner at 6."""
    with store.lock:
        rows = [dict(r) for r in store.run("select id, feature, status, strikes from attempt where session = ? and told = 0 "
                                           "and status in ('dropped', 'handoff') order by id", (session,))]
        store.many("update attempt set told = 1 where id = ?", [(r["id"],) for r in rows])
    out = []
    for r in rows:
        if r["status"] == "handoff":
            out.append(f"Attempt {r['id']} ({r['feature'][:80]}) failed review {HANDOFF_AT} times across fresh starts. "
                       "Stop working on it and hand it to the owner with the reviewer's failing runs.")
        else:
            out.append(f"Attempt {r['id']} ({r['feature'][:80]}) failed review {DROP_AT} times and was dropped. Do not patch "
                       "it again: start a fresh builder on a new branch from main with the original brief, unchanged. Almnc "
                       "gives that builder the failing runs.")
    return "\n".join(out)


def reviewer_note(store, project, limit_chars=2000) -> str:
    """The reviewer's own earlier failing runs on work still open in this project, so it checks they now pass."""
    rows = store.run("select a.id, a.feature, r.sha, rr.command, rr.exit, rr.output from attempt a join review r on r.attempt = a.id "
                     "join reviewrun rr on rr.review = r.id where a.project = ? and a.status = 'open' and r.verdict = 'FAIL' "
                     "and rr.exit != 0 order by r.id desc limit 8", (project,))
    if not rows:
        return ""
    lines = ["Your earlier failing runs on work still under review in this project (re-run them):"]
    for r in rows:
        lines.append(f"- attempt {r['id']} at {r['sha'][:12]}: $ {r['command']} (exit {r['exit']}) " + " ".join(r["output"].split())[-200:])
    return "\n".join(lines)[:limit_chars]
