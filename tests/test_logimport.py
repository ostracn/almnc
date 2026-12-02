import contextlib
import io
import json
import os
import sqlite3
import unittest
from unittest import mock

from test_memory import Case

from getalmnc import cli, config, logimport

SHA = "a" * 40
OTHER = "b" * 40


class LogImportTest(Case):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, ALMNC_HOME=self.tmp)
        env.start()
        self.addCleanup(env.stop)
        self.home = config.home()
        self.requests = self.home / "logs" / "requests.jsonl"
        for folder in ("inspections/v3", "reviews", "logs"):
            (self.home / folder).mkdir(parents=True, exist_ok=True)
        (self.home / "inspections/v3/one.json").write_text(json.dumps({"agent": "inspector", "report": {
            "request": "INSPECT o/r#5 base1 head1", "verdict": "PASS", "evidence": "parser tests green"}}), encoding="utf-8")
        (self.home / "reviews" / SHA).write_text("pass", encoding="utf-8")
        (self.home / "reviews" / (SHA + ".red")).write_text("red", encoding="utf-8")
        self.append({"ts": 1.0, "kind": "error", "where": "codemem:sync", "error": "ValueError: kaboom happened"})
        self.append({"ts": 2.0, "kind": "request", "model": "m", "note": "plain request line"})

    def append(self, record):
        with open(self.requests, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")

    def count(self, table):
        return self.store.run(f"select count(*) as n from {table}")[0]["n"]

    def test_run_imports_the_three_stores_and_find_reads_them_back(self):
        logimport.run(self.store)
        self.assertEqual([self.count(t) for t in ("inspection", "review_pass", "logerror")], [1, 1, 1])
        self.assertIn("o/r#5", logimport.find(self.store, "inspection", "parser"))
        self.assertIn("kaboom", logimport.find(self.store, "error", "kaboom"))
        self.assertIn("codemem:sync", logimport.find(self.store, "error", "kaboom"))
        self.assertIn(SHA[:7], logimport.find(self.store, "review", SHA[:7]))
        self.assertEqual(logimport.find(self.store, "error", "plain"), "Nothing stored matches.")

    def test_an_inspection_with_structured_evidence_is_imported_and_searchable(self):
        (self.home / "inspections/v3/two.json").write_text(json.dumps({"agent": "a1", "report": {
            "request": "INSPECT o/r#7 b h", "verdict": "FAIL", "evidence": {"behavior": "move_legacy has no lock", "tests": ["t1"]}}}),
            encoding="utf-8")
        logimport.run(self.store)
        self.assertIn("o/r#7", logimport.find(self.store, "inspection", "move_legacy"))

    def test_a_rerun_adds_nothing_and_picks_up_only_new_error_lines(self):
        logimport.run(self.store)
        logimport.run(self.store)
        self.assertEqual([self.count(t) for t in ("inspection", "review_pass", "logerror")], [1, 1, 1])
        self.append({"ts": 3.0, "kind": "error", "where": "proxy", "error": "OSError: second failure"})
        self.append({"ts": 4.0, "kind": "request", "note": "another plain line"})
        (self.home / "reviews" / OTHER).write_text("pass", encoding="utf-8")
        logimport.run(self.store)
        self.assertEqual([self.count(t) for t in ("inspection", "review_pass", "logerror")], [1, 2, 2])

    def test_a_smaller_log_after_rotation_is_read_from_the_start(self):
        logimport.run(self.store)
        self.requests.write_text(json.dumps({"ts": 9.0, "kind": "error", "where": "x", "error": "E: rotated"}) + "\n", encoding="utf-8")
        logimport.run(self.store)
        self.assertEqual(self.count("logerror"), 2)

    def test_errors_in_the_rotated_log_are_imported_once(self):
        logimport.run(self.store)
        self.append({"ts": 5.0, "kind": "error", "where": "late", "error": "E: written before rotation"})
        os.replace(self.requests, str(self.requests) + ".1")
        self.append({"ts": 6.0, "kind": "error", "where": "new", "error": "E: after rotation"})
        logimport.run(self.store)
        logimport.run(self.store)
        self.assertEqual(sorted(r["where"] for r in self.store.run("select \"where\" from logerror")), ["codemem:sync", "late", "new"])

    def test_a_first_run_also_reads_an_existing_rotated_log(self):
        os.replace(self.requests, str(self.requests) + ".1")
        logimport.run(self.store)
        self.assertEqual(self.count("logerror"), 1)

    def test_the_import_command_runs_it_into_the_home_database(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["import", "--logs"]), 0)
        db = sqlite3.connect(self.home / "almnc.db")
        self.addCleanup(db.close)
        self.assertEqual(db.execute("select count(*) from logerror").fetchone()[0], 1)

    def test_start_sync_runs_the_import_in_a_background_thread(self):
        thread = logimport.start_sync({}, self.store)
        self.assertTrue(thread.daemon)
        self.assertTrue(thread.name)


if __name__ == "__main__":
    unittest.main()
