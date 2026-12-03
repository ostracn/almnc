import http.client
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from helpers import Upstream
from test_cheatsheet import Fresh, claude_system, ctx, transform
from test_routing import LARGE, body, convo

from getalmnc import codemem, config, inspection, lessons
from getalmnc.memory import Memory
from getalmnc.store import State, Store

OLD = {"cause": "Edits made before reading the file", "sign": "An Edit fails because the text was guessed"}
NEW = {"cause": "Tests run against the main checkout", "sign": "A fix passes without PYTHONPATH set to the worktree"}


class Proxy:
    def __init__(self, url):
        self.url, self.base = url, ""

    def connect(self):
        return http.client.HTTPConnection(self.url.split("//")[1].split(":")[0], int(self.url.rsplit(":", 1)[1]), timeout=5)


class DistilTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="almnc-lessons-")
        self.store = Store(os.path.join(tmp, "a.db"))
        self.addCleanup(self.store.close)
        self.memory = Memory(self.store, State(self.store.path.with_name("state.db")))
        self.state = self.memory.state
        parent = self.memory._convo("main-lane", "s", "p", "t")
        child = self.memory._convo("sub-lane", "s", "p", "t", parent=parent["id"], agent_type="coder")
        self.store.run("update convo set review = 'reviewed', review_note = ? where id = ?",
                       ("Edited files it had not read; two Edits failed.", child["id"]))
        self.parent = parent["id"]
        self.state.put("lesson:coder", [OLD])
        reply = {"content": [{"type": "text", "text": json.dumps({"lessons": [OLD, dict(OLD, sign="Sharper sign"), NEW]})}],
                 "usage": {"input_tokens": 5, "output_tokens": 5}}
        self.upstream = Upstream(lambda req: (200, {"content-type": "application/json"}, json.dumps(reply).encode()))
        self.addCleanup(self.upstream.close)

    def distil(self, model="claude-haiku-5-5"):
        cfg = config.load()
        cfg["memory"]["summary_model"] = model
        there = SimpleNamespace(cfg=cfg, state=self.state, headers={"authorization": "Bearer t"}, proxy=Proxy(self.upstream.url))
        lessons.distil(self.memory, there, {"system": "You are Claude Code."}, self.parent)

    def test_a_repeat_merges_into_the_existing_lesson(self):
        self.distil()
        self.assertEqual(len(self.upstream.requests), 1)
        sent = json.loads(self.upstream.requests[0]["body"])["messages"][0]["content"]
        self.assertIn(OLD["cause"], sent)  # the current lessons go out, so a repeat can be merged into them
        self.assertIn("two Edits failed", sent)
        self.assertEqual(self.state.get("lesson:coder"), [OLD, NEW])
        self.distil()  # each verdict is taken once
        self.assertEqual(len(self.upstream.requests), 1)

    def test_an_empty_reply_keeps_the_existing_lessons(self):
        empty = {"content": [{"type": "text", "text": json.dumps({"lessons": []})}], "usage": {"input_tokens": 5, "output_tokens": 5}}
        self.upstream.close()
        self.upstream = Upstream(lambda req: (200, {"content-type": "application/json"}, json.dumps(empty).encode()))
        self.addCleanup(self.upstream.close)
        self.distil()
        self.assertEqual(len(self.upstream.requests), 1)
        self.assertEqual(self.state.get("lesson:coder"), [OLD])

    def test_nothing_is_distilled_without_a_summary_model(self):
        self.distil(model="")
        self.assertEqual(self.upstream.requests, [])
        self.assertEqual(self.state.get("lesson:coder"), [OLD])


class ParseTest(unittest.TestCase):
    def test_a_long_lesson_is_cut_on_a_word_boundary(self):
        cause = ("The distil model writes long sentences that run past the limit " * 4)[:200]
        sign = ("Each reply keeps the reviewer waiting while the sentence keeps growing " * 4)[:200]
        reply = {"content": [{"type": "text", "text": json.dumps({"lessons": [{"cause": cause, "sign": sign}]})}]}
        found = lessons._parse(reply)
        self.assertEqual(len(found), 1)
        for key, full in (("cause", cause), ("sign", sign)):
            line = found[0][key]
            self.assertLessEqual(len(line), lessons.LINE_CHARS)
            self.assertTrue(full == line or full[len(line)] == " ", line)


