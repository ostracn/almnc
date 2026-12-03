import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = os.path.join(os.path.dirname(__file__), "..", "src", "getalmnc", "bundle", "guard", "scripts")
REASON = "Merge only through `almnc ci-merge PR SHA`"


def run(command, tool="Bash", cwd=None, script="merge_guard.py", agent_type=None, process_cwd=None):
    payload = {"tool_name": tool, "tool_input": {"command": command}}
    if cwd:
        payload["cwd"] = str(cwd)
    if agent_type:
        payload["agent_type"] = agent_type
    done = subprocess.run([sys.executable, os.path.join(SCRIPTS, script)], input=json.dumps(payload),
                          capture_output=True, text=True, cwd=process_cwd)
    return done.returncode, done.stderr


def make_repo(parent, name, branch):
    path = Path(parent) / name
    path.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(path)]
    subprocess.run([*git, "init", "-q", "-b", branch], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    return path


class MergeGuard(unittest.TestCase):
    def blocked(self, command, **kwargs):
        code, err = run(command, **kwargs)
        self.assertEqual(code, 2, command)
        self.assertIn(REASON, err)

    def allowed(self, command, **kwargs):
        self.assertEqual(run(command, **kwargs), (0, ""), command)

    def test_gh_pr_merge_is_blocked(self):
        for command in ("gh pr merge 5", "gh pr merge 5 --squash --admin", "rtk gh pr merge 5"):
            self.blocked(command)

    def test_gh_api_merge_endpoint_is_blocked(self):
        self.blocked("gh api -X PUT repos/o/r/pulls/5/merge")
        self.blocked("gh api repos/o/r/pulls/5/merge -f merge_method=squash --method PUT")

    def test_gh_api_other_paths_are_allowed(self):
        self.allowed("gh api repos/o/r/pulls/5")
        self.allowed("gh api repos/o/r/pulls/5/comments")

    def test_explicit_main_refspecs_are_blocked(self):
        for command in ("git push origin main", "git push origin master", "git push --force-with-lease origin main",
                        "git push origin HEAD:main", "git push origin abc123:refs/heads/main", "git push origin +main",
                        "git push -u origin feat/x main", "git push origin HEAD:refs/heads/master"):
            self.blocked(command)

    def test_other_branch_pushes_are_allowed(self):
        for command in ("git push origin feat/x", "git push --force-with-lease origin feat/x",
                        "git push -u origin HEAD:feat/main", "git push origin maintenance", "git push origin feat/x:feat/y"):
            self.allowed(command)

    def test_allowed_commands(self):
        for command in ("almnc ci-merge 5 abc123", "gh pr create --fill", "gh pr view 5",
                        "gh pr checks 5", "git status", "git merge main"):
            self.allowed(command)

    def test_compound_commands_are_checked(self):
        self.blocked("cd x && gh pr merge 5")
        self.blocked("git status; git push origin main")
        self.blocked("echo hi | gh pr merge 5")
        self.allowed("cd x && git push origin feat/x && gh pr view 5")

    def test_powershell_forms(self):
        self.blocked("gh pr merge 5", tool="PowerShell")
        self.blocked("git status; git push origin HEAD:main", tool="PowerShell")
        self.allowed("git push origin feat/x", tool="PowerShell")

    def test_agents_get_no_exemption(self):
        self.blocked("gh pr merge 5", agent_type="almnc:builder")

    def test_quoted_text_is_still_blocked(self):
        self.blocked('git commit -m "gh pr merge 5"')
        self.blocked("grep 'git push origin main' notes.txt")


class BarePush(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.on_main = make_repo(tmp.name, "m", "main")
        self.on_master = make_repo(tmp.name, "ms", "master")
        self.on_feature = make_repo(tmp.name, "f", "feat/x")
        self.plain = Path(tmp.name) / "plain"
        self.plain.mkdir()

    def test_bare_push_on_default_branch_is_blocked(self):
        for command in ("git push", "git push origin", "git push --force", "git push --force-with-lease origin",
                        "git push -u origin HEAD"):
            for repo in (self.on_main, self.on_master):
                code, err = run(command, cwd=repo)
                self.assertEqual(code, 2, (command, repo))
                self.assertIn(REASON, err)

    def test_upper_case_subcommand_and_flags_still_block_a_bare_push_on_main(self):
        for command in ("GIT PUSH", "Git Push origin", "GIT --GIT-DIR .git PUSH", "git push --REPO r origin"):
            self.assertEqual(run(command, cwd=self.on_main)[0], 2, command)
        self.assertEqual(run("GIT PUSH", cwd=self.on_feature), (0, ""))

    def test_equals_form_git_global_options_still_block_a_bare_push_on_main(self):
        for command in ("git --git-dir=.git push", "GIT --GIT-DIR=.git PUSH", "git --work-tree=. --namespace=n push",
                        "git -c=x.y=z push"):
            self.assertEqual(run(command, cwd=self.on_main)[0], 2, command)
        self.assertEqual(run("git --git-dir=.git push", cwd=self.on_feature), (0, ""))

    def test_the_raw_git_directory_pattern_is_case_insensitive(self):
        sys.path.insert(0, SCRIPTS)
        self.addCleanup(sys.path.remove, SCRIPTS)
        import merge_guard
        self.assertIsNotNone(merge_guard.RAW_GIT_DIRECTORY.search('GIT -C "x" push'))

    def test_bare_push_on_other_branch_is_allowed(self):
        for command in ("git push", "git push origin", "git push --force-with-lease"):
            self.assertEqual(run(command, cwd=self.on_feature), (0, ""), command)

    def test_cd_in_the_command_sets_the_directory(self):
        self.assertEqual(run(f'cd "{self.on_main}" && git push', cwd=self.on_feature)[0], 2)
        self.assertEqual(run(f'cd "{self.on_feature}" && git push', cwd=self.on_main), (0, ""))

    def test_git_dash_c_sets_the_directory(self):
        self.assertEqual(run(f'git -C "{self.on_main}" push', cwd=self.on_feature)[0], 2)
        self.assertEqual(run(f'git -C "{self.on_feature}" push origin', cwd=self.on_main), (0, ""))

    def test_unresolvable_directory_is_allowed(self):
        self.assertEqual(run("git push", cwd=self.plain), (0, ""))
        self.assertEqual(run(f'git -C "{self.plain / "nope"}" push', cwd=self.plain), (0, ""))
        self.assertEqual(run("git push", process_cwd=self.plain), (0, ""))

    def test_unquoted_backslash_cd_with_semicolon_is_blocked(self):
        command = f"cd {self.on_feature}; git push --force-with-lease; echo done"
        self.assertEqual(run(command, cwd=self.on_main)[0], 2)

    def test_missing_cd_target_falls_back_to_payload_cwd(self):
        self.assertEqual(run("cd /no/such/dir; git push", cwd=self.on_main)[0], 2)
        self.assertEqual(run("cd /no/such/dir; git push", cwd=self.on_feature), (0, ""))

    def test_missing_git_dash_c_target_falls_back_to_payload_cwd(self):
        self.assertEqual(run("git -C /no/such/dir push", cwd=self.on_main)[0], 2)

    def test_pre_tool_blocks_through_the_dispatcher(self):
        self.assertEqual(run("git push", cwd=self.on_main, script="pre_tool.py")[0], 2)
        self.assertEqual(run("gh pr merge 5", script="pre_tool.py")[0], 2)
        self.assertEqual(run("git push origin feat/x", script="pre_tool.py"), (0, ""))


class SlowGit(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, SCRIPTS)
        self.addCleanup(sys.path.remove, SCRIPTS)
        import merge_guard
        self.guard = merge_guard
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.on_main = make_repo(tmp.name, "m", "main")
        self.on_feature = make_repo(tmp.name, "f", "feat-x")
        self.plain = Path(tmp.name) / "plain"
        self.plain.mkdir()

    def check(self, directory):
        return self.guard.check("Bash", {"command": "git push"}, {"cwd": str(directory)})

    def timeout(self, *args, **kwargs):
        raise subprocess.TimeoutExpired("git", 5)

    def test_timeout_does_not_allow_a_push_from_main(self):
        from unittest import mock
        with mock.patch("subprocess.run", self.timeout):
            self.assertIn("almnc ci-merge", self.check(self.on_main))
            self.assertIsNone(self.check(self.on_feature))

    def test_unreadable_head_with_git_timeout_blocks(self):
        from unittest import mock
        with mock.patch("subprocess.run", self.timeout), mock.patch.object(self.guard, "_read_head", return_value=None):
            self.assertIn("almnc ci-merge", self.check(self.on_feature))

    def test_not_a_repository_is_allowed(self):
        from unittest import mock
        with mock.patch("subprocess.run", self.timeout):
            self.assertIsNone(self.check(self.plain))

    def test_worktree_head_is_read_without_git(self):
        from unittest import mock
        worktree = self.on_main.parent / "wt"
        subprocess.run(["git", "-C", str(self.on_main), "worktree", "add", "-q", "-b", "side", str(worktree)], check=True)
        with mock.patch("subprocess.run", self.timeout):
            self.assertIsNone(self.check(worktree))

    def test_git_time_stays_under_the_hook_timeout(self):
        from unittest import mock
        hooks = Path(SCRIPTS).parent / "hooks" / "hooks.json"
        hook_timeout = json.loads(hooks.read_text(encoding="utf-8"))["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"]
        seen = []

        def slow(*args, **kwargs):
            seen.append(kwargs["timeout"])
            raise subprocess.TimeoutExpired("git", kwargs["timeout"])

        command = f'cd "{self.on_feature}"; git -C "{self.on_feature}" push'
        with mock.patch("subprocess.run", slow), mock.patch.object(self.guard, "_read_head", return_value=None):
            reason = self.guard.check("Bash", {"command": command}, {"cwd": str(self.on_main)})
        self.assertIn("almnc ci-merge", reason)
        self.assertTrue(seen)
        self.assertLess(sum(seen), hook_timeout)


class DispatcherFailsClosed(unittest.TestCase):
    def pre_tool(self, command, cwd):
        payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}
        done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "pre_tool.py")], input=json.dumps(payload),
                              capture_output=True, text=True)
        return done.returncode, done.stderr

    def test_a_crash_in_the_merge_guard_blocks_a_push_or_merge(self):
        for command in ("git push", "gh pr merge 5"):
            code, err = self.pre_tool(command, 123)
            self.assertEqual(code, 2, command)
            self.assertIn("almnc ci-merge", err)

    def test_a_crash_in_the_merge_guard_allows_other_commands(self):
        self.assertEqual(self.pre_tool("git status", 123)[0], 0)


