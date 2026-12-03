import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(__file__), "..", "src", "getalmnc", "bundle", "guard", "scripts")


def run(script, tool, **tool_input):
    return run_raw(script, json.dumps({"tool_name": tool, "tool_input": tool_input}))


def run_raw(script, text):
    done = subprocess.run([sys.executable, os.path.join(SCRIPTS, script)], input=text, capture_output=True, text=True,
                          cwd=tempfile.gettempdir())
    return done.returncode, done.stderr


class CombinedGuard(unittest.TestCase):
    def test_agent_briefs_and_multi_line_edits_are_not_blocked(self):
        self.assertEqual(run("pre_tool.py", "Agent", subagent_type="almnc:builder", prompt="fix it")[0], 0)
        self.assertEqual(run("pre_tool.py", "Edit", file_path="a.py", old_string="a" + chr(10) + "b", new_string="c" + chr(10) + "d")[0], 0)

    def test_dispatches_tool_specific_guards(self):
        payload = {"tool_name": "Bash", "agent_type": "almnc:builder",
                   "tool_input": {"command": 'pytest "tests/test sample.py"', "run_in_background": True}}
        self.assertEqual(run_raw("pre_tool.py", json.dumps(payload))[0], 0)
        self.assertEqual(run("pre_tool.py", "Bash", command="pytest tests/unit")[0], 2)
        self.assertEqual(run("pre_tool.py", "Bash", command="git config core.hooksPath")[0], 0)
        self.assertEqual(run("pre_tool.py", "Bash", command="git commit --no-verify -m test")[0], 2)
        self.assertEqual(run("pre_tool.py", "Bash", command="git status")[0], 0)


