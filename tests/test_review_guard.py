import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = os.path.join(os.path.dirname(__file__), "..", "src", "getalmnc", "bundle", "guard", "scripts")


class ReviewsFolderGuard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "almhome"
        self.reviews = self.home / "reviews"

    def pre_tool(self, tool, tool_input, agent_type=None, cwd=None):
        payload = {"tool_name": tool, "tool_input": tool_input}
        if cwd:
            payload["cwd"] = str(cwd)
        if agent_type:
            payload["agent_type"] = agent_type
        env = dict(os.environ, ALMNC_HOME=str(self.home))
        done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "pre_tool.py")], input=json.dumps(payload),
                              capture_output=True, text=True, env=env)
        return done.returncode, done.stderr

    def blocked(self, tool, tool_input, agent_type=None, cwd=None):
        code, err = self.pre_tool(tool, tool_input, agent_type, cwd)
        self.assertEqual(code, 2, (tool, tool_input, err))
        self.assertIn("reviews", err)

    def test_write_and_edit_into_the_reviews_folder_are_blocked(self):
        target = str(self.reviews / ("b" * 40))
        self.blocked("Write", {"file_path": target, "content": "{}"})
        self.blocked("Edit", {"file_path": target, "old_string": "a", "new_string": "b"})
        self.blocked("MultiEdit", {"file_path": target, "edits": [{"old_string": "a", "new_string": "b"}]})
        self.blocked("Write", {"file_path": target.replace("\\", "/"), "content": "{}"})

    def test_dot_dot_relative_paths_and_notebook_edits_are_blocked(self):
        sha = "b" * 40
        self.blocked("Write", {"file_path": str(self.home / "x" / ".." / "reviews" / sha), "content": "{}"})
        self.blocked("Write", {"file_path": os.path.join("..", "reviews", sha), "content": "{}"}, cwd=self.home / "sub")
        self.blocked("Edit", {"file_path": os.path.join("reviews", sha), "old_string": "a", "new_string": "b"}, cwd=self.home)
        self.blocked("NotebookEdit", {"notebook_path": str(self.reviews / sha), "new_source": "x"})

    def test_bash_dot_dot_into_the_reviews_folder_is_blocked(self):
        self.blocked("Bash", {"command": f"echo x > {str(self.home).replace(chr(92), '/')}/foo/../reviews/y"})

    def test_bash_naming_the_reviews_folder_is_blocked(self):
        for command in (f"echo pass > {self.reviews / ('b' * 40)}",
                        f"rm {str(self.reviews).replace(chr(92), '/')}/*",
                        "echo {} > ~/.almnc/reviews/" + "b" * 40,
                        "cp x $HOME/.almnc/reviews/y",
                        "echo x > $ALMNC_HOME/reviews/y"):
            self.blocked("Bash", {"command": command})
        self.blocked("PowerShell", {"command": r"Set-Content C:\Users\x\.almnc\reviews\y pass"})

    def test_the_block_applies_to_every_agent(self):
        for agent in (None, "almnc:builder", "almnc:reviewer", "almnc:inspector"):
            self.blocked("Bash", {"command": f"echo pass > {self.reviews / 'x'}"}, agent)
            self.blocked("Write", {"file_path": str(self.reviews / "x"), "content": "{}"}, agent)

    def test_red_check_and_other_paths_are_still_allowed(self):
        self.assertEqual(self.pre_tool("Bash", {"command": "almnc red-check " + "a" * 40},
                                       agent_type="almnc:verifier")[0], 0)
        for tool, tool_input in (("Bash", {"command": "git status"}),
                                 ("Bash", {"command": "echo hi > ~/.almnc/notes.txt"}),
                                 ("Write", {"file_path": str(self.home / "other" / "x"), "content": "x"}),
                                 ("Write", {"file_path": "C:/work/reviews/notes.md", "content": "x"})):
            self.assertEqual(self.pre_tool(tool, tool_input)[0], 0, (tool, tool_input))


if __name__ == "__main__":
    unittest.main()
