"""The README's Two accounts section must match what the restored code does: Almnc renews a fallback login itself, by
running `claude -p` in that folder (accounts.refresh, started in the background by accounts.start_refresh and tried on
a switch). That call is billed to the other account and Claude Code rewrites its credentials file, so the README may
not say Almnc never refreshes a token."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class AccountsReadmeRenewal(unittest.TestCase):
    def section(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        found = re.search(r"^## Two accounts\n(.*?)(?=^## )", text, re.S | re.M)
        self.assertIsNotNone(found, "README has no Two accounts section")
        return found.group(1)

    def test_does_not_claim_tokens_are_never_refreshed(self):
        self.assertNotRegex(self.section(), r"never\s+refreshes\s+a\s+token")

    def test_names_the_claude_p_renewal(self):
        self.assertRegex(self.section(), r"claude -p")


if __name__ == "__main__":
    unittest.main()
