"""Host usage must follow almux's own rules (plugins/almux/startup/worker.py and library.py), decision 0002."""
import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: E402,F401  (sets ALMNC_HOME and the src path for this process)

from getalmnc import config, library, proxy  # noqa: E402
from getalmnc.pipeline import Pipeline  # noqa: E402
from getalmnc.startup import _daily  # noqa: E402
from getalmnc.worker import Worker  # noqa: E402

TOOLS = [{"name": n, "description": "d", "input_schema": {"type": "object", "properties": {}}}
         for n in ("Read", "Skill", "ToolSearch", "Artifact")]


def body(cwd, skill, tools=True):
    b = {"model": "claude-sonnet-4-5", "max_tokens": 8, "system": f"Primary working directory: {cwd}", "messages": [
        {"role": "user", "content": f"go {skill}"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "Skill", "input": {"skill": skill}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}]}
    if tools:
        b["tools"] = TOOLS
    return b


class HostUsageAlmuxParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg = config.load()
        layers, memory, cls.store = proxy.build_layers(cfg)
        cls.worker = Worker(Pipeline(cfg, state=memory.state, memory_store=cls.store, layers=layers))

    def send(self, cwd, skill, tools=True, headers=None):
        session = "s-" + uuid.uuid4().hex
        r = self.worker.handle({"call": "rewrite", "request_id": session, "body": json.dumps(body(cwd, skill, tools)),
                                "headers": {"x-claude-code-session-id": session, **(headers or {})},
                                "profile": "work", "role": "builder"})
        self.assertTrue(r["ok"], r)

    def test_usage_is_keyed_on_the_working_directory_like_almux(self):
        # almux records and reads under ctx.cwd (worker.py: `ctx.cwd`; layers._project has no ctx.project there)
        cwd = tempfile.mkdtemp(prefix="almnc-parity-").replace("\\", "/")
        skill = "sk-" + uuid.uuid4().hex[:8]
        reads = []
        real = library.recently_used

        def spy(store, kind, project, *args, **kwargs):
            if kwargs.get("scope") or (len(args) >= 3 and args[2]):
                reads.append(project)
            return real(store, kind, project, *args, **kwargs)

        with mock.patch.object(library, "recently_used", spy):
            self.send(cwd, skill)
        written = [r["project"] for r in self.store.run("select project from host_usage where name = ?", (skill,))]
        self.assertEqual(written, [cwd])
        self.assertTrue(reads, "the tools layer read no scoped usage")
        self.assertEqual(set(reads), {cwd})
        self.assertEqual(library.recently_used(self.store, "skill", cwd, scope=("work", "builder")), {skill: 1})

    def test_daily_snapshot_under_a_profile_is_per_working_directory(self):
        state = {}
        frozen = lambda key, compute: state[key] if key in state else state.setdefault(key, compute())
        ctx = lambda cwd: SimpleNamespace(state=SimpleNamespace(frozen=frozen), thread="main", agent_type="",
                                          project="dir:same", cwd=cwd, profile="work", role="builder")
        self.assertEqual(_daily(ctx("/a"), "skills", lambda: ["a"]), ["a"])
        self.assertEqual(_daily(ctx("/b"), "skills", lambda: ["b"]), ["b"])

    def test_a_request_that_is_not_a_thread_records_nothing(self):
        # almux returns before recording when request.thread is None (worker.py: `if not ctx.thread: return None`)
        cwd = tempfile.mkdtemp(prefix="almnc-parity-").replace("\\", "/")
        skill = "sk-" + uuid.uuid4().hex[:8]
        self.send(cwd, skill, tools=False, headers={"x-claude-code-agent-id": "a-" + skill})
        self.assertEqual(self.store.run("select count(*) n from host_usage where name = ?", (skill,))[0]["n"], 0)

    def test_repeating_a_lane_does_not_make_it_recent(self):
        # almux inserts with INSERT OR IGNORE: a lane's time is when it first used a name, not its latest request
        project, scope = "/p-" + uuid.uuid4().hex, ("work", "builder")
        uses = lambda skill: [{"role": "assistant", "content": [
            {"type": "tool_use", "id": "t", "name": "Skill", "input": {"skill": skill}}]}]
        for at, lane, skill in ((100.0, "lane-b", "alpha"), (200.0, "lane-a", "beta"), (300.0, "lane-b", "alpha")):
            with mock.patch.object(library.time, "time", return_value=at):
                library.record_host_usage(self.store, scope, project, "", lane, uses(skill))
        self.assertEqual(library.recently_used(self.store, "skill", project, convos=1, scope=scope), {"beta": 1})


if __name__ == "__main__":
    unittest.main()
