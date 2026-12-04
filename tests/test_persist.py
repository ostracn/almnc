"""Compaction baselines and idle timers outlive a restart (they were in memory only)."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ["ALMNC_HOME"] = tempfile.mkdtemp(prefix="almnc-persist-")
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from getalmnc import config  # noqa: E402
from getalmnc.pipeline import Baselines  # noqa: E402
from getalmnc.store import State  # noqa: E402
from getalmnc.summarize import IDLE_SECONDS, SummaryLayer  # noqa: E402


class Ctx:
    def __init__(self, state, lane):
        self.state, self.lane = state, lane


class PersistTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "state.db"

    def test_baseline_survives_a_restart(self):
        first = Baselines(State(self.path))
        first["lane-a"] = 1234
        second = Baselines(State(self.path))  # a new process: empty memory, same file
        self.assertEqual(second.get("lane-a"), 1234)
        self.assertEqual(second["lane-a"], 1234)
        second.pop("lane-a", None)
        self.assertIsNone(Baselines(State(self.path)).get("lane-a"))
        with self.assertRaises(KeyError):
            Baselines(State(self.path))["lane-a"]

    def test_baseline_without_a_store_is_a_plain_dict(self):
        b = Baselines(None)
        b["x"] = 5
        self.assertEqual(b.get("x"), 5)

    def test_idle_timer_is_remembered_and_overdue_after_restart(self):
        state = State(self.path)
        SummaryLayer._keep(state, "lane-b", time.time() - 5)  # armed before the restart, due while nothing ran
        self.assertTrue(SummaryLayer._overdue(Ctx(State(self.path), "lane-b")))
        SummaryLayer._keep(state, "lane-b", time.time() + IDLE_SECONDS)
        self.assertFalse(SummaryLayer._overdue(Ctx(State(self.path), "lane-b")))
        SummaryLayer._keep(state, "lane-b", None)  # fired or closed
        self.assertFalse(SummaryLayer._overdue(Ctx(State(self.path), "lane-b")))
        self.assertFalse(SummaryLayer._overdue(Ctx(State(self.path), "never-seen")))


if __name__ == "__main__":
    unittest.main()
