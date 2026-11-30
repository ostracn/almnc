import json
import os
import subprocess
import sys
import unittest

SCRIPTS = os.path.join(os.path.dirname(__file__), "..", "src", "getalmanac", "bundle", "guard", "scripts")


def run(tool, command, agent_type=None):
    payload = {"tool_name": tool, "tool_input": {"command": command}}
    if agent_type:
        payload["agent_type"] = agent_type
    return run_raw(json.dumps(payload))


def run_raw(text, script="suite_guard.py"):
    done = subprocess.run([sys.executable, os.path.join(SCRIPTS, script)], input=text, capture_output=True, text=True)
    return done.returncode, done.stdout, done.stderr


class SuiteGuard(unittest.TestCase):
    def test_full_suite_runs_are_blocked(self):
        for command in ("python -m unittest discover -s tests", "pytest", "python -m pytest -q"):
            code, _, err = run("Bash", command)
            self.assertEqual(code, 2, command)
            self.assertIn("CI", err)

    def test_targeted_test_runs_are_allowed(self):
        for command in ("python -m unittest test_accounts test_swarm", "pytest tests/test_x.py",
                        "pytest tests/test_x.py::T::test_a"):
            self.assertEqual(run("Bash", command)[0], 0, command)

    def test_pr_merge_asks_for_permission(self):
        code, out, _ = run("Bash", "gh pr merge 170 --merge")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertIn("permissionDecision", json.dumps(data))
        self.assertIn("ask", json.dumps(data))

    def test_inspect_merge_is_allowed(self):
        code, out, _ = run("Bash", "almanac inspect-merge review x#1")
        self.assertEqual(code, 0)
        self.assertEqual(out, "")

    def test_builder_bypasses_every_rule(self):
        for command in ("python -m unittest discover -s tests", "pytest", "gh pr merge 170 --merge",
                        "almanac inspect-merge review x#1"):
            self.assertEqual(run("Bash", command, agent_type="almanac:builder")[0], 0, command)

    def test_bad_input_is_allowed(self):
        self.assertEqual(run_raw("not json")[0], 0)

    def test_pre_tool_asks_before_pr_merge(self):
        payload = {"tool_name": "Bash", "tool_input": {"command": "gh pr merge 170 --merge"}}
        code, out, _ = run_raw(json.dumps(payload), script="pre_tool.py")
        self.assertEqual(code, 0)
        self.assertIn("ask", json.dumps(json.loads(out)))


if __name__ == "__main__":
    unittest.main()
