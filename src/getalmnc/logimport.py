import json
import threading
import time

from . import config, report

SCHEMA = """
create virtual table if not exists inspection using fts5(name unindexed, request unindexed, verdict, evidence);
create virtual table if not exists review_pass using fts5(sha, red);
create virtual table if not exists logerror using fts5("where", error);
create table if not exists logerror_key (ts real not null, "where" text not null, error text not null, primary key (ts, "where", error));
create table if not exists logimport_state (path text primary key, offset integer not null);
"""


def text(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def setup(store):
    with store.lock:
        store.db.executescript(SCHEMA)


def import_errors(store, path, offset):
    added = 0
    with open(path, "rb") as handle:
        handle.seek(offset)
        for line in handle:
            if not line.endswith(b"\n"):
                break
            offset += len(line)
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("kind") == "error":
                key = (record.get("ts", 0), record.get("where", ""), record.get("error", ""))
                if store.db.execute('insert or ignore into logerror_key (ts, "where", error) values (?,?,?)', key).rowcount:
                    store.db.execute('insert into logerror ("where", error) values (?,?)', key[1:])
                    added += 1
    return offset, added


def run(store):
    setup(store)
    home = config.home()
    counts = {"inspection": 0, "review": 0, "error": 0}
    with store.lock:
        for path in sorted((home / "inspections" / "v3").glob("*.json")):
            if store.db.execute("select 1 from inspection where name=?", (path.name,)).fetchone():
                continue
            try:
                report_ = json.loads(path.read_text(encoding="utf-8"))["report"]
                row = (path.name, text(report_.get("request", "")), text(report_.get("verdict", "")), text(report_.get("evidence", "")))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            store.db.execute("insert into inspection (name, request, verdict, evidence) values (?,?,?,?)", row)
            counts["inspection"] += 1
        reviews = home / "reviews"
        for path in sorted(reviews.glob("*")) if reviews.is_dir() else []:
            if path.name.endswith(".red") or not path.is_file():
                continue
            flag = "red" if (reviews / (path.name + ".red")).exists() else ""
            row = store.db.execute("select red from review_pass where sha=?", (path.name,)).fetchone()
            if row is None or row["red"] != flag:
                store.db.execute("delete from review_pass where sha=?", (path.name,))
                store.db.execute("insert into review_pass (sha, red) values (?,?)", (path.name, flag))
                counts["review"] += 1
        current = home / "logs" / "requests.jsonl"
        rotated = home / "logs" / "requests.jsonl.1"
        size = current.stat().st_size if current.exists() else 0
        state = store.db.execute("select offset from logimport_state where path=?", (str(current),)).fetchone()
        if state is None:
            if rotated.exists():
                counts["error"] += import_errors(store, rotated, 0)[1]
            offset = 0
        else:
            offset = state["offset"]
            if size < offset:
                if rotated.exists():
                    counts["error"] += import_errors(store, rotated, offset)[1]
                offset = 0
        if current.exists():
            offset, added = import_errors(store, current, offset)
            counts["error"] += added
        store.db.execute("insert or replace into logimport_state (path, offset) values (?,?)", (str(current), offset))
    return counts


def find(store, kind, query, limit=8):
    match = '"' + query.replace('"', '""') + '"*'
    if kind == "inspection":
        rows = store.run("select name, request, verdict from inspection where inspection match ? limit ?", (match, limit))
        lines = [f"{row['request']}: {row['verdict']} ({row['name']})" for row in rows]
    elif kind == "error":
        rows = store.run('select "where", error from logerror where logerror match ? limit ?', (match, limit))
        lines = [f"{row['where']}: {row['error']}" for row in rows]
    elif kind == "review":
        rows = store.run("select sha, red from review_pass where review_pass match ? limit ?", (match, limit))
        lines = [f"review {row['sha'][:7]}" + (" with a red record" if row["red"] else "") for row in rows]
    else:
        lines = []
    return "\n".join(lines) if lines else "Nothing stored matches."


def start_sync(cfg, store):
    def loop():
        while True:
            try:
                run(store)
            except Exception as exc:
                report.log_error("logimport", exc)
            time.sleep(300)
    thread = threading.Thread(target=loop, name="logimport", daemon=True)
    thread.start()
    return thread
