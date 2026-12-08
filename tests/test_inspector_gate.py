import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc.memory import Memory
from getalmnc.store import Store
from test_inspector_layers import msgs, reply


class InspectorGate(unittest.TestCase):
    def test_gate_names_pending_sub_agent_work(self):
        m = Memory(Store(Path(tempfile.mkdtemp()) / "almnc.db"))
        m.index("lane-main", "sess1", "pp", msgs("lead question"), reply("ok"), finished=True)
        lead = m.convo_of("lane-main")["id"]
        m.index("lane-sub", "sess1", "pp", msgs("build it"), reply("done"), finished=True, parent=lead, agent_type="builder")
        self.assertTrue(m.store.run("select 1 from convo where parent = ? and review = 'pending'", (lead,)))
        m.state.merge("main:sess1", lane="lane-main", answered="claude-opus-5-5")
        self.assertIn("unproven", m.gate("sess1"))


if __name__ == "__main__":
    unittest.main()
