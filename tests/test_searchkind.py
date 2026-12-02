import contextlib
import io
import os
import unittest
from unittest import mock

from test_memory import Case

from getalmnc import cli, mcp


class SearchKindTest(Case):
    def call(self, **args):
        reply = mcp.handle(self.memory, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                         "params": {"name": "memory_search", "arguments": args}}, self.alpha)
        return reply["result"]["content"][0]["text"]

    def test_the_schema_offers_the_kinds(self):
        tool = next(t for t in mcp.TOOLS if t["name"] == "memory_search")
        self.assertEqual(set(tool["inputSchema"]["properties"]["kind"]["enum"]), {"conversation", "code", "inspection", "error", "review"})
        self.assertNotIn("kind", tool["inputSchema"].get("required", []))

    def test_kind_code_searches_code_memory_and_an_unknown_kind_is_refused(self):
        self.store.run("insert into codepurpose (project, path, text, chash, ts) values ('p', ?, 'Parses the ledger format.', 'h', '2026-01-01T00:00:00+00:00')",
                       (self.alpha + "/ledger.py",))
        found = self.call(query="ledger", kind="code")
        self.assertIn("ledger.py", found)
        self.assertIn("Parses the ledger format.", found)
        self.assertIn("kind", self.call(query="ledger", kind="nonsense").lower())

    def test_the_memory_search_command_takes_a_kind_flag(self):
        self.store.run("insert into codepurpose (project, path, text, chash, ts) values ('p', ?, 'Parses the ledger format.', 'h', '2026-01-01T00:00:00+00:00')",
                       (self.alpha + "/ledger.py",))
        with mock.patch.dict(os.environ, ALMNC_HOME=self.tmp), mock.patch("getalmnc.cli._memory_handle", return_value=self.memory):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(["search", "--code", "ledger", "--all"]), 0)
        self.assertIn("Parses the ledger format.", out.getvalue())


if __name__ == "__main__":
    unittest.main()
