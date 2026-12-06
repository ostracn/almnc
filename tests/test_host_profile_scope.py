"""A host's profile and role scope startup usage (decision 0002); without them nothing changes."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401  (sets ALMNC_HOME for this process)

from getalmnc import config, library, proxy  # noqa: E402
from getalmnc.pipeline import Pipeline  # noqa: E402
from getalmnc.startup import _daily  # noqa: E402
from getalmnc.worker import Worker  # noqa: E402


def body(cwd, skill):
    return {"model": "claude-sonnet-4-5", "max_tokens": 8, "tools": [{"name": "Skill", "description": "d", "input_schema": {"type": "object"}}], "system": f"Primary working directory: {cwd}", "messages": [
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "Skill", "input": {"skill": skill}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}]}


class HostProfileScope(unittest.TestCase):
    def setUp(self):
        cfg = config.load()
        layers, memory, self.store = proxy.build_layers(cfg)
        self.worker = Worker(Pipeline(cfg, state=memory.state, memory_store=self.store, layers=layers))
        self.cwd = tempfile.mkdtemp(prefix="almnc-host-")

    def send(self, session, skill, **scope):
        r = self.worker.handle({"call": "rewrite", "request_id": session, "headers": {"x-claude-code-session-id": session},
                                "body": json.dumps(body(self.cwd, skill)), **scope})
        self.assertTrue(r["ok"], r)

    def used(self, kind, scope):
        project = self.store.run("select project from host_usage where name = 'alpha'")[0]["project"]  # this test's project
        return {project: library.recently_used(self.store, kind, project, scope=scope)}

    def test_usage_is_kept_per_profile_and_role(self):
        self.send("s-a", "alpha", profile="work", role="builder")
        self.send("s-b", "beta", profile="home", role="builder")
        self.send("s-c", "gamma", profile="work", role="reviewer")
        skills = lambda scope: set().union(*[set(v) for v in self.used("skill", scope).values()])
        self.assertEqual(skills(("work", "builder")), {"alpha"})
        self.assertEqual(skills(("home", "builder")), {"beta"})
        self.assertEqual(skills(("work", "reviewer")), {"gamma"})
        self.assertIn("Skill", set().union(*[set(v) for v in self.used("tool", ("work", "builder")).values()]))

    def test_without_a_profile_nothing_is_recorded(self):
        self.send("s-none", "delta")
        self.assertEqual(self.store.run("select count(*) n from host_usage where name = 'delta'")[0]["n"], 0)

    def test_role_reaches_the_request(self):
        seen = {}
        pipeline = self.worker.pipeline
        real = pipeline.rewrite
        def spy(raw, ctx):
            seen["scope"] = (ctx.profile, ctx.role)
            return real(raw, ctx)
        pipeline.rewrite = spy
        try:
            self.send("s-r", "eps", profile="work", role="builder")
        finally:
            pipeline.rewrite = real
        self.assertEqual(seen["scope"], ("work", "builder"))

    def test_daily_snapshots_do_not_leak_between_profiles(self):
        state = {}
        frozen = lambda key, compute: state[key] if key in state else state.setdefault(key, compute())
        ctx = lambda profile, role: SimpleNamespace(state=SimpleNamespace(frozen=frozen), thread="main", agent_type="",
                                                    project="", cwd="/p", profile=profile, role=role)
        self.assertEqual(_daily(ctx("work", "builder"), "skills", lambda: ["a"]), ["a"])
        self.assertEqual(_daily(ctx("home", "builder"), "skills", lambda: ["b"]), ["b"])
        self.assertEqual(_daily(ctx("", ""), "skills", lambda: ["c"]), ["c"])


if __name__ == "__main__":
    unittest.main()
