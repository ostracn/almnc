"""Project goal pins. Native Claude goals follow structured main-session transcript events."""
import json
from pathlib import Path

from getplaybook.text import redact

from .project import is_unc

SCHEMA = """
create table if not exists goal_session (
    project text not null, session text not null, path text not null,
    offset integer not null default 0, condition text not null default '',
    primary key(project, session)
);
create table if not exists work_goal (
    id integer primary key autoincrement, project text not null, condition text not null,
    evidence text
);
create unique index if not exists open_work_goal on work_goal(project, condition) where evidence is null;
"""


def register(store, project, event):
    session, path = event.get("session_id"), event.get("transcript_path")
    if (project and session and isinstance(path, str) and not is_unc(path)
            and Path(path).is_absolute() and Path(path).name == f"{session}.jsonl"):
        store.run("insert into goal_session(project, session, path) values(?,?,?) "
                  "on conflict(project, session) do update set path=excluded.path, offset=0, condition='' "
                  "where path != excluded.path", (project, session, path))


def refresh(store, row):
    old = row["offset"]
    try:
        with Path(row["path"]).open("rb") as stream:
            size = stream.seek(0, 2)
            if size == old:
                return
            stream.seek(old if size > old else 0)
            condition = row["condition"] if size > old else ""
            end = stream.tell()
            for raw in stream:
                if not raw.endswith(b"\n"):
                    break
                end = stream.tell()
                if b'"goal_status"' not in raw:
                    continue
                try:
                    record = json.loads(raw)
                except (UnicodeError, ValueError):
                    continue
                if not isinstance(record, dict) or record.get("type") != "attachment" or record.get("isSidechain"):
                    continue
                status = record.get("attachment")
                if not isinstance(status, dict) or status.get("type") != "goal_status" or not isinstance(status.get("met"), bool):
                    continue
                if status["met"] or status.get("failed"):
                    condition = ""
                elif isinstance(status.get("condition"), str):
                    condition = " ".join(redact(status["condition"]).split())[:4000]
    except FileNotFoundError:
        if not old and not row["condition"]:
            return
        end, condition = 0, ""
    except OSError:
        return
    store.run("update goal_session set offset=?, condition=? where project=? and session=? and path=? and offset=?",
              (end, condition, row["project"], row["session"], row["path"], old))


def active(store, project):
    for row in store.run("select * from goal_session where project=?", (project,)):
        refresh(store, row)
    native = store.run("select distinct condition from goal_session where project=? and condition!='' order by condition", (project,))
    manual = store.run("select id, condition from work_goal where project=? and evidence is null order by id", (project,))
    return [f"Goal in progress: {r['condition']}" for r in native] + [
        f"Goal #{r['id']} in progress: {r['condition']}" for r in manual]


def start(store, project, condition):
    if not isinstance(condition, str) or not condition.strip() or len(condition) > 4000:
        raise ValueError("Supply a goal of 1 to 4000 characters.")
    row = store.run("insert into work_goal(project,condition) values(?,?) "
                    "on conflict(project,condition) where evidence is null do update set condition=excluded.condition returning id",
                    (project, " ".join(redact(condition).split())))[0]
    return f"Goal #{row['id']} in progress."


def finish(store, project, goal, evidence):
    if type(goal) is not int or not isinstance(evidence, str) or not evidence.strip():
        raise ValueError("Supply a goal ID and its verified completion evidence.")
    rows = store.run("update work_goal set evidence=coalesce(evidence,?) where project=? and id=? returning id",
                     (redact(evidence).strip()[:4000], project, goal))
    return f"Goal #{goal} complete and unpinned." if rows else "No matching goal in this project."
