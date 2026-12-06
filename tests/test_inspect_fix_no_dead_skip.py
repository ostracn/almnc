"""The SKIP pattern in inspection.py must be enforced by inspect-fix or removed: a declared check with no caller misleads."""
import re
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src" / "getalmnc" / "inspection.py"


class NoDeadSkipPattern(unittest.TestCase):
    def test_skip_pattern_is_used_or_gone(self):
        text = SOURCE.read_text(encoding="utf-8")
        if re.search(r"^SKIP\s*=", text, re.M):
            self.assertRegex(text, r"\bSKIP\.(search|findall|match|finditer)\(")


if __name__ == "__main__":
    unittest.main()
