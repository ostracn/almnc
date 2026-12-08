"""The host identity keeps worktree and config_home. Run: python -m unittest discover -s tests"""
import os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


import os as _os
_os.environ["ALMNC_DEFAULT_LAYERS"] = "1"  # layers are normally defined by almux; tests use the defaults

class WorkerLayers(unittest.TestCase):
    def test_identity_keeps_worktree_and_config_home(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
            os.environ["ALMNC_HOME"] = home
            from getalmnc import layers
            from getalmnc.memory import Memory
            from getalmnc.store import Store
            from getalmnc.worker import identity
            store = Store(Path(home) / "almnc.db")
            Memory(store)
            ident = identity({"session": "s", "worktree": "C:/wt/a", "config_home": "C:/cfg", "feature": "f"})
            self.assertEqual((ident["worktree"], ident["config_home"]), ("C:/wt/a", "C:/cfg"))
            layers.remember(store, ident)
            row = store.run("select worktree, config_home from identity where session = 's'")[0]
            self.assertEqual((row["worktree"], row["config_home"]), ("C:/wt/a", "C:/cfg"))
            store.close()


if __name__ == "__main__":
    unittest.main()