class ConfigGuard(unittest.TestCase):
    def asks(self, tool, **args):
        data = json.dumps({"tool_name": tool, "tool_input": args})
        for name in ("config_guard.py", "pre_tool.py"):
            done = subprocess.run([sys.executable, os.path.join(SCRIPTS, name)], input=data, capture_output=True, text=True,
                                  cwd=tempfile.gettempdir())
            self.assertEqual(done.returncode, 0)
            self.assertEqual(json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")

    def allowed(self, tool, **args):
        data = json.dumps({"tool_name": tool, "tool_input": args})
        done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "config_guard.py")], input=data, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout), (0, ""), args)

    def test_edit_tools_on_config_files_ask(self):
        for name in (".eslintrc.json", "a/eslint.config.mjs", ".prettierrc", "C:/p/tsconfig.build.json", "ruff.toml",
                     "mypy.ini", ".flake8", "tox.ini", "pytest.ini", "setup.cfg", ".coveragerc"):
            self.asks("Edit", file_path=name, old_string="a", new_string="b")
        self.asks("Write", file_path="tsconfig.json", content="{}")
        self.asks("MultiEdit", file_path="x/.flake8", edits=[{"old_string": "a", "new_string": "b"}])

    def test_other_files_are_allowed(self):
        self.allowed("Edit", file_path="src/app.py", old_string="a", new_string="b")
        self.allowed("Write", file_path="package.json", content="{}")
        self.allowed("Read", file_path="ruff.toml")

    def test_pyproject_is_guarded_only_in_its_tool_sections(self):
        path = os.path.join(tempfile.mkdtemp(), "pyproject.toml")
        with open(path, "w") as handle:
            handle.write('[project]\nname = "x"\n\n[tool.ruff]\nline-length = 88\n\n[tool.other]\na = 1\n')
        self.asks("Edit", file_path=path, old_string="line-length = 88", new_string="line-length = 200")
        self.allowed("Edit", file_path=path, old_string='name = "x"', new_string='name = "y"')
        self.allowed("Edit", file_path=path, old_string="a = 1", new_string="a = 2")
        self.asks("Write", file_path=path, content='[project]\nname = "x"\n\n[tool.other]\na = 1\n')
        self.allowed("Write", file_path=path, content='[project]\nname = "z"\n\n[tool.ruff]\nline-length = 88\n\n[tool.other]\na = 1\n')

    def test_commands_that_write_to_configs_are_blocked_on_both_shells(self):
        for tool in ("Bash", "PowerShell"):
            self.asks(tool, command="echo 'ignore' >> .eslintrc.json")
            self.asks(tool, command="sed -i 's/on/off/' tox.ini")
            self.asks(tool, command=r"Set-Content -Path .\mypy.ini -Value x")
            self.allowed(tool, command="cat .eslintrc.json")
            self.allowed(tool, command="python -m flake8 src")
            self.allowed(tool, command="sed -i 's/a/b/' pyproject.toml")
            self.asks(tool, command="sed -i 's/a/b/' pyproject.toml  # [tool.ruff]")

    def test_bad_input_or_a_crash_allows(self):
        self.assertEqual(run_raw("config_guard.py", "not json")[0], 0)
        self.assertEqual(run_raw("config_guard.py", "{}")[0], 0)
        self.assertEqual(run_raw("config_guard.py", json.dumps({"tool_name": "Edit", "tool_input": {}}))[0], 0)

    def test_segments_and_targets(self):
        for command in ("grep -n write tox.ini", "cp tsconfig.json /tmp/b.json", "cat setup.cfg && rm -rf build"):
            self.allowed("Bash", command=command)
        for command in ("echo x >> 'C:/p q/mypy.ini'", "cp /tmp/a tsconfig.json", "echo x > .ESLINTRC.json"):
            self.asks("Bash", command=command)

    def test_utf8_payload_and_toml_array_sections(self):
        path = os.path.join(tempfile.mkdtemp(), "pyproject.toml")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("[project]\ndescription = \"a \u2014 b\"\n\n[[tool.mypy.overrides]]\nx = 1\n")
        payload = json.dumps({"tool_name": "Edit", "tool_input": {
            "file_path": path, "old_string": "x = 1", "new_string": "x = 2"}}, ensure_ascii=False)
        done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "config_guard.py")],
                              input=payload.encode("utf-8"), capture_output=True)
        self.assertEqual(json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")


class NoVerifyGuard(unittest.TestCase):
    def code(self, command, tool="Bash"):
        return run("no_verify_guard.py", tool, command=command)[0]

    def test_skipping_hooks_or_signing_is_blocked_on_both_shells(self):
        for tool in ("Bash", "PowerShell"):
            for command in ("git commit --no-verify -m x", "git commit -n -m x", "git commit -an", "git push --no-verify",
                            "git commit --no-gpg-sign -m x", "git -c commit.gpgsign=false commit -m x",
                            "git -c core.hooksPath=/dev/null commit -m x", "git config core.hooksPath /tmp",
                            "npm test && git commit -m x --no-verify"):
                self.assertEqual(self.code(command, tool), 2, command)

    def test_normal_git_use_is_allowed(self):
        for command in ("git push -n",
                        "git status", "ls --no-verify", "git commit -m x", "git log -n 5 -- src/commit.py",
                        "git commit -uno -m x", "git commit -minit", "git config --get core.hooksPath",
                        'git commit -m "set core.hooksPath"'):
            self.assertEqual(self.code(command), 0, command)
        self.assertEqual(run("no_verify_guard.py", "Edit", file_path="a", old_string="git commit -n", new_string="")[0], 0)

    def test_bad_input_allows_and_the_reason_is_printed(self):
        self.assertEqual(run_raw("no_verify_guard.py", "")[0], 0)
        self.assertEqual(run_raw("no_verify_guard.py", '{"tool_name": "Bash", "tool_input": []}')[0], 0)
        self.assertIn("skips git hooks", run("no_verify_guard.py", "Bash", command="git commit -n")[1])


class DestructiveGuard(unittest.TestCase):
    def run_full(self, command, tool="Bash"):
        done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "no_verify_guard.py")],
                              input=json.dumps({"tool_name": tool, "tool_input": {"command": command}}),
                              capture_output=True, text=True)
        return done.returncode, done.stdout, done.stderr

    def asks(self, command, tool="Bash"):
        code, out, _ = self.run_full(command, tool)
        self.assertEqual(code, 0, command)
        return json.loads(out)["hookSpecificOutput"]["permissionDecision"]

    def test_destructive_commands_ask(self):
        for command in ("rm -rf build", "rm -fr x", "rm -r -f x", "sudo rm -rf /tmp/x", "env git reset --hard",
                        "git reset --hard HEAD~1", "git clean -fd", "git clean -xdf", "git checkout -- .",
                        "git restore .", "git branch -D feat", "git push --force origin main", "git push -f",
                        'sqlite3 a.db "DROP TABLE t"', 'psql -c "drop database x"',
                        'sqlite3 a.db "ALTER TABLE t DROP COLUMN c"', "cd x && rm -rf y",
                        "git -C . reset --hard", "git -c x=y clean -fd", "bash -c 'rm -rf x'", "echo $(rm -rf x)",
                        "FOO=1 rm -rf x", "env FOO=1 rm -rf x", "sudo -u root rm -rf x", "(rm -rf x)",
                        "/bin/rm -rf x", "ri -r -fo x", "rm -Recurse -Force x", "git branch -Df x",
                        "git branch --delete --force x", "git restore -- .", "git stash clear",
                        "git push origin +main", 'sqlite3 db "DROP TABLE x"', "true & rm -rf x",
                        "sleep 1 & git reset --hard", "Remove-Item -rec -for x", 'eval "rm -rf x"', "exec rm -rf x",
                        '"rm" -rf x', "find . -exec rm -rf {} +", 'pwsh -c "Remove-Item -Recurse -Force x"',
                        'cmd /c "rmdir /s /q x"', "rd /s x", "cmd /c rmdir /s /q x",
                        "pwsh -c Remove-Item -Recurse -Force x", "find . -delete", "find . -name '*.o' -delete",
                        "cat <<'EOF'\nEOF\n`rm -rf x`", "echo \"<<'EOF'\"\n$(rm -rf x)\nEOF",
                        "bash <<'EOF'\necho $(rm -rf x)\nEOF", "cat <<'EOF' | sh\nx=$(rm -rf y)\nEOF",
                        'echo "rm -rf /"', "echo rm -rf",
                        "git commit -F - <<'EOF'\nfix: avoid `git reset --hard` here\nEOF",
                        "git commit -F - <<'EOF'\nnote: $(git reset --hard)\nEOF"):
            with self.subTest(command=command):
                self.assertEqual(self.asks(command), "ask")

    def test_powershell_remove_item_recurse_force_asks(self):
        self.assertEqual(self.asks("Remove-Item -Recurse -Force build", "PowerShell"), "ask")

    def test_safe_commands_are_allowed(self):
        for command in ("rm file.txt", "rm -r build", "git reset --soft HEAD~1", "git clean -n", "git push",
                        "git push origin main", "git branch -d feat", "git restore src/a.py",
                        "git checkout main", "grep -rn 'DROP TABLE' src", 'gh pr create --body "removes DROP TABLE call"',
                        'git commit -m "fix; drop table users"', "git push --force-with-lease",
                        "docker rm -f c",
                        "echo a & echo b", "cmd 2>&1 | tail", "cmd &> out.log", "curl 'http://x/?a=1&b=2'",
                        "eval $(ssh-agent)", "find . -name x",
                        "cat <<'EOF'\nEOF\necho ok"):
            with self.subTest(command=command):
                code, out, _ = self.run_full(command)
                self.assertEqual(code, 0, command)
                self.assertEqual(out.strip(), "", command)

    def test_order_no_verify_after_destructive_returns_the_no_verify_reason(self):
        code, err = run("no_verify_guard.py", "Bash", command="rm -rf x; git commit --no-verify")
        self.assertEqual(code, 2)
        self.assertIn("skips git hooks", err)

    def test_guardlib_script_prints_ask_and_no_verify_exits_2(self):
        code, out, _ = self.run_full("rm -rf x")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assertEqual(run("no_verify_guard.py", "Bash", command="git commit --no-verify -m x")[0], 2)

    def test_reason_asks_the_user(self):
        code, out, _ = self.run_full("git reset --hard")
        self.assertIn("ask the user to approve it", out)


