"""Inspector regression tests: commitlint (config-conventional, header <= 72) must accept the commits Almnc itself
makes and the types the commit template offers."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The type-enum of @commitlint/config-conventional.
CONVENTIONAL_TYPES = {"build", "chore", "ci", "docs", "feat", "fix", "perf", "refactor", "revert", "style", "test"}
# The header of the inspector commits already in PR branches; inspect-fix needs those commits kept, so never reworded.
COMMITTED_INSPECTOR_HEADER = "Inspector regression tests"


def commitlint_setup():
    files = [*ROOT.glob(".commitlintrc*"), *ROOT.glob("commitlint.config.*"), ROOT / ".github/workflows/commitlint.yml"]
    return "\n".join(f.read_text(encoding="utf-8") for f in files if f.is_file())


def allowed_types():
    rule = re.search(r"type-enum['\"]?\s*:\s*\[[^\[]*\[([^\]]*)\]", commitlint_setup())
    return {t.strip(" '\"") for t in rule.group(1).split(",")} if rule else CONVENTIONAL_TYPES


def is_conventional(header):
    # Subject: not sentence or upper case, no trailing period (config-conventional's subject-case and full-stop).
    match = re.fullmatch(r"([a-z]+)(\([^)]+\))?!?: [^A-Z\s].*", header)
    return bool(match) and match.group(1) in allowed_types() and not header.endswith(".") and len(header) <= 72


def accepted(header):
    # Conventional as written, or named in the commitlint setup (an ignores entry or a workflow filter).
    return is_conventional(header) or header in commitlint_setup()


class CommitlintConventions(unittest.TestCase):
    def test_inspector_commit_messages_pass_commitlint(self):
        text = (ROOT / "src/getalmnc/bundle/almnc/agents/inspector.md").read_text(encoding="utf-8")
        message = re.search(r'with the message "([^"]+)"', text).group(1)
        for header in (message, COMMITTED_INSPECTOR_HEADER):
            self.assertTrue(accepted(header), f"commitlint rejects the inspector's commit message: {header!r}")

    def test_gitmessage_types_are_accepted_by_commitlint(self):
        text = (ROOT / ".gitmessage").read_text(encoding="utf-8")
        types = re.search(r"^#\s*types:(.*)$", text, re.M).group(1).split()
        rejected = sorted(set(types) - allowed_types())
        self.assertEqual(rejected, [], f".gitmessage offers types commitlint rejects: {rejected}")


if __name__ == "__main__":
    unittest.main()
