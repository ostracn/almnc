import sys, unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import mcp
from getalmnc.memory import Memory, MemoryLayer
from getalmnc.store import Store
from test_inspector_migrate5 import v4_db


class InspectorMigrate5Ids(unittest.TestCase):
    def test_v5_old_build_id_still_resolves(self):
        m = Memory(Store(Path(v4_db()) / "almnc.db"))
        self.assertIn("Asked: wombat", mcp.call(m, "memory_read", {"id": 1000000001}, None))

    def test_v5_fail_findings_survive_lead_pass(self):
        m = Memory(Store(Path(v4_db()) / "almnc.db"))
        call = {"content": [{"type": "tool_use", "name": "mcp__almnc__memory_review", "input": {"verdict": "PASS ok"}}]}
        MemoryLayer(m)._review(SimpleNamespace(lane="lead1"), {}, call)
        notes = " ".join(r[0] for r in m.store.run("select review_note from convo where lane = 'sublane1'"))
        self.assertIn("quolltrap", notes)


if __name__ == "__main__":
    unittest.main()
