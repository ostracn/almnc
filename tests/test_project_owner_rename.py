"""Renaming a GitHub owner keeps a repository's memory (the remote URL is the project key)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from getalmnc import project  # noqa: E402
from getalmnc.project import Projects  # noqa: E402
from getalmnc.store import Store  # noqa: E402


class OwnerRename(unittest.TestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp())
        self.repo = base / "repo"
        (self.repo / ".git").mkdir(parents=True)
        self.projects = Projects(Store(base / "almnc.db"))

    def remote(self, url):
        (self.repo / ".git" / "config").write_text(f'[remote "origin"]\n\turl = {url}\n')
        project._roots.clear()
        return self.projects.see(str(self.repo))

    def test_new_owner_resolves_to_the_old_project(self):
        old = self.remote("https://github.com/old/repo.git")
        self.assertEqual(old, "git:github.com/old/repo")
        self.assertEqual(self.remote("https://github.com/new/repo.git"), old)

    def test_a_different_repo_in_the_same_folder_is_not_merged(self):
        self.remote("https://github.com/old/repo.git")
        self.assertEqual(self.remote("https://github.com/new/other.git"), "git:github.com/new/other")


if __name__ == "__main__":
    unittest.main()