class PushFlags(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.on_main = make_repo(tmp.name, "m", "main")

    def test_pushes_that_do_not_move_main_are_allowed_from_main(self):
        for command in ("git push --tags", "git push origin --tags", "git push origin --delete feat/x",
                        "git push -n", "git push --dry-run origin", "git push -d origin feat/x"):
            self.assertEqual(run(command, cwd=self.on_main), (0, ""), command)

    def test_pushes_that_move_main_stay_blocked(self):
        for command in ("git push --follow-tags", "git push origin --delete main", "git push origin :main",
                        "git push --tags origin main"):
            self.assertEqual(run(command, cwd=self.on_main)[0], 2, command)


class GhForms(unittest.TestCase):
    def test_global_flags_before_the_subcommand_are_skipped(self):
        for command in ("gh -R o/r pr merge 5", "gh --repo o/r pr merge 5", "gh --repo=o/r pr merge 5",
                        "gh -R o/r api repos/o/r/pulls/5/merge -X PUT", "gh pr -R o/r merge 5"):
            self.assertEqual(run(command)[0], 2, command)

    def test_graphql_merge_mutation_is_blocked(self):
        command = "gh api graphql -f query='mutation { mergePullRequest(input: {pullRequestId: \"x\"}) { clientMutationId } }'"
        self.assertEqual(run(command)[0], 2)
        self.assertEqual(run("gh api graphql -f query='{ viewer { login } }'"), (0, ""))

    def test_read_only_gh_with_flags_is_allowed(self):
        self.assertEqual(run("gh -R o/r pr view 5"), (0, ""))


class PushEverything(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.on_feature = make_repo(tmp.name, "f", "feat-x")

    def test_all_and_mirror_are_blocked_from_any_branch(self):
        for command in ("git push --all", "git push --mirror", "git push --all origin", "git push origin --mirror"):
            self.assertEqual(run(command, cwd=self.on_feature)[0], 2, command)

    def test_dry_run_of_all_is_allowed(self):
        self.assertEqual(run("git push --all --dry-run", cwd=self.on_feature), (0, ""))


class ExecutableNames(unittest.TestCase):
    def test_windows_and_mixed_case_names_are_recognised(self):
        for command in ("git.exe push origin main", "gh.exe pr merge 5", "Git push origin main", "GH pr merge 5",
                        '"C:/Program Files/Git/cmd/git.exe" push origin main', "'C:/Program Files/GitHub CLI/gh.exe' pr merge 5"):
            self.assertEqual(run(command)[0], 2, command)

    def test_other_executables_are_not_confused(self):
        for command in ("gitx push origin main", "git.exe push origin feat/x", "gh.exe pr view 5"):
            self.assertEqual(run(command), (0, ""), command)


class MissingPayloadCwd(unittest.TestCase):
    def test_a_bare_push_uses_the_process_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            on_main = make_repo(tmp, "m", "main")
            on_feature = make_repo(tmp, "f", "feat-x")
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git push"}})
            script = os.path.abspath(os.path.join(SCRIPTS, "merge_guard.py"))
            codes = [subprocess.run([sys.executable, script], input=payload, capture_output=True, text=True,
                                    cwd=path).returncode for path in (on_main, on_feature)]
        self.assertEqual(codes, [2, 0])


class DispatcherBadInput(unittest.TestCase):
    def pre_tool(self, tool_input):
        payload = {"tool_name": "Bash", "tool_input": tool_input}
        done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "pre_tool.py")], input=json.dumps(payload),
                              capture_output=True, text=True)
        return done.returncode, done.stderr

    def test_non_dict_tool_input_with_a_push_or_merge_is_blocked(self):
        for tool_input in ("git push origin main", "GH PR MERGE 5", ["git", "push"]):
            code, err = self.pre_tool(tool_input)
            self.assertEqual(code, 2, tool_input)
            self.assertIn("almnc ci-merge", err)

    def test_non_dict_tool_input_without_push_or_merge_is_allowed(self):
        self.assertEqual(self.pre_tool("git status")[0], 0)


