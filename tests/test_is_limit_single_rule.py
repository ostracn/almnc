"""One usage-limit rule: pipeline, proxy and summarizer use accounts.is_limit, so a second copy in usage.py has no
caller and a later change to the limit wording would reach only one of them."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401  (sets ALMNC_HOME and the src path for this process)

from getalmnc import accounts, usage  # noqa: E402


class IsLimitSingleRule(unittest.TestCase):
    def test_usage_has_no_second_copy(self):
        self.assertTrue(not hasattr(usage, "is_limit") or usage.is_limit is accounts.is_limit,
                        "usage.is_limit is a separate copy of accounts.is_limit with no caller")


if __name__ == "__main__":
    unittest.main()
