import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = os.path.join(os.path.dirname(__file__), "..", "src", "getalmnc", "bundle", "guard", "scripts")


BACKGROUND = "Run tests in the background (run_in_background: true)"


def run(tool, command, agent_type=None, background=None):
    payload = {"tool_name": tool, "tool_input": {"command": command}}
    if background is not None:
        payload["tool_input"]["run_in_background"] = background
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
            self.assertEqual(run("Bash", command, agent_type="almnc:builder", background=True)[0], 0, command)

    def test_foreground_test_runs_are_blocked(self):
        for tool in ("Bash", "PowerShell"):
            for agent in ("almnc:builder",):
                for command in ("PYTHONPATH=src python -m unittest tests.test_cloud", "pytest tests/test_x.py",
                                "py -m unittest test_x", "python -m pytest tests/test_x.py"):
                    code, _, err = run(tool, command, agent_type=agent, background=False)
                    self.assertEqual(code, 2, command)
                    self.assertIn(BACKGROUND, err)
                    self.assertEqual(run(tool, command, agent_type=agent)[0], 2, command)

    def test_background_test_runs_are_allowed(self):
        for agent in ("almnc:builder",):
            for command in ("PYTHONPATH=src python -m unittest tests.test_cloud", "pytest tests/test_x.py"):
                self.assertEqual(run("Bash", command, agent_type=agent, background=True)[0], 0, command)

    def test_full_suite_stays_blocked_in_the_background(self):
        code, _, err = run("Bash", "python -m unittest discover", background=True)
        self.assertEqual(code, 2)
        self.assertIn("CI", err)
        self.assertNotIn(BACKGROUND, err)

    def test_non_test_commands_in_the_foreground_are_allowed(self):
        self.assertEqual(run("Bash", "git status", background=False)[0], 0)

    def test_bare_and_spaced_discovery_is_blocked(self):
        for command in ("python -m unittest", "py -m unittest -v", "python -m unittest   discover",
                        "cd tests && python -m unittest -v", "rtk python -m unittest", "python -m unittest -k name",
                        "python -m unittest -v -k name"):
            self.assertEqual(run("Bash", command)[0], 2, command)

    def test_upper_case_env_and_timeout_value_flags_do_not_hide_the_full_suite(self):
        for command in ("env -U X pytest", "ENV -U X A=1 python -m unittest", "timeout -K 3 9 pytest",
                        "timeout -S KILL 9 pytest"):
            code, _, err = run("Bash", command)
            self.assertEqual(code, 2, command)
            self.assertIn("CI", err)

    def test_upper_case_and_exe_wrappers_do_not_hide_the_full_suite(self):
        for command in ("RTK pytest", "Env X=1 pytest", "timeout.exe 5 pytest", "RTK Bypass python -m unittest",
                        "TIMEOUT.EXE 5 ENV.EXE X=1 pytest"):
            code, _, err = run("Bash", command)
            self.assertEqual(code, 2, command)
            self.assertIn("CI", err)

    def test_env_prefixes_and_wrappers_do_not_hide_the_full_suite(self):
        for command in ("PYTHONPATH=src python -m unittest discover -s tests",
                        "PYTHONPATH=src timeout 580 python -m unittest discover",
                        "env PYTHONPATH=src python -m pytest",
                        "cd x && PYTHONPATH=src python -m unittest discover",
                        "timeout -s KILL 9 env -u X A=1 rtk bypass python -m unittest"):
            code, _, err = run("Bash", command)
            self.assertEqual(code, 2, command)
            self.assertIn("CI", err)

    def test_full_suite_is_blocked_in_sub_agents(self):
        for command in ("python -m unittest discover", "pytest -q", "PYTHONPATH=src python -m unittest"):
            code, _, err = run("Bash", command, agent_type="almnc:builder")
            self.assertEqual(code, 2, command)
            self.assertIn("CI", err)

    def test_targeted_tests_stay_allowed_in_sub_agents_and_main_thread(self):
        for agent in ("almnc:builder",):
            self.assertEqual(run("Bash", "PYTHONPATH=src python -m unittest tests.test_cloud", agent_type=agent,
                                 background=True)[0], 0)
        code, out, _ = run("Bash", "gh pr merge 1", agent_type="almnc:builder")
        self.assertEqual((code, out), (0, ""))

    def test_unittest_k_with_a_module_is_allowed(self):
        self.assertEqual(run("Bash", "python -m unittest test_x -k name", agent_type="almnc:builder", background=True)[0], 0)

    def test_targeted_pytest_is_allowed(self):
        for command in ("pytest -k name", "pytest tests", "pytest tests\\test_x.py", "pytest -q -m slow",
                        "python -m pytest tests/test_x.py"):
            self.assertEqual(run("Bash", command, agent_type="almnc:builder", background=True)[0], 0, command)
        self.assertEqual(run("Bash", "pytest -q -x", agent_type="almnc:builder")[0], 2)

    def test_mentions_are_not_commands(self):
        for command in ('git commit -m "unittest discover"', 'grep "gh pr merge" x',
                        'echo "python -m unittest; pytest"',
                        "git commit -m 'run gh pr merge; python -m unittest'"):
            code, out, _ = run("Bash", command)
            self.assertEqual((code, out), (0, ""), command)

    def test_commands_after_operators_are_still_checked(self):
        self.assertNotIn("ask", run("Bash", "cd x && gh pr merge 1")[1])
        self.assertNotIn("ask", run("Bash", "rtk gh pr merge 1")[1])
        self.assertEqual(run("Bash", "git status; python -m unittest discover")[0], 2)

    def test_pr_merge_asks_for_permission(self):
        self.assertEqual(run("Bash", "gh pr merge 170 --merge"), (0, "", ""))

    def test_builder_bypasses_every_rule(self):
        for command in ("gh pr merge 170 --merge",):
            self.assertEqual(run("Bash", command, agent_type="almnc:builder")[0], 0, command)

    def test_bad_input_is_allowed(self):
        self.assertEqual(run_raw("not json")[0], 0)

    def test_pre_tool_blocks_pr_merge(self):
        payload = {"tool_name": "Bash", "tool_input": {"command": "gh pr merge 170 --merge"}}
        code, _, err = run_raw(json.dumps(payload), script="pre_tool.py")
        self.assertEqual(code, 2)
        self.assertIn("almnc ci-merge", err)


