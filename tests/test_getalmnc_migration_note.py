"""`almnc` and the old `getalmnc` distribution both own the `getalmnc` package and the `almnc` script, so removing
`getalmnc` after `pip install almnc` deletes the files `almnc` runs from. The docs must say to uninstall it first."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class GetalmncMigrationNote(unittest.TestCase):
    def test_docs_say_to_uninstall_getalmnc(self):
        text = "\n".join((ROOT / name).read_text(encoding="utf-8") for name in ("README.md", "CHANGELOG.md"))
        self.assertRegex(text, re.compile(r"pip uninstall (-y )?getalmnc"))


if __name__ == "__main__":
    unittest.main()
