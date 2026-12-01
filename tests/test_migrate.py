"""The first run after the rename moves ~/.almanac to ~/.almnc, once, with a backup of the old folder."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path

from getalmnc import config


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


if __name__ == "__main__":
    unittest.main()
