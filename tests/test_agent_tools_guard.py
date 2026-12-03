import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BUNDLE = Path(__file__).resolve().parent.parent / "src" / "getalmnc" / "bundle"
SCRIPTS = BUNDLE / "guard" / "scripts"
AGENTS = BUNDLE / "almnc" / "agents"
DATA = SCRIPTS / "agent_tools.json"
WRITERS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
READ_ONLY = ("reviewer", "inspector", "surveyor", "explore", "verifier")


def run(tool, tool_input, agent_type=None, agent_id=None, data=None, script="agent_tools_guard.py"):
    payload = {"tool_name": tool, "tool_input": tool_input, "cwd": tempfile.gettempdir()}
    if agent_type:
        payload["agent_type"] = agent_type
    if agent_id:
        payload["agent_id"] = agent_id
    env = dict(os.environ)
    if data:
        env["ALMNC_AGENT_TOOLS"] = str(data)
    if not (SCRIPTS / script).exists():
        raise FileNotFoundError(SCRIPTS / script)
    done = subprocess.run([sys.executable, str(SCRIPTS / script)], input=json.dumps(payload),
                          capture_output=True, text=True, env=env, cwd=tempfile.gettempdir())
    return done.returncode, done.stderr


def edit(path="notes.txt"):
    return {"file_path": str(Path(tempfile.gettempdir()) / path), "old_string": "a", "new_string": "b"}


def frontmatter_tools(path):
    match = re.search(r"^tools:\s*(.+)$", path.read_text(encoding="utf-8"), re.M)
    return [name.strip() for name in match.group(1).split(",")]


class AgentToolsGuard(unittest.TestCase):
    def test_the_data_file_lists_every_bundled_agent_with_its_frontmatter_tools(self):
        agents = json.loads(DATA.read_text(encoding="utf-8"))["agents"]
        for path in AGENTS.glob("*.md"):
            self.assertEqual(agents[path.stem]["tools"], frontmatter_tools(path), path.stem)

    def test_no_read_only_agent_is_listed_with_a_write_tool(self):
        agents = json.loads(DATA.read_text(encoding="utf-8"))["agents"]
        for name in READ_ONLY:
            self.assertFalse(set(WRITERS) & set(agents[name]["tools"]), name)

    def test_a_read_only_agent_is_denied_every_write_tool(self):
        for name in READ_ONLY:
            for tool in WRITERS:
                code, err = run(tool, edit(), agent_type=name)
                self.assertEqual(code, 2, (name, tool))
                self.assertIn(name, err)

    def test_the_agent_type_matches_with_the_plugin_prefix_and_in_any_case(self):
        for agent_type in ("almnc:reviewer", "ALMNC:Reviewer", "REVIEWER"):
            self.assertEqual(run("Edit", edit(), agent_type=agent_type)[0], 2, agent_type)

    def test_an_agent_removed_from_the_list_is_not_checked(self):
        data = Path(tempfile.mkdtemp(prefix="almnc-agents-")) / "agent_tools.json"
        data.write_text(json.dumps({"never": ["git push"], "agents": {"builder": {"tools": ["Edit", "Write"]}}}))
        self.assertEqual(run("Edit", edit(), agent_type="reviewer", data=data), (0, ""))
        self.assertEqual(run("Bash", {"command": "git push"}, agent_type="reviewer", data=data), (0, ""))
        self.assertEqual(run("Edit", edit(), agent_type="reviewer")[0], 2)

    def test_a_builder_may_edit_and_write(self):
        for tool in ("Edit", "Write"):
            self.assertEqual(run(tool, edit(), agent_type="almnc:builder"), (0, ""), tool)

    def test_the_lead_and_an_unlisted_agent_are_not_checked(self):
        self.assertEqual(run("Edit", edit()), (0, ""))
        self.assertEqual(run("Bash", {"command": "git push origin main"}), (0, ""))
        self.assertEqual(run("Edit", edit(), agent_type="general-purpose"), (0, ""))
        self.assertEqual(run("Bash", {"command": "git push"}, agent_type="general-purpose", agent_id="a1"), (0, ""))

    def test_no_listed_agent_may_run_gh_pr_merge_or_git_push(self):
        for name in ("builder", "reviewer", "verifier", "ALMNC:Handyman"):
            for command in ("git push", "git push origin feat/x", "GIT PUSH", "git -C x push", "gh pr merge 5",
                            "GH.EXE PR MERGE 5", "gh pr 5 merge", "bash -c 'git push'"):
                for tool in ("Bash", "PowerShell"):
                    code, err = run(tool, {"command": command}, agent_type=name)
                    self.assertEqual(code, 2, (name, command))
                    self.assertTrue(err.strip(), (name, command))

    def test_other_commands_stay_allowed_for_a_listed_agent(self):
        for command in ("git status", "git commit -m x", "gh pr view 5", "gh pr checks 5", "python -m unittest test_x"):
            self.assertEqual(run("Bash", {"command": command}, agent_type="builder"), (0, ""), command)

    def test_bad_input_is_allowed(self):
        self.assertTrue((SCRIPTS / "agent_tools_guard.py").exists())
        done = subprocess.run([sys.executable, str(SCRIPTS / "agent_tools_guard.py")], input="not json",
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0)


class DispatcherWiring(unittest.TestCase):
    def test_pre_tool_denies_a_reviewer_edit_and_a_sub_agent_push_but_not_the_lead(self):
        self.assertEqual(run("Edit", edit(), agent_type="almnc:reviewer", script="pre_tool.py")[0], 2)
        self.assertEqual(run("Bash", {"command": "git push"}, agent_type="almnc:builder", script="pre_tool.py")[0], 2)
        self.assertEqual(run("Edit", edit(), script="pre_tool.py"), (0, ""))
        self.assertEqual(run("Edit", edit(), agent_type="almnc:builder", script="pre_tool.py"), (0, ""))


if __name__ == "__main__":
    unittest.main()
