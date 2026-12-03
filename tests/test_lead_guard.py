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

    def pre_tool(self, tool, tool_input, agent_type=None, cwd=None):
        payload = {"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd or self.repo)}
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

    def test_upper_case_in_place_and_target_directory_flags_are_denied(self):
        for command in ("sed -I s/a/b/ src/m.py", "SED -I s/a/b/ tests/t.py", "CP -T src x", "cp -T tests x"):
            self.assertEqual(self.pre_tool("Bash", {"command": command})[0], 2, command)

    def test_shell_reads_and_other_writes_are_allowed(self):
        for command in ("cat src/m.py", "grep -rn x src tests", "git status", "python -m json.tool x.json",
                        f"echo x > {self.scratch / 'o.txt'}", "echo x > notes.txt", "sed -i 's/a/b/' README.md"):
            self.assertEqual(self.pre_tool("Bash", {"command": command})[0], 0, command)

    def test_a_subagent_may_write_through_the_shell(self):
        self.assertEqual(self.pre_tool("Bash", {"command": "sed -i 's/a/b/' src/m.py"}, "almnc:handyman")[0], 0)

    def test_a_tool_name_that_is_only_an_argument_or_part_of_a_name_is_allowed(self):
        for command in ('rg -n "tee" src tests', "cat src/getalmnc/mv.py", 'echo "tee > src/x.py"',
                        "grep cp src/m.py", "git mv README.md docs/README.md"):
            self.assertEqual(self.pre_tool("Bash", {"command": command})[0], 0, command)

    def test_a_tool_name_in_command_position_is_still_denied_after_a_wrapper(self):
        for command in ("rtk tee src/m.py", "FOO=1 cp a src/m.py", "env X=1 sed -i s/a/b/ src/m.py",
                        "echo a && mv a tests/b.py"):
            self.assertEqual(self.pre_tool("Bash", {"command": command})[0], 2, command)

    def test_git_mv_into_src_is_a_lead_edit_and_is_denied(self):
        self.assertEqual(self.pre_tool("Bash", {"command": "git mv src/a.py src/b.py"})[0], 2)
        self.assertEqual(self.pre_tool("Bash", {"command": "git mv README.md src/b.py"})[0], 2)

    def test_a_heredoc_commit_message_is_not_checked_as_commands(self):
        message = "fix: guard\n\nsed -i s/a/b/ src/m.py\nuse tee src/x.py and cp a src/b.py\nsay \"hi\" don't\n"
        command = "git commit -m \"$(cat <<'EOF'\n" + message + "EOF\n)\""
        self.assertEqual(self.pre_tool("Bash", {"command": command})[0], 0)

    def test_a_heredoc_written_to_src_is_still_denied(self):
        command = "cat <<'EOF' > src/x.py\nprint(1)\nEOF"
        self.assertEqual(self.pre_tool("Bash", {"command": command})[0], 2)

    def test_a_leading_cd_into_the_repo_is_followed(self):
        self.assertEqual(self.pre_tool("Bash", {"command": f'cd "{self.repo}" && echo x > src/x.py'}, cwd=self.scratch)[0], 2)
        self.assertEqual(self.pre_tool("Bash", {"command": f"cd {self.repo} && echo x > notes.txt"}, cwd=self.scratch)[0], 0)

    @unittest.skipUnless(os.name == "nt", "Git Bash drive paths exist on Windows")
    def test_a_git_bash_absolute_path_is_mapped_to_its_drive(self):
        path = str(self.repo / "src" / "x.py").replace("\\", "/")
        gitbash = "/" + path[0].lower() + path[2:]
        for command in (f"echo x > {gitbash}", f"tee {gitbash}", f"cd {gitbash.rsplit('/src', 1)[0]} && echo x > src/x.py"):
            self.assertEqual(self.pre_tool("Bash", {"command": command}, cwd=self.scratch)[0], 2, command)

    def test_powershell_writes_into_src_and_tests_are_denied(self):
        for command in ("Set-Content src/x.py hi", "Set-Content -Path src/x.py -Value hi",
                        "Add-Content -Value x -Path tests/t.py", '"x" | Out-File src/x.py',
                        "Out-File -FilePath src/x.py", "Set-Content -Force src/x.py hi",
                        "Copy-Item README.md src/x.py", "Copy-Item -Path a -Destination src/x.py",
                        "Move-Item a tests/x.py"):
            self.assertEqual(self.pre_tool("PowerShell", {"command": command})[0], 2, command)

    def test_powershell_reads_and_other_writes_are_allowed(self):
        for command in ("Set-Content notes.txt hi", "Get-Content src/m.py", "Copy-Item src/m.py out.txt",
                        "Set-Content -Path notes.txt -Value src/m.py"):
            self.assertEqual(self.pre_tool("PowerShell", {"command": command})[0], 0, command)

    def test_no_bundle_text_tells_the_lead_to_run_tests_or_red_check_itself(self):
        bundle = ROOT / "src" / "getalmnc" / "bundle" / "almnc"
        workflow = (bundle / "skills" / "git-workflow" / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("Run `almnc red-check`", workflow)
        self.assertIn("almnc:verifier", workflow)
        for name in ("skills/orch-pipeline/SKILL.md", "skills/verification-loop/SKILL.md", "agents/architect.md"):
            text = (bundle / name).read_text(encoding="utf-8")
            self.assertNotIn("The lead runs the", text, name)
            self.assertNotIn("verifies the same tests", text, name)

    def test_the_lead_sheet_no_longer_licenses_self_editing(self):
        text = (ROOT / "src" / "getalmnc" / "cheatsheets" / "lead.md").read_text(encoding="utf-8")
        self.assertNotIn("yourself", text.split("## Build")[1].split("\n- At once")[0])


class LeadAudit(unittest.TestCase):
    setUp = LeadDelegates.setUp
    pre_tool = LeadDelegates.pre_tool
    edit = LeadDelegates.edit

    def denied(self, command, tool="Bash"):
        code, err = self.pre_tool(tool, {"command": command})
        self.assertEqual((code, err.strip()), (2, DELEGATE), command)

    def test_upper_and_mixed_case_paths_are_denied(self):
        for parts in (("SRC", "x.py"), ("Tests", "t.py"), ("src", "PKG", "m.py")):
            code, err = self.pre_tool("Edit", self.edit(self.repo.joinpath(*parts)))
            self.assertEqual((code, err.strip()), (2, DELEGATE), parts)
        self.denied(r"echo hi > SRC\x.py")
        self.denied("Set-Content Tests/t.py hi", tool="PowerShell")

    def test_interpreter_one_liners_and_heredocs_naming_src_or_tests_are_denied(self):
        self.denied("python -c \"open('src/x.py', 'w').write('x')\"")
        self.denied("node -e \"require('fs').writeFileSync('tests/t.js', 'x')\"")
        self.denied("PYTHON -C \"open('SRC/x.py','w')\"")
        self.denied("python - <<'EOF'\nopen('src/x.py', 'w').write('x')\nEOF")

    def test_powershell_colon_syntax_and_cp_target_directory_are_denied(self):
        self.denied("Set-Content -FilePath:src/x.py -Value hi", tool="PowerShell")
        self.denied("cp -t src a.py")
        self.denied("cp --target-directory=tests a.py")

    def test_every_directory_change_command_moves_the_working_directory(self):
        for move in ("Set-Location src", "sl src", "pushd src", "Push-Location src", "SET-LOCATION SRC"):
            self.denied(f"{move}; echo hi > x.py", tool="PowerShell")

    def test_safe_one_liners_and_other_directories_stay_allowed(self):
        for command in ('python -c "print(1)"', 'node -e "console.log(2)"', "cp a.py docs", "echo hi > docs/x.py",
                        "Set-Location docs; echo hi > x.py"):
            self.assertEqual(self.pre_tool("Bash", {"command": command})[0], 0, command)


if __name__ == "__main__":
    unittest.main()
