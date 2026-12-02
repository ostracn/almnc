import contextlib
import copy
import io
import json
import unittest
from types import SimpleNamespace

from getalmnc import config
from getalmnc.startup import FORCE_NOTE, ForceAgentsLayer
from test_force_agents import LISTING, body as agent_body

RULE = ("**Do not spawn agents unless the user asks.** Each spawn starts cold and re-derives context you already have "
        "— it's the expensive path on this plan. A task with \"multiple angles,\" \"thorough,\" or several parts is not a "
        "request to spawn; handle it inline with your own tools. Only use this tool when the user explicitly says to use a "
        "subagent, or names one of the available agent types. This does not cover the `web-fetch` agent type where it is "
        "listed and you have no WebFetch tool of your own: it stands in for that tool, so calling it to read a page is "
        "ordinary tool use.")
BEFORE = "Launch a new agent to handle a task.\n\nWhen to use it: any time.\n\n"
AFTER = "Usage notes:\n- Always include a short description.\n"
WITH_RULE = BEFORE + RULE + "\n\n" + AFTER
WITHOUT_RULE = BEFORE + AFTER
REAL_HEAD = ("Launch a new agent to handle complex, multi-step tasks. Each agent type has specific capabilities and tools "
             "available to it.\n\nAvailable agent types are listed in messages from the system in the conversation.\n\n")
REAL_TAIL = ("\n\nWhen using the Agent tool, specify a subagent_type to select an agent: `\"fork\"` forks yourself (the fork "
             "inherits your full conversation context and always runs on your model — a `model` override is ignored); any "
             "other type — or omitting it — starts a fresh agent (general-purpose by default).\n")
FORCE_NOTE_MARK = "Almnc: subagent_type is required"


def ctx(thread="main", **startup):
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg["startup"].update(startup)
    return SimpleNamespace(cfg=cfg, kind="messages", stats={}, state=None, thread=thread, agent_type="Explore" if thread == "sub" else "",
                           lane=thread, frozen_lane="")


def body(desc=WITH_RULE):
    return agent_body(desc=desc)


def run(b, c=None):
    c = c or ctx()
    ForceAgentsLayer().transform(b, c)
    return b, c


def description(b):
    return b["tools"][1]["description"]


class StripSpawnRule(unittest.TestCase):
    def test_default_on_and_in_off_switches(self):
        self.assertIs(config.DEFAULTS["startup"]["strip_spawn_rule"], True)
        for name in ("startup", "agents"):
            self.assertIn(("startup", "strip_spawn_rule", False), config._OFF[name])

    def test_paragraph_removed_and_nothing_else_changed(self):
        b, c = run(body(), ctx(force_agents=False))
        expected = body(WITHOUT_RULE)
        self.assertEqual(b, expected)
        self.assertEqual(c.stats["strip_spawn_rule"], 1)

    def test_removed_with_force_agents_on_too(self):
        b, c = run(body())
        self.assertNotIn("Do not spawn agents", description(b))
        self.assertTrue(description(b).startswith(WITHOUT_RULE))
        self.assertIn(FORCE_NOTE_MARK, description(b))
        self.assertEqual(c.stats["strip_spawn_rule"], 1)
        self.assertIn("force_agents", c.stats)

    def test_no_paragraph_is_byte_identical_and_records_a_miss(self):
        b = body(WITHOUT_RULE)
        before = json.dumps(b)
        _, c = run(b, ctx(force_agents=False))
        self.assertEqual(json.dumps(b), before)
        self.assertEqual(c.stats["strip_spawn_rule"], 0)

    def test_real_claude_code_description_is_stripped(self):
        b, c = run(body(REAL_HEAD + RULE + REAL_TAIL), ctx(force_agents=False))
        self.assertEqual(description(b), REAL_HEAD + REAL_TAIL.lstrip("\n"))
        self.assertEqual(c.stats["strip_spawn_rule"], 1)

    def test_miss_warns_once_per_run(self):
        ForceAgentsLayer._warned = False
        log = SimpleNamespace(records=[])
        log.write = log.records.append
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            for _ in range(2):
                c = ctx(force_agents=False)
                c.proxy = SimpleNamespace(log=log)
                run(body(WITHOUT_RULE), c)
        self.assertEqual(err.getvalue().count("strip_spawn_rule found no spawn-rule paragraph"), 1)
        self.assertEqual([r["kind"] for r in log.records], ["warn"])

    def test_same_bytes_every_request_on_every_thread(self):
        for thread in ("main", "sub", "fork"):
            a, b = body(), body()
            run(a, ctx(thread)); run(a, ctx(thread)); run(b, ctx(thread))
            self.assertEqual(json.dumps(a), json.dumps(b), thread)
            self.assertNotIn("Do not spawn agents", description(a), thread)

    def test_threads_agree_with_each_other(self):
        out = [json.dumps(run(body(), ctx(t))[0]) for t in ("main", "sub", "fork")]
        self.assertEqual(out[0], out[1])
        self.assertEqual(out[0], out[2])

    def test_idempotent_on_its_own_output(self):
        for startup in ({}, {"force_agents": False}):
            once, _ = run(body(), ctx(**startup))
            twice = copy.deepcopy(once)
            _, c = run(twice, ctx(**startup))
            self.assertEqual(json.dumps(once), json.dumps(twice))
            self.assertEqual(c.stats["strip_spawn_rule"], 0)

    def test_stripping_does_not_depend_on_the_force_note(self):
        forced, _ = run(body())
        only_strip, _ = run(body(), ctx(force_agents=False))
        self.assertEqual(description(forced), description(only_strip) + FORCE_NOTE)

    def test_off_leaves_description_alone(self):
        for startup in ({"strip_spawn_rule": False, "force_agents": False}, {"strip_spawn_rule": False}):
            b = body()
            run(b, ctx(**startup))
            self.assertTrue(description(b).startswith(WITH_RULE))
            self.assertIn(RULE, description(b))

    def test_not_a_messages_request_is_untouched(self):
        for kind in ("count_tokens", "other"):
            b = body()
            before = copy.deepcopy(b)
            c = ctx(); c.kind = kind
            run(b, c)
            self.assertEqual(b, before)
            self.assertNotIn("strip_spawn_rule", c.stats)


if __name__ == "__main__":
    unittest.main()
