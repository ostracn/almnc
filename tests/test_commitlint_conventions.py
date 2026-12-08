"""Commitlint (config-conventional) must accept the types the commit template offers."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The type-enum of @commitlint/config-conventional.
CONVENTIONAL_TYPES = {"build", "chore", "ci", "docs", "feat", "fix", "perf", "refactor", "revert", "style", "test"}


def commitlint_setup():
    files = [*ROOT.glob(".commitlintrc*"), *ROOT.glob("commitlint.config.*"), ROOT / ".github/workflows/commitlint.yml"]
    return "\n".join(f.read_text(encoding="utf-8") for f in files if f.is_file())


def allowed_types():
    rule = re.search(r"type-enum['\"]?\s*:\s*\[[^\[]*\[([^\]]*)\]", commitlint_setup())
    return {t.strip(" '\"") for t in rule.group(1).split(",")} if rule else CONVENTIONAL_TYPES



class CommitlintConventions(unittest.TestCase):
    def test_gitmessage_types_are_accepted_by_commitlint(self):
        text = (ROOT / ".gitmessage").read_text(encoding="utf-8")
        types = re.search(r"^#\s*types:(.*)$", text, re.M).group(1).split()
        rejected = sorted(set(types) - allowed_types())
        self.assertEqual(rejected, [], f".gitmessage offers types commitlint rejects: {rejected}")


if __name__ == "__main__":
    unittest.main()