class LeadDoesNotSelfCheck(unittest.TestCase):
    def test_main_thread_test_and_red_check_commands_are_denied(self):
        for tool in ("Bash", "PowerShell"):
            for command in ("PYTHONPATH=src python -m unittest tests.test_cloud", "pytest tests/test_x.py",
                            "almnc red-check main", "rtk almnc red-check origin/main", "cd x && almnc red-check main"):
                for background in (None, True):
                    code, _, err = run(tool, command, background=background)
                    self.assertEqual(code, 2, command)
                    self.assertIn("almnc:verifier", err)

    def test_sub_agents_may_run_tests_and_red_check(self):
        for agent in ("almnc:verifier", "almnc:builder", "almnc:architect"):
            for command in ("PYTHONPATH=src python -m unittest tests.test_cloud", "almnc red-check main"):
                self.assertEqual(run("Bash", command, agent_type=agent, background=True)[0], 0, command)

    def test_other_main_thread_commands_are_allowed(self):
        for command in ("git status", "almnc doctor", 'git commit -m "almnc red-check"', 'echo "python -m unittest"'):
            self.assertEqual(run("Bash", command)[0], 0, command)


class PrCreateNeedsReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.repo = Path(tmp.name) / "repo"
        self.repo.mkdir()
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(self.repo)]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        self.sha = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()

    def create(self, command, cwd=None, agent_type=None):
        payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd or self.repo)}
        if agent_type:
            payload["agent_type"] = agent_type
        env = dict(os.environ, ALMNC_HOME=str(self.home))
        done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "suite_guard.py")], input=json.dumps(payload),
                              capture_output=True, text=True, env=env)
        return done.returncode, done.stderr

    def record(self, sha, suffix=".red"):
        (self.home / "reviews").mkdir(parents=True, exist_ok=True)
        (self.home / "reviews" / (sha + suffix)).write_text("red")

    def test_head_without_a_red_record_blocks_pr_create(self):
        for command in ("gh pr create --fill", "git push && gh pr create", "rtk gh pr create -t x"):
            code, err = self.create(command)
            self.assertEqual(code, 2, command)
            self.assertIn("red-check", err)

    def test_red_record_allows_pr_create_without_a_review_pass(self):
        self.record(self.sha)
        self.assertEqual(self.create("gh pr create --fill")[0], 0)

    def test_a_review_pass_alone_no_longer_allows_pr_create(self):
        self.record(self.sha, "")
        code, err = self.create("gh pr create --fill")
        self.assertEqual(code, 2)
        self.assertIn("red-check", err)

    def test_a_record_for_another_head_does_not_count(self):
        self.record("0" * 40)
        self.assertEqual(self.create("gh pr create")[0], 2)

    def test_only_command_position_and_main_thread_are_checked(self):
        self.assertEqual(self.create("echo gh pr create")[0], 0)
        self.assertEqual(self.create("gh pr create", agent_type="almnc:builder")[0], 0)

    def other_repo(self):
        other = self.home.parent / "other"
        other.mkdir()
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(other)]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "y"], check=True)
        return other

    def test_cd_into_a_reviewed_worktree_allows_pr_create(self):
        self.record(self.sha)
        other = self.other_repo()
        command = f'cd "{self.repo.as_posix()}" && gh pr create --fill'
        self.assertEqual(self.create(command, cwd=other)[0], 0)

    def test_cd_into_an_unreviewed_worktree_blocks_pr_create(self):
        self.record(self.sha)
        other = self.other_repo()
        command = f'cd "{other.as_posix()}" && gh pr create --fill'
        self.assertEqual(self.create(command)[0], 2)

    def test_heredoc_body_is_not_a_command(self):
        command = "python - <<'EOF'\nx = 'cd a && gh pr create'\nEOF"
        self.assertEqual(self.create(command)[0], 0)

    def test_fails_open_outside_a_repository(self):
        self.assertEqual(self.create("gh pr create", cwd=self.home.parent)[0], 0)


