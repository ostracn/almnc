"""The first run after the rename moves ~/.almanac to ~/.almnc, once, with a backup of the old folder."""
import contextlib
import io
import os
import tempfile
import threading
import unittest
from pathlib import Path

from unittest import mock

from getalmnc import config, migrate
from getalmnc.memory import Memory, SCHEMA
from getalmnc.project import Projects
from getalmnc.store import State, Store


class FakeHome(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="almnc-migrate-"))
        self.saved = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE", "ALMNC_HOME")}
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(self.base)
        os.environ.pop("ALMNC_HOME", None)

    def tearDown(self):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def old(self, files):
        root = self.base / ".almanac"
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text, encoding="utf-8")
        return root

    def tree(self, root):
        return {str(p.relative_to(root)).replace(os.sep, "/"): p.read_text(encoding="utf-8")
                for p in sorted(root.rglob("*")) if p.is_file()}

    def backups(self):
        return sorted(p for p in self.base.glob(".almanac.bak-*"))


class OldFolderOnly(FakeHome):
    def test_moves_and_keeps_a_backup(self):
        files = {"config.json": "{}", "sub/almnc.db": "db"}
        self.old(files)
        with contextlib.redirect_stderr(io.StringIO()):
            config.home()
        new = self.base / ".almnc"
        self.assertEqual(self.tree(new), files)
        self.assertFalse((self.base / ".almanac").exists())
        backups = self.backups()
        self.assertEqual(len(backups), 1)
        self.assertEqual(self.tree(backups[0]), files)

    def test_names_both_paths_on_stderr(self):
        self.old({"config.json": "{}"})
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            config.home()
        self.assertIn(".almanac", err.getvalue())
        self.assertIn(".almnc", err.getvalue())


