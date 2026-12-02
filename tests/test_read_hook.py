import io
import json
import unittest
from pathlib import Path
from unittest import mock

from test_codemem import CodeSyncTest

from getalmnc import read_hook


def event(path, tool="Read", **extra):
    return {"hook_event_name": "PostToolUse", "tool_name": tool, "tool_input": {"file_path": path}, **extra}


class ReadHookTest(CodeSyncTest):
    def run_hook(self, raw):
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(raw)), mock.patch("sys.stdout", out):
            code = read_hook.main(self.store)
        return code, out.getvalue()

    def test_read_of_a_known_file_adds_its_code_memory(self):
        self.store.run("insert into coderel (project, src, dst) values (?, ?, ?)", (self.key, self.repo + "/b.py", self.repo + "/a.py"))
        code, text = self.run_hook(json.dumps(event(self.repo + "/a.py")))
        self.assertEqual(code, 0)
        out = json.loads(text)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PostToolUse")
        self.assertIn("Used by: b.py", out["additionalContext"])
        self.assertNotIn(self.repo, out["additionalContext"])
        self.assertIn("Recent edits", out["additionalContext"])

    def test_file_with_nothing_stored_prints_nothing(self):
        self.assertEqual(self.run_hook(json.dumps(event(self.repo + "/a.py"))), (0, ""))

    def test_other_tools_and_bad_input_print_nothing(self):
        self.store.run("insert into coderel (project, src, dst) values (?, ?, ?)", (self.key, self.repo + "/b.py", self.repo + "/a.py"))
        for raw in (json.dumps(event(self.repo + "/a.py", tool="Edit")), "not json", "[]", "{}",
                    json.dumps({"tool_name": "Read", "tool_input": {"file_path": 5}})):
            self.assertEqual(self.run_hook(raw), (0, ""))

    def test_worktree_paths_are_relative_and_embedded_prefixes_kept(self):
        self.git("commit", "-q", "--allow-empty", "-m", "init")
        wt = self.repo + "-wt"
        self.git("worktree", "add", "-q", wt)
        other = "/x" + self.repo + "/c.py"
        for src in (wt + "/b.py", other):
            self.store.run("insert into coderel (project, src, dst) values (?, ?, ?)", (self.key, src, self.repo + "/a.py"))
        note = read_hook.note_for(self.store, event(self.repo + "/a.py"))
        self.assertIn("b.py", note)
        self.assertNotIn(wt, note)
        self.assertIn(other, note)

    def test_hook_is_registered_on_read(self):
        path = Path(__file__).resolve().parent.parent / "src" / "getalmnc" / "bundle" / "almnc" / "hooks" / "hooks.json"
        groups = json.loads(path.read_text(encoding="utf-8"))["hooks"]["PostToolUse"]
        commands = [h["command"] for g in groups if g.get("matcher") == "Read" for h in g["hooks"]]
        self.assertIn('"${ALMNC_PYTHON:-python}" -m getalmnc.read_hook', commands)


if __name__ == "__main__":
    unittest.main()