class SuiteGuardAudit(unittest.TestCase):
    def test_exe_and_upper_case_interpreters_still_count_as_whole_suite_runs(self):
        for command in ("python.exe -m unittest discover -s tests", "py.exe -m pytest", "PYTHON -M UNITTEST DISCOVER",
                        "Pytest", "C:\\Python\\python.exe -m pytest -q"):
            self.assertEqual(run("Bash", command)[0], 2, command)

    def test_runner_options_with_a_value_do_not_count_as_a_test_path(self):
        for command in ("pytest -n auto", "pytest --maxfail 1", "python -m pytest -n 4 -q", "pytest --maxfail=1"):
            code, _, err = run("Bash", command, agent_type="almnc:builder", background=True)
            self.assertEqual(code, 2, command)
            self.assertIn("full suite", err, command)

    def test_a_named_test_path_after_an_option_with_a_value_is_still_targeted(self):
        for command in ("pytest -n auto tests/test_x.py", "pytest --maxfail 1 tests/test_x.py"):
            self.assertEqual(run("Bash", command, agent_type="almnc:builder", background=True)[0], 0, command)

    def test_the_guard_no_longer_asks_about_pr_merge(self):
        self.assertEqual(run("Bash", "gh pr merge 170 --merge"), (0, "", ""))
        self.assertEqual(run("Bash", "GH.EXE PR MERGE 170"), (0, "", ""))

    def test_a_windows_cd_target_keeps_its_backslashes(self):
        for command in ("cd C:\\x\\y && python -m unittest discover", "CD C:\\x\\y; PYTEST"):
            self.assertEqual(run("Bash", command)[0], 2, command)


if __name__ == "__main__":
    unittest.main()
