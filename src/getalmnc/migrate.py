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
LOCK_POLL_SECONDS = 0.05
OLD_DB = "almanac.db"
NEW_DB = "almnc.db"


def move_legacy(home: Path) -> None:
    old = home.parent / ".almanac"
    if not old.is_dir() or home.exists():
        return
    lock = home.parent / LOCK_NAME
    if not _acquire(lock):
        return
    try:
        if old.is_dir() and not home.exists():
            _move(home, old)
    finally:
        lock.unlink(missing_ok=True)


def _acquire(lock: Path) -> bool:
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return True
        except FileExistsError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(LOCK_POLL_SECONDS)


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