class DirectoryTracking(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.on_main = make_repo(tmp.name, "m", "main")
        self.on_feature = make_repo(tmp.name, "f", "feat-x")

    def test_powershell_location_commands_set_the_directory(self):
        for verb in ("Set-Location", "sl", "Push-Location", "pushd", "Push-Location -Path", "Set-Location -LiteralPath"):
            command = f'{verb} "{self.on_main}"; git push'
            self.assertEqual(run(command, tool="PowerShell", cwd=self.on_feature)[0], 2, command)
            command = f'{verb} "{self.on_feature}"; git push'
            self.assertEqual(run(command, tool="PowerShell", cwd=self.on_main), (0, ""), command)

    def test_quoted_cd_text_in_another_command_is_not_paired(self):
        command = f'echo "cd foo"; cd {self.on_main}; git push'
        self.assertEqual(run(command, cwd=self.on_feature)[0], 2)

    def test_relative_missing_target_falls_back_to_cwd(self):
        self.assertEqual(run("cd nope; git push", cwd=self.on_main)[0], 2)
        self.assertEqual(run("cd nope; git push", cwd=self.on_feature), (0, ""))
        self.assertEqual(run("cd ../f; git push", cwd=self.on_main), (0, ""))


class LineWordRule(unittest.TestCase):
    def blocked(self, command, tool="Bash"):
        code, err = run(command, tool=tool)
        self.assertEqual(code, 2, command)
        self.assertIn(REASON, err)

    def test_gh_pr_merge_words_in_any_order_case_or_wrapper_are_blocked(self):
        for command in ('cmd /c "gh pr merge 5"', "bash -c 'GH PR MERGE 5'", 'pwsh -Command "gh.exe pr merge"',
                        "gh pr 5 merge", "gh merge pr 5", "echo hi; Gh.Exe Pr Merge 5 && echo done",
                        'git commit -m "gh pr merge 5"', "gh pr merge 5; almnc ci-merge 5 abc123"):
            self.blocked(command)

    def test_git_push_main_words_in_any_order_case_or_wrapper_are_blocked(self):
        for command in ("git --no-pager push origin main", "GIT PUSH ORIGIN MAIN", "git push origin master",
                        "git -C x push -u origin feat/x main", "grep 'git push origin main' notes.txt",
                        "git main push", 'powershell -c "git push origin main"'):
            self.blocked(command)

    def test_a_merge_endpoint_is_blocked_with_or_without_a_leading_slash(self):
        for command in ("gh api repos/o/r/pulls/5/merge -X PUT", "gh api /repos/o/r/pulls/5/merge -X PUT",
                        "curl -X PUT https://api.github.com/repos/o/r/PULLS/5/merge"):
            self.blocked(command)

    def test_ci_merge_and_read_only_commands_stay_allowed(self):
        for command in ("gh pr checks 5; almnc ci-merge 5 abc123", "almnc ci-merge 5 abc123", "gh pr view 5",
                        "ALMNC CI-MERGE 5 abc123", "git push origin feat/x"):
            self.assertEqual(run(command), (0, ""), command)