class BothFoldersExist(FakeHome):
    def test_nothing_changes(self):
        old = self.old({"config.json": "old"})
        new = self.base / ".almnc"
        new.mkdir()
        (new / "config.json").write_text("new", encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            config.home()
        self.assertEqual(self.tree(old), {"config.json": "old"})
        self.assertEqual(self.tree(new), {"config.json": "new"})
        self.assertEqual(self.backups(), [])
        self.assertEqual(err.getvalue(), "")


class RunTwice(FakeHome):
    def test_second_run_is_a_no_op(self):
        self.old({"config.json": "{}"})
        with contextlib.redirect_stderr(io.StringIO()):
            config.home()
        before = sorted(p.name for p in self.base.iterdir())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            config.home()
        self.assertEqual(sorted(p.name for p in self.base.iterdir()), before)
        self.assertEqual(err.getvalue(), "")


class AlmncHomeSet(FakeHome):
    def test_no_migration_when_almnc_home_is_set(self):
        old = self.old({"config.json": "{}"})
        custom = self.base / "custom"
        os.environ["ALMNC_HOME"] = str(custom)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(config.home(), custom)
        self.assertTrue(old.exists())
        self.assertFalse((self.base / ".almnc").exists())
        self.assertEqual(self.backups(), [])


class ProjectAlias(FakeHome):
    def seed(self):
        old = self.base / ".almanac"
        old.mkdir()
        store = Store(old / "almanac.db", schema=SCHEMA)
        Projects(store)
        store.db.execute("insert into convo (lane, session, project, started, updated) values ('a', 's', ?, 1, 1)",
                         (migrate.OLD_KEY,))
        store.db.execute("insert into convo (lane, session, project, started, updated) values ('b', 's', 'git:github.com/other/thing', 1, 1)")
        store.db.execute("insert into project (key, name, root, first_seen, last_seen) values (?, 'almanac', '', 1, 1)",
                         (migrate.OLD_KEY,))
        store.db.execute("insert into project (key, name, root, first_seen, last_seen) values ('git:github.com/other/thing', 'thing', '', 1, 1)")
        store.close()

    def convos(self, store, key):
        return [r["lane"] for r in store.run("select lane from convo where project = ?", (key,))]

    def test_new_key_resolves_to_old_rows_and_other_project_is_untouched(self):
        self.seed()
        with contextlib.redirect_stderr(io.StringIO()):
            config.home()
        store = Store(self.base / ".almnc" / "almnc.db", schema=SCHEMA)
        projects = Projects(store)
        self.assertEqual(projects.resolve(migrate.NEW_KEY), migrate.OLD_KEY)
        self.assertEqual(self.convos(store, projects.resolve(migrate.NEW_KEY)), ["a"])
        self.assertEqual(self.convos(store, "git:github.com/other/thing"), ["b"])
        row = store.run("select name, alias_of from project where key = ?", (migrate.NEW_KEY,))[0]
        self.assertEqual((row["name"], row["alias_of"]), ("almnc", migrate.OLD_KEY))
        store.close()

    def test_second_run_changes_nothing_in_the_database(self):
        self.seed()
        with contextlib.redirect_stderr(io.StringIO()):
            config.home()
        before = sorted(p.name for p in (self.base / ".almnc").iterdir())
        with contextlib.redirect_stderr(io.StringIO()):
            migrate.alias_project(self.base / ".almnc" / "almnc.db")
        store = Store(self.base / ".almnc" / "almnc.db", schema=SCHEMA)
        self.assertEqual(store.run("select count(*) as n from project where key = ?", (migrate.NEW_KEY,))[0]["n"], 1)
        store.close()
        self.assertEqual(sorted(p.name for p in (self.base / ".almnc").iterdir()), before)


class MoveFails(FakeHome):
    def test_failed_rename_leaves_old_folder_and_no_new_one(self):
        old = self.old({"config.json": "{}", "almanac.db": "db"})
        err = io.StringIO()
        with mock.patch.object(Path, "rename", side_effect=OSError("locked")),                 contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as caught:
                config.home()
        self.assertNotEqual(caught.exception.code, 0)
        self.assertFalse((self.base / ".almnc").exists())
        self.assertEqual(self.tree(old), {"config.json": "{}", "almanac.db": "db"})
        self.assertIn("Stop the running almanac proxy", err.getvalue())

    def test_failed_rename_run_twice_leaves_no_backups(self):
        self.old({"config.json": "{}"})
        for _ in range(2):
            with mock.patch.object(Path, "rename", side_effect=OSError("locked")),                     contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    config.home()
            self.assertEqual(self.backups(), [])

    def test_copy_failure_after_another_process_migrated_keeps_the_new_folder(self):
        old = self.old({"config.json": "{}"})
        new = self.base / ".almnc"

        def other_process_wins(src, dst, *args, **kwargs):
            old.rename(new)
            raise OSError("source vanished")

        with mock.patch.object(migrate.shutil, "copytree", side_effect=other_process_wins),                 contextlib.redirect_stderr(io.StringIO()):
            try:
                config.home()
            except SystemExit:
                pass
        self.assertEqual(self.tree(new), {"config.json": "{}"})


class LockHandling(FakeHome):
    def lock(self):
        path = self.base / migrate.LOCK_NAME
        path.write_text("", encoding="utf-8")
        return path

    def test_stale_lock_is_cleared_and_migration_happens(self):
        files = {"config.json": "{}"}
        self.old(files)
        lock = self.lock()
        os.utime(lock, (1, 1))
        with mock.patch.object(migrate, "LOCK_WAIT_SECONDS", 0.2), contextlib.redirect_stderr(io.StringIO()):
            config.home()
        self.assertEqual(self.tree(self.base / ".almnc"), files)
        self.assertFalse((self.base / ".almanac").exists())
        self.assertFalse(lock.exists())

    def test_live_lock_held_past_the_wait_exits_without_creating_home(self):
        files = {"config.json": "{}"}
        old = self.old(files)
        lock = self.lock()
        err = io.StringIO()
        with mock.patch.object(migrate, "LOCK_WAIT_SECONDS", 0.2), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as caught:
                config.home()
        self.assertNotEqual(caught.exception.code, 0)
        self.assertFalse((self.base / ".almnc").exists())
        self.assertEqual(self.tree(old), files)
        self.assertTrue(lock.exists())
        self.assertIn(migrate.LOCK_NAME, err.getvalue())


class Concurrent(FakeHome):
    def test_two_threads_migrate_once(self):
        self.old({"config.json": "{}"})
        new = self.base / ".almnc"
        errors = []

        def run():
            try:
                migrate.move_legacy(new)
            except SystemExit:
                errors.append("exit")
            except BaseException as err:
                errors.append(repr(err))

        with contextlib.redirect_stderr(io.StringIO()):
            threads = [threading.Thread(target=run) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(self.tree(new), {"config.json": "{}"})
        self.assertFalse((self.base / ".almanac").exists())
        self.assertLessEqual(len(errors), 1)
        self.assertTrue(all(e == "exit" for e in errors))
        self.assertEqual(len(self.backups()), 1)


if __name__ == "__main__":
    unittest.main()


class DropPlaybooksTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="almnc-pb-"))
        (self.root / "playbooks").mkdir()
        (self.root / "playbooks" / "weekly.json").write_text("{}", encoding="utf-8")
        (self.root / "auto.json").write_text("{}", encoding="utf-8")
        (self.root / "auto.key").write_text("k", encoding="utf-8")
        (self.root / "keep.txt").write_text("keep", encoding="utf-8")
        self.store = Store(self.root / "a.db")
        self.addCleanup(self.store.close)
        self.memory = Memory(self.store, State(self.root / "state.db"))
        state = self.memory.state
        for key in ("playbook:lane:1:ab", "playbooknudge:lane:1", "playbookskip:lane:1", "playbookroute:lane:1:x",
                    "playbooktaken:lane:1:n", "playbookfacts:lane:1"):
            state.put(key, 1)
        state.put("lesson:coder", [{"cause": "c", "sign": "s"}])

    def test_the_playbook_data_is_removed_and_the_rest_kept(self):
        removed = migrate.drop_playbooks(self.memory, self.root)
        self.assertFalse((self.root / "playbooks").exists())
        self.assertFalse((self.root / "auto.json").exists())
        self.assertFalse((self.root / "auto.key").exists())
        self.assertTrue((self.root / "keep.txt").exists())
        self.assertEqual(self.memory.state.scan("playbook:", "playbooknudge:", "playbookskip:", "playbookroute:",
                                                "playbooktaken:", "playbookfacts:"), {})
        self.assertEqual(self.memory.state.get("lesson:coder"), [{"cause": "c", "sign": "s"}])
        self.assertTrue(removed)

    def test_a_second_run_removes_nothing(self):
        migrate.drop_playbooks(self.memory, self.root)
        self.assertFalse(migrate.drop_playbooks(self.memory, self.root))