sys.path.insert(0, SCRIPTS)
import config_guard  # noqa: E402
import no_verify_guard  # noqa: E402


class NoVerifyLineWords(unittest.TestCase):
    DENY = (
        "GIT COMMIT --NO-VERIFY -m x", "Git Commit --No-Verify", "git.exe commit --no-verify", "GIT.EXE PUSH --NO-VERIFY",
        "C:\\Program Files\\Git\\bin\\git.exe commit --no-verify -m x",
        "xonsh -c 'git commit --no-verify -m x'", 'nu -c "git commit --no-verify -m x"',
        "start /b cmd /c git commit --no-verify -m x", "sudo -E env FOO=1 xonsh -c 'git commit --no-verify'",
        "--no-verify commit git", "echo --no-verify | git commit -m x",
        "git commit -m 'fix --no-verify docs'", "git --no-gpg-sign commit", "GIT --NO-GPG-SIGN COMMIT -M X",
        "-c COMMIT.GPGSIGN=FALSE git commit", "git -c commit.gpgsign=false commit",
        "git -c CORE.HOOKSPATH=/dev/null commit", 'nu -c "git -c core.hooksPath=x commit"',
        "GIT CONFIG CORE.HOOKSPATH /tmp", "git config --global core.hooksPath /tmp",
        "GIT COMMIT -N -M X", "GIT COMMIT -AN", "-n commit git", 'git commit -am "use -n here"',
        "xonsh -c 'git commit -n'", "start /b cmd /c git commit -n",
    )
    ASK = (
        "RM -RF build", "Rm -Rf x", "rm.exe -rf x", "/bin/rm -fr x", "xonsh -c 'rm -rf x'", 'nu -c "rm -rf x"',
        "start /b cmd /c rmdir /s /q x", "x -rf rm", "echo rm -rf", 'echo "rm -rf /"',
        "REMOVE-ITEM -RECURSE -FORCE x", "Remove-Item -Force -Recurse x", "RI -R -FO x",
        "RMDIR /S x", "RD /S /Q x", "FIND . -DELETE", "find -delete .",
        "GIT RESET --HARD", "git --hard reset", "GIT CLEAN -FDX", "git -f clean",
        "GIT CHECKOUT -- .", "git checkout .", "GIT RESTORE .", "git restore --worktree --staged .",
        "GIT STASH DROP", "git drop stash", "GIT STASH CLEAR",
        "GIT BRANCH -D x", "git branch -d -f x", "GIT BRANCH --DELETE --FORCE x", "git x -D branch",
        "GIT PUSH --FORCE", "git push origin +main", "GIT PUSH -F", "git -f push",
        'SQLITE3 a.db "drop table t"', 'PSQL.EXE -c "DROP DATABASE x"', 'MYSQL -E "alter table t drop column c"',
        'sqlcmd -Q "Drop Schema s"', 'psql -c "select 1; drop table x"', "drop table t | duckdb",
        "psql <<'EOF'\nDROP TABLE t;\nEOF",
        "git commit -F - <<'EOF'\nfix: avoid `git reset --hard` here\nEOF",
        "git commit -F - <<'EOF'\nnote: $(git reset --hard)\nEOF",
    )
    ALLOW = (
        "git config --get core.hooksPath", "GIT CONFIG --UNSET CORE.HOOKSPATH", "git config core.hooksPath",
        "git log -n 5 && git commit -m x", "git commit -m x; git log -n 5", "git commit -m x\ngit log -n 5",
        "GIT COMMIT -UNO -M X", "GIT LOG -N 5 -- SRC/COMMIT.PY", "git push -n",
        "GIT PUSH --FORCE-WITH-LEASE", "git push --force-with-lease origin x",
        "rm file.txt", "rm -r build", "docker rm -f c", "rm -r build && ls -f", "GIT CLEAN -N",
        "git reset --soft HEAD~1", "git push origin main", "GIT BRANCH -d feat", "git restore src/a.py",
        "GIT RESTORE --STAGED .", "git checkout main", "git checkout main && ls .", "git restore src/a.py; ls .",
        "git stash", "git stash pop", "git commit -m 'fix; drop table users'", "grep -rn 'DROP TABLE' src",
    )

    def test_skipping_hooks_or_signing_is_denied_in_any_case_order_or_wrapper(self):
        for tool in ("Bash", "PowerShell"):
            for command in self.DENY:
                with self.subTest(tool=tool, command=command):
                    result = no_verify_guard.check(tool, {"command": command})
                    self.assertIsInstance(result, str)
                    self.assertTrue(result)

    def test_destructive_commands_ask_in_any_case_order_or_wrapper(self):
        for tool in ("Bash", "PowerShell"):
            for command in self.ASK:
                with self.subTest(tool=tool, command=command):
                    result = no_verify_guard.check(tool, {"command": command})
                    self.assertIsInstance(result, dict)
                    self.assertIn("ask", result)

    def test_safe_commands_stay_allowed(self):
        for command in self.ALLOW:
            with self.subTest(command=command):
                self.assertEqual(no_verify_guard.check("Bash", {"command": command}), "")

    def test_deny_wins_over_ask_and_exits_2(self):
        self.assertIsInstance(no_verify_guard.check("Bash", {"command": "RM -RF x; GIT COMMIT --NO-VERIFY"}), str)
        self.assertEqual(run("no_verify_guard.py", "Bash", command="xonsh -c 'GIT COMMIT --NO-VERIFY'")[0], 2)


