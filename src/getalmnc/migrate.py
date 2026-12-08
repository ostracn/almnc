import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

OLD_KEY = "git:github.com/vssehdave/almanac"
NEW_KEY = "git:github.com/vssehdave/almnc"
NEW_NAME = "almnc"
LOCK_NAME = ".almnc.migrate.lock"
LOCK_WAIT_SECONDS = 10
LOCK_STALE_SECONDS = 600
LOCK_POLL_SECONDS = 0.05
OLD_DB = "almanac.db"
NEW_DB = "almnc.db"


def move_legacy(home: Path) -> None:
    old = home.parent / ".almanac"
    if not old.is_dir() or home.exists():
        return
    lock = home.parent / LOCK_NAME
    _acquire(lock)
    try:
        if old.is_dir() and not home.exists():
            _move(home, old)
    finally:
        lock.unlink(missing_ok=True)


def _acquire(lock: Path) -> None:
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return
        except FileExistsError:
            if _is_stale(lock):
                lock.unlink(missing_ok=True)
                continue
            if time.monotonic() >= deadline:
                print(f"Almnc: another process holds {lock}. Wait for it to finish, or delete that file if no "
                      f"almanac process is running. Your data is still in {lock.parent / '.almanac'}.",
                      file=sys.stderr)
                raise SystemExit(1)
            time.sleep(LOCK_POLL_SECONDS)


def _is_stale(lock: Path) -> bool:
    try:
        return time.time() - lock.stat().st_mtime > LOCK_STALE_SECONDS
    except FileNotFoundError:
        return False


def _move(home: Path, old: Path) -> None:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = home.parent / f".almanac.bak-{stamp}-{os.getpid()}"
    try:
        shutil.copytree(old, backup)
    except OSError as err:
        shutil.rmtree(backup, ignore_errors=True)
        if home.exists():
            return
        _stop(home, old, err)
    try:
        old.rename(home)
    except OSError as err:
        shutil.rmtree(backup, ignore_errors=True)
        _stop(home, old, err)
    try:
        for suffix in ("", "-wal", "-shm"):
            src = home / (OLD_DB + suffix)
            if src.exists():
                src.rename(home / (NEW_DB + suffix))
        alias_project(home / NEW_DB)
    except (OSError, sqlite3.Error) as err:
        print(f"Almnc: the folder moved, but the project alias did not: {err}", file=sys.stderr)
    print(f"Almnc: moved {old} to {home}; a copy of the old folder is at {backup}", file=sys.stderr)


def _stop(home: Path, old: Path, err: OSError) -> None:
    print(f"Almnc: could not move {old} to {home} ({err}). Stop the running almanac proxy, then run again. "
          f"Your data is still in {old}.", file=sys.stderr)
    raise SystemExit(1)


def alias_project(path: Path) -> bool:
    if not path.is_file():
        return False
    db = sqlite3.connect(str(path), isolation_level=None, timeout=5)
    try:
        db.execute("begin immediate")
        try:
            ready = _has(db, "select 1 from project where key = ?", (OLD_KEY,)) \
                and not _has(db, "select 1 from project where key = ?", (NEW_KEY,)) \
                and not (_has(db, "select 1 from sqlite_master where type = 'table' and name = 'convo'")
                         and _has(db, "select 1 from convo where project = ?", (NEW_KEY,)))
            if ready:
                db.execute(
                    "insert into project (key, name, root, alias_of, first_seen, last_seen) "
                    "select ?, ?, root, ?, first_seen, last_seen from project where key = ?",
                    (NEW_KEY, NEW_NAME, OLD_KEY, OLD_KEY))
            db.execute("commit")
            return ready
        except BaseException:
            db.execute("rollback")
            raise
    finally:
        db.close()


def _has(db, sql, args=()) -> bool:
    return db.execute(sql, args).fetchone() is not None


def rename_agent_prefix(memory) -> None:
    state = memory.state
    with state.lock:
        for old_key, old in state.scan("lesson:almanac:").items():
            new_key = "lesson:almnc:" + old_key[len("lesson:almanac:"):]
            new = state.get(new_key)
            if isinstance(new, list) and isinstance(old, list):
                old = new + [x for x in old if x not in new]
            elif new is not None:
                old = new
            state.put(new_key, old)
            state.run("delete from state where key = ?", (old_key,))
    with memory.store.lock, memory.store.db:
        memory.store.run("begin immediate")
        memory.store.run("update convo set agent_type = 'almnc:' || substr(agent_type, 9) where agent_type like 'almanac:%'")
        memory.store.run("insert or ignore into layer (name, reads, source) select 'almnc:' || substr(name, 9), reads, source from layer where name like 'almanac:%'")
        memory.store.run("delete from layer where name like 'almanac:%'")
        memory.store.run("update layer set reads = replace(reads, 'almanac:', 'almnc:') where reads like '%almanac:%'")


PLAYBOOK_PREFIXES = ("playbook:", "playbooknudge:", "playbookskip:", "playbookoffer:", "playbookroute:",
                     "playbooktaken:", "playbookfacts:")


def drop_playbooks(memory, root: Path) -> list[str]:
    removed = []
    for path in (root / "playbooks", root / "auto.json", root / "auto.key"):
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
        else:
            continue
        removed.append(str(path))
    state = memory.state
    with state.lock:
        for key in state.scan(*PLAYBOOK_PREFIXES):
            state.run("delete from state where key = ?", (key,))
            removed.append(key)
    return removed
