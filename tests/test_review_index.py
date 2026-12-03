import json
import os
import unittest
from unittest import mock

from test_memory import Case

from getalmnc import config, inspection as ins, logimport, mcp
from getalmnc.memory import Memory
from getalmnc.store import Store

BASE = "818d9f547b5e98de1d964415de7eaa6e7b53f5f2"
HEAD = "1060b94d22cbf71fb8f0b3eb21a4b721cc629ad9"
PR = "vssehdave/almnc#199"
INSPECT = f"INSPECT {PR} {BASE} {HEAD}"
REVIEW = f"REVIEW {BASE} {HEAD}"
SKILL = "src/getalmnc/bundle/almnc/skills/pr-merge-review/SKILL.md"
FINDINGS = [
    {"path": SKILL, "line": 3, "issue": "The frontmatter description still says 'Use before every merge' and the body now says otherwise."},
    {"path": "src/getalmnc/inspection.py", "line": 18, "issue": "NO_REVIEW still says 'Check almnc review-count {sha}' which no longer exists."},
]


def report(request=INSPECT, verdict="FAIL", findings=None):
    return {"request": request, "verdict": verdict, "findings": FINDINGS if findings is None else findings,
            "sources": ["src/getalmnc/inspection.py"]}


class HomeCase(Case):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, ALMNC_HOME=self.tmp)
        env.start()
        self.addCleanup(env.stop)
        self.home = config.home()

    def rows(self, where="1"):
        return self.store.run("select * from finding where " + where + " order by id")


class RunbookRemovalTest(Case):
    def test_the_tool_is_gone(self):
        self.assertNotIn("memory_runbook_add", [t["name"] for t in mcp.TOOLS])

    def test_an_old_runbook_table_is_dropped_when_the_store_opens(self):
        self.store.run("create table if not exists runbook (id integer primary key, project text)")
        Memory(self.store, self.state)
        tables = {r["name"] for r in self.store.run("select name from sqlite_master")}
        self.assertNotIn("runbook", tables)
        self.assertNotIn("runbook_project", tables)


class IndexAtRecordTest(HomeCase):
    def record(self, agent_type, line, findings=None, verdict="FAIL"):
        Store(self.home / "almnc.db").close()
        event = {"agent_type": agent_type, "agent_id": "agent1", "session_id": "s"}
        with mock.patch.object(ins, "check_sources"), mock.patch.object(ins, "file_lesson"):
            ins.record(event, line, json.dumps(report(line, verdict, findings)))
        reader = Store(self.home / "almnc.db")
        self.addCleanup(reader.close)
        return reader.run("select * from finding order by id")

    def test_an_inspector_fail_writes_one_row_per_finding_at_once(self):
        rows = self.record("almnc:inspector", INSPECT)
        self.assertEqual(len(rows), 2)
        first = rows[0]
        self.assertEqual((first["pr"], first["sha"], first["base"], first["file"], first["line"], first["verdict"]),
                         (PR, HEAD, BASE, SKILL, 3, "FAIL"))
        self.assertIn("Use before every merge", first["text"])
        self.assertEqual(first["agent"], "almnc:inspector")

    def test_a_reviewer_fail_writes_rows_without_a_pr(self):
        rows = self.record("almnc:reviewer", REVIEW)
        self.assertEqual([(r["pr"], r["sha"], r["agent"]) for r in rows], [("", HEAD, "almnc:reviewer")] * 2)

    def test_recording_the_same_report_again_does_not_double_the_rows(self):
        self.record("almnc:inspector", INSPECT)
        self.assertEqual(len(self.record("almnc:inspector", INSPECT)), 2)