class ConfigGuardCase(unittest.TestCase):
    BODY = '[project]\nname = "x"\n\n{head}\nline-length = 88\n'

    def edit(self, filename, head, old, new):
        path = os.path.join(tempfile.mkdtemp(), filename)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(self.BODY.format(head=head))
        return config_guard.check("Edit", {"file_path": path, "old_string": old, "new_string": new})

    def test_pyproject_name_is_matched_in_any_case(self):
        for filename in ("PYPROJECT.TOML", "PyProject.Toml"):
            with self.subTest(filename=filename):
                self.assertIsNotNone(self.edit(filename, "[tool.ruff]", "line-length = 88", "line-length = 200"))
                self.assertIsNone(self.edit(filename, "[tool.ruff]", 'name = "x"', 'name = "y"'))

    def test_section_headers_are_matched_in_any_case(self):
        for head in ("[TOOL.RUFF]", "[Tool.Mypy]", "[[TOOL.MYPY.OVERRIDES]]", "[tool.PyTest.ini_options]"):
            with self.subTest(head=head):
                self.assertIsNotNone(self.edit("pyproject.toml", head, "line-length = 88", "line-length = 200"))
                self.assertIsNone(self.edit("pyproject.toml", head, 'name = "x"', 'name = "y"'))

    def test_whitespace_inside_the_header_does_not_hide_a_section(self):
        self.assertIsNotNone(self.edit("pyproject.toml", "[ tool.ruff ]", "line-length = 88", "line-length = 200"))

    def test_write_that_drops_an_upper_case_section_asks(self):
        path = os.path.join(tempfile.mkdtemp(), "PYPROJECT.TOML")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(self.BODY.format(head="[TOOL.RUFF]"))
        self.assertIsNotNone(config_guard.check("Write", {"file_path": path, "content": '[project]\nname = "x"\n'}))

    def test_commands_naming_tool_sections_in_any_case_ask(self):
        for tool in ("Bash", "PowerShell"):
            for command in ("sed -i 's/a/b/' pyproject.toml  # [TOOL.RUFF]", "SED -I 's/a/b/' PYPROJECT.TOML # [Tool.Ruff]",
                            "xonsh -c \"echo '[TOOL.MYPY]' >> PyProject.Toml\"",
                            "nu -c \"'[Tool.Ruff]' | save PYPROJECT.TOML\"",
                            "SET-CONTENT PYPROJECT.TOML '[TOOL.PYTEST.INI_OPTIONS]'"):
                with self.subTest(tool=tool, command=command):
                    self.assertIsNotNone(config_guard.check(tool, {"command": command}))
            for command in ("sed -i 's/a/b/' PYPROJECT.TOML", "cat PYPROJECT.TOML '[TOOL.RUFF]'"):
                with self.subTest(tool=tool, command=command):
                    self.assertIsNone(config_guard.check(tool, {"command": command}))


if __name__ == "__main__":
    unittest.main()