class FreezeTest(Fresh):
    def setUp(self):
        super().setUp()
        tmp = tempfile.mkdtemp(prefix="almnc-lessons-")
        self.state = State(os.path.join(tmp, "state.db"))
        self.addCleanup(self.state.close)
        self.state.put("lesson:coder", [OLD])

    def system(self, lane, turns=1):
        work = body(convo([{"text": f"step {n}"} for n in range(turns)]), LARGE, system=claude_system())
        there = ctx(klass="subagent", agent="a1", agent_type="coder")
        there.state, there.lane = self.state, lane
        transform(work, there)
        return json.dumps(work["system"])

    def test_a_thread_keeps_its_text_and_a_new_thread_gets_the_new_lesson(self):
        first = self.system("lane-1")
        self.assertIn(OLD["cause"], first)
        self.state.put("lesson:coder", [OLD, NEW])
        self.assertEqual(self.system("lane-1", turns=2), first)  # byte for byte: the cached prefix holds
        self.assertIn(NEW["cause"], self.system("lane-2"))


class FileLessonTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, ALMNC_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(os.path.join(tmp.name, "almnc.db"))
        self.addCleanup(self.store.close)
        codemem.setup(self.store)
        self.memory = Memory(self.store, State(self.store.path.with_name("state.db")))
        self.addCleanup(self.memory.state.close)
        self.state = self.memory.state
        self.parent = self.memory._convo("main-lane", "s", "p", "t")["id"]

    def add(self, lane, kind):
        return self.memory._convo(lane, "s", "p", "t", parent=self.parent, agent_type=kind)["id"]

    def edit(self, convo, rel, n=1):
        for i in range(n):
            self.store.run("insert into codeedit (tool_use_id, ts, project, convo, node, path, kind, tool, status, chash, rel) "
                           "values (?, 't', 'p', ?, 0, ?, 'edit', 'Edit', 'ok', 'h', ?)",
                           (f"{convo}-{rel}-{i}", convo, "/w/" + rel, rel))

    def verdict(self, convo):
        row = self.store.run("select review, review_note, lessoned from convo where id = ?", (convo,))[0]
        return row["review"], row["review_note"], row["lessoned"]

    def test_a_filed_note_is_distilled_into_the_agents_lesson(self):
        sub = self.add("sub-lane", "builder")
        self.edit(sub, "src/x.py")
        inspection.file_lesson("tests were skipped", ["src/x.py", "tests/test_x.py"])
        review, note, lessoned = self.verdict(sub)
        self.assertEqual((review, lessoned), ("reviewed", 0))
        self.assertIn("tests were skipped", note)
        reply = {"content": [{"type": "text", "text": json.dumps({"lessons": [NEW]})}],
                 "usage": {"input_tokens": 5, "output_tokens": 5}}
        upstream = Upstream(lambda req: (200, {"content-type": "application/json"}, json.dumps(reply).encode()))
        self.addCleanup(upstream.close)
        cfg = config.load()
        cfg["memory"]["summary_model"] = "claude-haiku-5-5"
        there = SimpleNamespace(cfg=cfg, state=self.state, headers={"authorization": "Bearer t"}, proxy=Proxy(upstream.url))
        lessons.distil(self.memory, there, {"system": "You are Claude Code."}, self.parent)
        self.assertEqual(self.state.get("lesson:builder"), [NEW])

    def test_the_agent_with_the_most_edits_gets_the_note(self):
        few = self.add("few-lane", "coder")
        many = self.add("many-lane", "builder")
        self.edit(few, "src/x.py")
        self.edit(many, "src/x.py", n=2)
        inspection.file_lesson("tests were skipped", ["src/x.py"])
        self.assertEqual(self.verdict(many)[0], "reviewed")
        self.assertEqual(self.verdict(few)[0], "pending")

    def test_a_tie_between_types_changes_nothing(self):
        a = self.add("a-lane", "builder")
        b = self.add("b-lane", "coder")
        self.edit(a, "src/x.py")
        self.edit(b, "src/x.py")
        before = (self.verdict(a), self.verdict(b))
        inspection.file_lesson("tests were skipped", ["src/x.py"])
        self.assertEqual((self.verdict(a), self.verdict(b)), before)

    def test_no_matching_edit_changes_nothing(self):
        a = self.add("a-lane", "builder")
        self.edit(a, "src/x.py")
        before = self.verdict(a)
        inspection.file_lesson("tests were skipped", ["src/other.py"])
        self.assertEqual(self.verdict(a), before)

    def test_a_verdict_already_filed_is_not_replaced(self):
        a = self.add("a-lane", "builder")
        self.edit(a, "src/x.py")
        self.store.run("update convo set review = 'reviewed', review_note = 'earlier' where id = ?", (a,))
        inspection.file_lesson("tests were skipped", ["src/x.py"])
        self.assertEqual(self.verdict(a), ("reviewed", "earlier", 0))


if __name__ == "__main__":
    unittest.main()


class InstructionTest(unittest.TestCase):
    def test_the_instruction_names_usage_lines_as_cost_signals(self):
        self.assertIn("Usage:", lessons.INSTRUCTION)
        self.assertIn("cost", lessons.INSTRUCTION)
