import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "src" / "getalmnc" / "bundle" / "guard" / "scripts"
DELEGATE = "The lead does not edit code or tests. Dispatch almnc:architect (plan/tests/debug), almnc:builder (one file, from a brief), or almnc:handyman (mechanical edits)."


class LeadDelegates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "tests").mkdir()
        (self.repo / ".git").write_text("gitdir: elsewhere")
        self.scratch = Path(tmp.name) / "scratch"
        self.scratch.mkdir()

    def pre_tool(self, tool, tool_input, agent_type=None):
        payload = {"tool_name": tool, "tool_input": tool_input, "cwd": str(self.repo)}
        if agent_type:
            payload["agent_type"] = agent_type
        done = subprocess.run([sys.executable, str(SCRIPTS / "pre_tool.py")], input=json.dumps(payload),
                              capture_output=True, text=True)
        return done.returncode, done.stderr

    def edit(self, path):
        return {"file_path": str(path), "old_string": "a", "new_string": "b"}

    def test_lead_edit_in_src_and_tests_is_denied(self):
        for path in (self.repo / "src" / "m.py", self.repo / "tests" / "test_m.py",
                     self.repo / "src" / "pkg" / "skills" / "x" / "SKILL.md"):
            code, err = self.pre_tool("Edit", self.edit(path))
            self.assertEqual((code, err.strip()), (2, DELEGATE), path)
        self.assertEqual(self.pre_tool("Write", {"file_path": str(self.repo / "src" / "n.py"), "content": "x"})[0], 2)
        self.assertEqual(self.pre_tool("NotebookEdit", {"notebook_path": str(self.repo / "tests" / "n.ipynb"), "new_source": "x"})[0], 2)

    def test_a_subagent_may_edit(self):
        for agent in ("almnc:builder", "almnc:architect", "almnc:handyman"):
            self.assertEqual(self.pre_tool("Edit", self.edit(self.repo / "src" / "m.py"), agent)[0], 0, agent)

    def test_files_outside_src_and_tests_or_outside_the_repo_are_allowed(self):
        for path in (self.scratch / "note.py", self.repo / "README.md", self.repo / "docs" / "a.md"):
            self.assertEqual(self.pre_tool("Write", {"file_path": str(path), "content": "x"})[0], 0, path)

    def test_a_relative_path_resolves_against_the_working_directory(self):
        self.assertEqual(self.pre_tool("Edit", self.edit(Path("src") / "m.py"))[0], 2)

    def test_shell_writes_into_src_and_tests_are_denied(self):
        for command in ("sed -i 's/a/b/' src/m.py", "echo x > tests/test_m.py", "echo x >> src/m.py",
                        "cat f | tee tests/t.py", "cp /tmp/x src/m.py"):
            self.assertEqual(self.pre_tool("Bash", {"command": command})[0], 2, command)

    def test_shell_reads_and_other_writes_are_allowed(self):
        for command in ("cat src/m.py", "grep -rn x src tests", "git status", "python -m json.tool x.json",
                        f"echo x > {self.scratch / 'o.txt'}", "echo x > notes.txt", "sed -i 's/a/b/' README.md"):
            self.assertEqual(self.pre_tool("Bash", {"command": command})[0], 0, command)

    def test_a_subagent_may_write_through_the_shell(self):
        self.assertEqual(self.pre_tool("Bash", {"command": "sed -i 's/a/b/' src/m.py"}, "almnc:handyman")[0], 0)

    def test_the_lead_sheet_no_longer_licenses_self_editing(self):
        text = (ROOT / "src" / "getalmnc" / "cheatsheets" / "lead.md").read_text(encoding="utf-8")
        self.assertNotIn("yourself", text.split("## Build")[1].split("\n- At once")[0])


if __name__ == "__main__":
    unittest.main()
