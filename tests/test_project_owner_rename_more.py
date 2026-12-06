"""Inspector regression tests: a renamed GitHub owner keeps its project for name lookups, non-ASCII folders and
inspector verdicts, not only for `Projects.see`. Run: python -m unittest tests.test_project_owner_rename_more"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from getalmnc import project  # noqa: E402
from getalmnc.project import Projects  # noqa: E402
from getalmnc.store import Store  # noqa: E402


def write_remote(repo, url):
    (repo / ".git" / "config").write_text(f'[remote "origin"]\n\turl = {url}\n')
    project._roots.clear()


class OwnerRenameMore(unittest.TestCase):
    def make(self, folder):
        base = Path(tempfile.mkdtemp()) / folder
        repo = base / "repo"
        (repo / ".git").mkdir(parents=True)
        store = Store(base / "almnc.db")
        self.addCleanup(store.close)
        return repo, Projects(store)

    def test_project_is_still_found_by_name_after_the_owner_rename(self):
        repo, projects = self.make("plain")
        write_remote(repo, "https://github.com/old/repo.git")
        old = projects.see(str(repo))
        write_remote(repo, "https://github.com/new/repo.git")
        self.assertEqual(projects.see(str(repo)), old)
        # `almnc memory search --project repo` and the MCP `project` argument go through find()
        self.assertEqual(projects.find("repo"), old)

    def test_carry_over_works_under_a_folder_with_a_non_ascii_capital(self):
        repo, projects = self.make("\u00d6mer")  # an uppercase non-ASCII letter, as in C:/Users/<name>
        write_remote(repo, "https://github.com/old/repo.git")
        old = projects.see(str(repo))
        write_remote(repo, "https://github.com/new/repo.git")
        self.assertEqual(projects.see(str(repo)), old)


class OwnerRenameVerdict(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.home.cleanup)
        patcher = mock.patch.dict(os.environ, {"ALMNC_HOME": self.home.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_verdict_from_the_renamed_repo_reaches_the_attempts_of_its_project(self):
        from getalmnc import inspection, layers
        from getalmnc.memory import Memory
        repo = Path(self.home.name) / "work" / "repo"
        (repo / ".git").mkdir(parents=True)
        store = Store(Path(self.home.name) / "almnc.db")
        memory = Memory(store)
        write_remote(repo, "https://github.com/old/repo.git")
        memory.projects.see(str(repo))
        write_remote(repo, "https://github.com/new/repo.git")
        key = memory.projects.see(str(repo))  # what a conversation in this repo is filed under
        with store.lock:
            attempt = layers._attempt(store, "feature", "builder-session", 0, key, time.time())
        store.close()
        report = {"verdict": "FAIL", "findings": [], "runs": [{"command": "python -m unittest", "exit": 1, "output": "FAILED"}]}
        with mock.patch.object(inspection, "changed_files", return_value=[]):
            filed = inspection.file_layers({"session_id": "inspector-session"}, report, "f" * 40, "e" * 40, str(repo))
        self.assertIn(attempt, filed["attempts"])


if __name__ == "__main__":
    unittest.main()