class SearchTest(HomeCase):
    def setUp(self):
        super().setUp()
        logimport.setup(self.store)
        logimport.index_report(self.store, "almnc:inspector", report(), HEAD, project="git:github.com/vssehdave/almnc")
        logimport.index_report(self.store, "almnc:reviewer", report(REVIEW), HEAD, project="git:github.com/vssehdave/almnc")

    def search(self, kind, query):
        return mcp.call(self.memory, "memory_search", {"kind": kind, "query": query}, self.alpha)

    def test_inspection_search_by_file_pr_sha_and_words(self):
        for query in ("inspection.py", "vssehdave/almnc#199", HEAD[:7], "review-count"):
            with self.subTest(query=query):
                text = self.search("inspection", query)
                self.assertIn("FAIL", text)
                self.assertIn(PR, text)
                self.assertIn(HEAD[:7], text)
                self.assertIn("src/getalmnc/inspection.py:18", text)
                self.assertIn("NO_REVIEW still says", text)

    def test_review_search_returns_reviewer_findings_with_their_location(self):
        text = self.search("review", "SKILL.md")
        self.assertIn(f"{SKILL}:3", text)
        self.assertIn("FAIL", text)
        self.assertIn(HEAD[:7], text)

    def test_each_kind_returns_only_its_own_agent(self):
        self.assertNotIn(PR, self.search("review", "inspection.py"))
        self.assertIn("Nothing stored matches.", self.search("review", "no-such-word"))


class RecallTest(HomeCase):
    def setUp(self):
        super().setUp()
        logimport.setup(self.store)
        self.key = self.memory.projects.see(self.alpha)
        many = [{"path": "src/app.py", "line": n, "issue": f"problem number {n}"} for n in (1, 2, 3)]
        logimport.index_report(self.store, "almnc:inspector", report(findings=many), HEAD, project=self.key)

    def test_a_named_file_with_findings_gets_a_capped_block(self):
        note = self.memory.recall(self.key, "why does src/app.py fail?", "lane", 2400, finding_lines=2)
        self.assertIn("Past review findings for src/app.py:", note)
        self.assertEqual(note.count("problem number"), 2)

    def test_no_block_for_an_unnamed_file_or_another_project(self):
        self.assertNotIn("Past review findings", self.memory.recall(self.key, "explain the app", "lane", 2400))
        self.assertNotIn("Past review findings", self.memory.recall(self.key, "why does src/other.py fail?", "lane", 2400))
        other = self.memory.projects.see(self.beta)
        self.assertNotIn("Past review findings", self.memory.recall(other, "why does src/app.py fail?", "lane", 2400))

    def test_the_cap_has_a_config_default(self):
        self.assertGreaterEqual(config.DEFAULTS["memory"]["finding_recall_lines"], 1)


class BackfillTest(HomeCase):
    def setUp(self):
        super().setUp()
        self.receipts = self.home / "inspections" / "v3"
        self.receipts.mkdir(parents=True)
        self.path = self.receipts / "df0b0fd7.json"
        self.write(report())

    def write(self, body):
        self.path.write_text(json.dumps({"agent": "ad549e2fe1d10b633", "report": body}), encoding="utf-8")

    def test_backfill_indexes_existing_receipts_once(self):
        logimport.run(self.store)
        logimport.run(self.store)
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]["pr"], rows[0]["sha"], rows[0]["project"]), (PR, HEAD, "git:github.com/vssehdave/almnc"))

    def test_an_unchanged_indexed_receipt_keeps_its_finding_ids(self):
        clock = mock.patch.object(logimport.time, "time", side_effect=(float(n) for n in range(1000, 2000)).__next__)
        clock.start()
        self.addCleanup(clock.stop)
        logimport.run(self.store)
        before = [(r["id"], r["ts"]) for r in self.rows()]
        logimport.run(self.store)
        self.assertEqual([(r["id"], r["ts"]) for r in self.rows()], before)

    def test_a_changed_receipt_is_reindexed_not_skipped(self):
        logimport.run(self.store)
        self.write(report(verdict="PASS", findings=[]))
        logimport.run(self.store)
        self.assertEqual(self.rows(), [])
        self.assertIn(": PASS", logimport.find(self.store, "inspection", "vssehdave", 8))
        self.assertNotIn(": FAIL", logimport.find(self.store, "inspection", "vssehdave", 8))
        self.write(report(findings=FINDINGS[:1]))
        logimport.run(self.store)
        self.assertEqual(len(self.rows()), 1)

    def test_a_malformed_receipt_is_skipped(self):
        (self.receipts / "bad.json").write_text("{", encoding="utf-8")
        logimport.run(self.store)
        self.assertEqual(len(self.rows()), 2)


if __name__ == "__main__":
    unittest.main()
