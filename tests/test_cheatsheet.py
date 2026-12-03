import copy
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from helpers import Rig, sse
from test_routing import LARGE, MAIN, MEDIUM, SMALL, SetProject, body, convo, sub_headers

from helpers import playbook

from getalmnc import cheatsheet, cli, config, proxy as proxy_mod, request as rq
from getalmnc.cheatsheet import CheatsheetLayer
from getalmnc.routing import RoutingLayer
from getalmnc.store import State, Store

IDENTITY = "You are Claude Code, Anthropic's official CLI for Claude."
CACHE = {"type": "ephemeral"}


def claude_system():
    """The shape Claude Code sends: a billing line, its identity, then the main prompt, two of them cached."""
    return [{"type": "text", "text": "x-anthropic-billing-header: cc_version=1"},
            {"type": "text", "text": IDENTITY, "cache_control": CACHE},
            {"type": "text", "text": "Main prompt.", "cache_control": CACHE}]


def ctx(klass="main", agent="", agent_type="", mode="on", lean=False, **start):
    cfg = config.load()
    cfg["cheatsheet"]["mode"] = mode
    cfg["startup"]["lean_rules"] = lean  # the other tests are about the model sheets; LeanTest turns it on
    cfg["startup"].update(start)
    return SimpleNamespace(cfg=cfg, kind="messages", klass=klass, agent=agent, agent_type=agent_type)


def transform(work, there):
    there.thread = rq.thread(there, work)
    CheatsheetLayer().transform(work, there)


def run(model, system=None, tools=None, **kw):
    work = body(convo([{"text": "hello"}]), model, tools=tools, system=claude_system() if system is None else system)
    transform(work, ctx(**kw))
    return work


def cache_marks(data):
    return json.dumps(data).count('"cache_control"')


class Fresh(unittest.TestCase):
    def setUp(self):
        cheatsheet.read.cache_clear()
        self.addCleanup(cheatsheet.read.cache_clear)


class TextTest(Fresh):
    def test_every_family_gets_the_one_lead_sheet(self):
        want = cheatsheet.read("lead") + "\n\n" + cheatsheet.read("skills")
        for model in (LARGE, MEDIUM, SMALL, "claude-fable-1", "claude-mythos-2", "Claude-OPUS-4-1"):
            self.assertEqual(cheatsheet.text_for(model), want)
        self.assertNotIn("## Lean changes", want)
        self.assertLessEqual(len(cheatsheet.read("lead").split()), 640)

    def test_lead_sheet_orders_verifier_pr_then_owner_choice(self):
        text = cheatsheet.read("lead")
        self.assertLess(text.index("verifier ("), text.index("gh pr create"))
        self.assertLess(text.index("gh pr create"), text.index("reviewer or inspector"))
        self.assertNotIn("none: AskUserQuestion", text)

    def test_lead_sheet_sends_checking_to_the_agents(self):
        text = cheatsheet.read("lead")
        for needle in ("verifier", "reviewer", "do not resume the old agent", "real sample"):
            self.assertIn(needle, text)

    def test_every_sheet_points_at_the_code_tools(self):
        for model in (LARGE, MEDIUM, SMALL, "claude-fable-1"):
            for sub in (False, True):
                self.assertIn("call code_history / code_related before running git log", " ".join(cheatsheet.text_for(model, sub).split()))

    def test_other_models_get_nothing(self):
        for model in ("some-model", ""):
            self.assertEqual(cheatsheet.text_for(model), "")
            self.assertEqual(run(model)["system"], claude_system())

    def test_the_users_copy_wins(self):
        home = tempfile.mkdtemp(prefix="almnc-sheet-")
        os.makedirs(os.path.join(home, "cheatsheets"))
        with open(os.path.join(home, "cheatsheets", "lead.md"), "w", encoding="utf-8") as handle:
            handle.write("My own rules.\n")
        with mock.patch.dict(os.environ, {"ALMNC_HOME": home}):
            self.assertEqual(cheatsheet.text_for(SMALL), "My own rules.\n\n" + cheatsheet.read("skills"))
            self.assertEqual(cheatsheet.text_for(MEDIUM), cheatsheet.text_for(SMALL))
            self.assertIn("almnc:adopt", cheatsheet.skills())  # files without a copy stay packaged


class LayerTest(Fresh):
    def test_appended_to_the_last_text_block_without_touching_cache_marks(self):
        work = run(MEDIUM)
        before = claude_system()
        self.assertEqual(len(work["system"]), 3)
        self.assertEqual([b.get("cache_control") for b in work["system"]], [b.get("cache_control") for b in before])
        self.assertEqual(work["system"][:2], before[:2])
        self.assertEqual(work["system"][2]["text"], "Main prompt.\n\n" + cheatsheet.text_for(MEDIUM))
        self.assertEqual(cache_marks(work), cache_marks(body(convo([{"text": "hello"}]), MEDIUM, system=before)))

    def test_a_string_or_single_block_system_gets_a_block_after_it(self):
        sheet = cheatsheet.text_for(SMALL)
        self.assertEqual(run(SMALL, system=IDENTITY)["system"], [{"type": "text", "text": IDENTITY}, {"type": "text", "text": sheet}])
        one = [{"type": "text", "text": IDENTITY, "cache_control": CACHE}]
        self.assertEqual(run(SMALL, system=copy.deepcopy(one))["system"], one + [{"type": "text", "text": sheet}])

    def test_never_added_twice(self):
        for system in (claude_system(), IDENTITY):
            work = run(LARGE, system=system)
            once = copy.deepcopy(work)
            transform(work, ctx())
            self.assertEqual(work, once)

    def test_threads_get_it_and_other_requests_do_not(self):
        sheet = cheatsheet.text_for(MEDIUM)
        self.assertTrue(run(MEDIUM, klass="subagent", agent="a1")["system"][-1]["text"].endswith(cheatsheet.text_for(MEDIUM, True)))
        self.assertTrue(run(MEDIUM, klass="subagent", agent="a1", agent_type="fork")["system"][-1]["text"].endswith(sheet))
        self.assertEqual(run(MEDIUM, tools=[])["system"], claude_system())  # titles and quota checks carry no tools
        self.assertEqual(run(MEDIUM, klass="title")["system"], claude_system())

    def test_main_thread_text_is_the_full_sheet_and_a_fork_gets_the_same(self):
        for model in (LARGE, MEDIUM, SMALL):
            full = "Main prompt.\n\n" + cheatsheet.text_for(model)
            self.assertEqual(run(model)["system"][-1]["text"], full)
            self.assertEqual(run(model, klass="subagent", agent="a1", agent_type="fork")["system"][-1]["text"], full)

    def test_a_sub_agent_gets_the_short_rules_and_the_skills_except_on_haiku(self):
        agent, skills = cheatsheet.read("agent"), cheatsheet.skills(sub=True)
        for model in (LARGE, MEDIUM):
            text = run(model, klass="subagent", agent="a1")["system"][-1]["text"]
            self.assertEqual(text, "Main prompt.\n\n" + agent + "\n\n" + skills)
        text = run(SMALL, klass="subagent", agent="a1")["system"][-1]["text"]
        self.assertEqual(text, "Main prompt.\n\n" + agent)
        self.assertNotIn(cheatsheet.read("lead"), json.dumps(run(LARGE, klass="subagent", agent="a1")))
        self.assertEqual(run("some-model", klass="subagent", agent="a1")["system"], claude_system())

    def test_the_users_agent_copy_is_used(self):
        home = tempfile.mkdtemp(prefix="almnc-sheet-")
        os.makedirs(os.path.join(home, "cheatsheets"))
        with open(os.path.join(home, "cheatsheets", "agent.md"), "w", encoding="utf-8") as handle:
            handle.write("Be brief.\n")
        with mock.patch.dict(os.environ, {"ALMNC_HOME": home}):
            self.assertEqual(cheatsheet.text_for(SMALL, True), "Be brief.")
            self.assertEqual(cheatsheet.text_for(LARGE, True), "Be brief.\n\n" + cheatsheet.skills(sub=True))
            self.assertIn(cheatsheet.read("lead"), cheatsheet.text_for(LARGE))  # the full sheet is untouched

    def test_mode_off(self):
        self.assertEqual(run(LARGE, mode="off")["system"], claude_system())


NOTE = cheatsheet.HANDBACK_NOTE.format(agent_type="general-purpose")


class NoteTest(Fresh):
    """The cold-return note: one fixed last system block, on from the first request that shows it."""

    def setUp(self):
        super().setUp()
        self.state = State(Path(tempfile.mkdtemp(prefix="almnc-note-")) / "state.db")

    def go(self, tokens, sub=True, convo_id="a1"):
        work = body(convo([{"text": "hello"}]), SMALL, tools=[{"name": "Read"}], system=claude_system())
        there = ctx(klass="subagent" if sub else "main", agent="a1" if sub else "")
        there.state, there.lane, there.stats = self.state, convo_id, {}
        self.state.put(f"usage:{convo_id}", {"messages": len(work["messages"]), "tokens": tokens})
        transform(work, there)
        return work["system"]

    def test_the_note_carries_the_marker_and_the_lead_rule_answers_it(self):
        self.assertIn("HANDOVER: continue with a fresh general-purpose agent", NOTE)
        self.assertIn("almnc:handover", NOTE)
        rules = (Path(cheatsheet.__file__).parent / "cheatsheets" / "lead.md").read_text(encoding="utf-8")
        self.assertIn("HANDOVER: continue with a fresh <type>", rules)
        self.assertIn("do not resume the old agent", rules)

    def test_every_thread_is_told_a_removed_result_is_read_back_by_id(self):
        for sub in (False, True):
            with self.subTest(sub=sub):
                text = " ".join(b.get("text", "") for b in self.go(1000, sub=sub))
                self.assertIn("Almnc removed this tool result", text)
                self.assertIn("memory_read", text)
                self.assertIn("never rebuild", text)

    def test_cold_note_follows_a_cold_compaction_only(self):
        self.assertNotIn(NOTE, json.dumps(self.go(1000, sub=False)))
        self.state.put("coldnote:a1", {"on": 1})
        self.assertEqual(self.go(1000, sub=True)[-1]["text"], NOTE)  # a sub-agent returning cold gets it too
        first = self.go(1000, sub=False)
        self.assertNotIn(NOTE, [block.get("text") for block in first])
        self.assertEqual(self.go(2000, sub=False), first)


class LeanTest(Fresh):
    def sheet(self, model, **kw):
        return run(model, **{"lean": True, **kw})["system"][-1]["text"]

    def test_a_builder_gets_the_short_rules_and_the_lean_rules_like_any_sub_agent(self):
        lean = cheatsheet.lean_text(ctx(lean=True).cfg)
        for agent_type in ("almnc:builder", "builder"):
            text = self.sheet(LARGE, klass="subagent", agent="a1", agent_type=agent_type)
            self.assertIn(lean, text, agent_type)
            self.assertIn(cheatsheet.read("agent"), text, agent_type)

    def test_the_main_thread_has_the_lead_sheet_only_and_a_sub_agent_gets_the_lean_rules_first(self):
        lean = cheatsheet.lean_text(ctx(lean=True).cfg)
        self.assertIn("Lean changes", lean)
        for model in (LARGE, MEDIUM, SMALL):
            self.assertEqual(self.sheet(model), "Main prompt.\n\n" + cheatsheet.text_for(model))
            self.assertNotIn("## Lean changes", self.sheet(model))
            self.assertEqual(self.sheet(model, klass="subagent", agent="a1"),
                             "Main prompt.\n\n" + lean + "\n\n" + cheatsheet.text_for(model, True))
            self.assertEqual(self.sheet(model, klass="subagent", agent="a1", agent_type="fork"), self.sheet(model))

    def test_every_model_gets_it_and_a_request_without_tools_does_not(self):
        lean = cheatsheet.lean_text(ctx(lean=True).cfg)
        self.assertTrue(self.sheet("some-model", klass="subagent", agent="a1").endswith(lean))
        self.assertTrue(self.sheet(LARGE, mode="off", klass="subagent", agent="a1").endswith(lean))
        self.assertEqual(run(MEDIUM, tools=[], lean=True)["system"], claude_system())

    def test_the_cache_marks_stay_and_the_bytes_never_change_between_requests(self):
        first, second = (run(LARGE, lean=True, klass="subagent", agent="a1") for _ in range(2))
        self.assertEqual(json.dumps(first), json.dumps(second))
        self.assertEqual(cache_marks(first), cache_marks(claude_system()))
        once = copy.deepcopy(first)
        transform(first, ctx(klass="subagent", agent="a1", lean=True))
        self.assertEqual(first, once)

    def test_off_and_a_text_of_your_own(self):
        self.assertEqual(run(LARGE, lean=False, mode="off")["system"], claude_system())
        self.assertEqual(self.sheet("some-model", klass="subagent", agent="a1", lean_rules_text="Keep it small."), "Main prompt.\n\nKeep it small.")

    def test_levels(self):
        full = cheatsheet.lean_text(ctx(lean=True).cfg)
        lite = cheatsheet.lean_text(ctx(lean=True, lean_level="lite").cfg)
        ultra = cheatsheet.lean_text(ctx(lean=True, lean_level="ultra").cfg)
        self.assertTrue(lite.startswith(full) and "Level: lite" in lite)
        self.assertTrue(ultra.startswith(full) and "question the request" in ultra)
        self.assertEqual(cheatsheet.lean_text(ctx(lean=True, lean_level="nonsense").cfg), full)


class ProxyTest(Fresh):
    def setUp(self):
        super().setUp()
        self.store = Store(os.path.join(tempfile.mkdtemp(prefix="almnc-sheet-"), "a.db"))
        self.state = State(self.store.path.with_name("state.db"))
        self.addCleanup(self.store.close)

    def start(self, respond=None, mode="off"):
        self.rig = Rig(respond=respond, layers=[SetProject(), RoutingLayer(), CheatsheetLayer()], store=self.store, state=self.state,
                       overrides={"routing.mode": mode, "startup.lean_rules": False})
        self.addCleanup(self.rig.close)

    def system_of(self, index):
        return json.dumps(self.rig.sent(index)["system"])

    def test_a_conversation_sends_the_same_system_bytes_every_time(self):
        self.start()
        first = convo([{"text": "hi"}])
        self.rig.messages(body(first, SMALL, system=claude_system()), extra=MAIN)
        self.rig.messages(body(convo([{"text": "hi"}, {"text": "and more"}]), SMALL, system=claude_system()), extra=MAIN)
        raw = [r["body"] for r in self.rig.upstream.requests]
        cut = [b[b.index(b'"system"'):b.index(b'"tools"')] for b in raw]
        self.assertEqual(len(set(cut)), 1)
        self.assertIn(json.dumps(cheatsheet.text_for(SMALL))[1:-1].encode(), cut[0])

    def test_a_sub_agent_sends_the_same_system_bytes_every_time(self):
        self.start()
        self.rig.messages(body(convo([{"text": "hi"}]), LARGE, system=claude_system()), extra=sub_headers())
        self.rig.messages(body(convo([{"text": "hi"}, {"text": "and more"}]), LARGE, system=claude_system()), extra=sub_headers())
        raw = [r["body"] for r in self.rig.upstream.requests]
        cut = [b[b.index(b'"system"'):b.index(b'"tools"')] for b in raw]
        self.assertEqual(len(cut), 2)
        self.assertEqual(cut[0], cut[1])
        self.assertIn(json.dumps(cheatsheet.text_for(LARGE, True))[1:-1].encode(), cut[0])
        self.assertNotIn(b"(Opus)", cut[0])

    def test_the_sheet_follows_the_routed_model_and_the_fallback(self):
        def respond(req):
            if json.loads(req["body"])["model"] == LARGE:
                return 404, {"content-type": "application/json"}, b'{"type":"error","error":{"message":"model"}}'
            return 200, {"content-type": "text/event-stream"}, sse()
        self.start(respond, mode="all")
        status, _, _ = self.rig.messages(body(convo([{"text": "design a plugin system"}]), MEDIUM, system=claude_system()), extra=MAIN)
        self.assertEqual(status, 200)
        sent = [json.loads(r["body"]) for r in self.rig.upstream.requests]
        self.assertEqual([s["model"] for s in sent], [LARGE, MEDIUM])
        self.assertTrue(sent[0]["system"][-1]["text"].endswith(cheatsheet.text_for(LARGE)))
        self.assertTrue(sent[1]["system"][-1]["text"].endswith(cheatsheet.text_for(MEDIUM)))
        self.assertNotIn("(Opus)", json.dumps(sent[1]))

    def test_a_refused_sheet_goes_out_as_the_original(self):
        def respond(req):
            if b"How to work here" in req["body"]:
                return 400, {"content-type": "application/json"}, b'{"type":"error","error":{"message":"bad"}}'
            return 200, {"content-type": "text/event-stream"}, sse()
        self.start(respond)
        raw = json.dumps(body(convo([{"text": "hi"}]), MEDIUM, system=claude_system())).encode()
        status, _, _ = self.rig.messages(raw, extra=MAIN)
        self.assertEqual(status, 200)
        self.assertEqual(self.rig.upstream.requests[-1]["body"], raw)

    def test_the_full_proxy_includes_the_layer_after_routing(self):
        with mock.patch.object(proxy_mod, "Proxy", side_effect=lambda cfg, layers, **_: layers):
            layers = [type(layer).__name__ for layer in proxy_mod.build(config.load())]
        self.assertEqual(layers.index("CheatsheetLayer"), layers.index("RoutingLayer") + 1)


class IndexTest(Fresh):
    def setUp(self):
        super().setUp()
        self.home = tempfile.mkdtemp(prefix="almnc-sheet-")
        patch = mock.patch.dict(os.environ, {"ALMNC_HOME": self.home})
        patch.start()
        for undo in (patch.stop, cheatsheet.index.cache_clear, lambda: shutil.rmtree(self.home, True)):
            self.addCleanup(undo)
        cheatsheet.index.cache_clear()

    def save(self, name="weekly-report", **over):
        playbook.save({"name": name, "title": "Weekly report", "when": "w", "triggers": ["weekly report"], "steps": ["Run it"], "source": "owner", **over})

    def sent(self, inject=True, model=MEDIUM, enabled=True, **kw):
        work = body(convo([{"text": "hello"}]), model, system=claude_system())
        there = ctx(**kw)
        there.cfg["playbooks"].update(inject=inject, enabled=enabled)
        transform(work, there)
        return work

    def test_nothing_without_playbooks(self):
        self.assertEqual(cheatsheet.index(), "")
        self.assertEqual(self.sent()["system"][-1]["text"], "Main prompt.\n\n" + cheatsheet.text_for(MEDIUM))

    def test_the_sheet_ends_with_the_playbooks_on_hand(self):
        self.save("b-report")
        self.save("a-report")
        listing = cheatsheet.index()
        self.assertIn("# Playbooks on hand", listing)
        self.assertLess(listing.index("- a-report: Weekly report"), listing.index("- b-report: Weekly report"))
        self.assertTrue(self.sent()["system"][-1]["text"].endswith(cheatsheet.text_for(MEDIUM) + "\n\n" + listing))

    def test_the_list_is_by_name_only_for_playbooks_that_apply_everywhere_with_one_line_titles(self):
        self.save("b-report", title="Weekly\nreport   here")
        self.save("a-report")
        self.save("c-report", project="some/project")
        playbook.bump("a-report")  # use counts must not change the order
        playbook.bump("b-report")
        playbook.bump("b-report")
        lines = cheatsheet.index().splitlines()[-2:]
        self.assertEqual(lines, ["- a-report: Weekly report", "- b-report: Weekly report here"])
        self.assertNotIn("c-report", cheatsheet.index())

    def test_main_thread_and_forks_get_the_list_other_threads_and_haiku_do_not(self):
        self.save()
        plain = cheatsheet.text_for(MEDIUM)
        self.assertIn("Playbooks on hand", self.sent()["system"][-1]["text"])
        fork = self.sent(klass="subagent", agent="a1", agent_type="fork")["system"][-1]["text"]
        self.assertEqual(fork, self.sent()["system"][-1]["text"])  # a fork shares its parent's cached prefix
        self.assertEqual(self.sent(klass="subagent", agent="a1")["system"][-1]["text"], "Main prompt.\n\n" + cheatsheet.text_for(MEDIUM, True))
        self.assertEqual(self.sent(model=SMALL)["system"][-1]["text"], "Main prompt.\n\n" + cheatsheet.text_for(SMALL))

    def test_not_added_when_inject_or_the_playbooks_are_off(self):
        self.save()
        self.assertIn("Playbooks on hand", json.dumps(self.sent()))
        self.assertEqual(self.sent(inject=False)["system"][-1]["text"], "Main prompt.\n\n" + cheatsheet.text_for(MEDIUM))
        self.assertEqual(self.sent(enabled=False)["system"][-1]["text"], "Main prompt.\n\n" + cheatsheet.text_for(MEDIUM, playbooks=False))  # playbooks off: the sheet stops pointing at them

    def test_the_list_follows_the_playbook_settings_not_the_cheatsheet(self):
        self.save()
        alone = "Main prompt.\n\n" + cheatsheet.index()
        self.assertEqual(self.sent(mode="off")["system"][-1]["text"], alone)  # the sheet is off, the list is not
        self.assertEqual(self.sent(model="some-model")["system"][-1]["text"], alone)  # a model with no sheet still gets it
        self.assertEqual(self.sent(mode="off", enabled=False)["system"], claude_system())

    def test_a_broken_playbook_folder_gives_nothing(self):
        Path(self.home, "playbooks").write_text("a file where the folder should be")
        self.assertEqual(cheatsheet.index(), "")


class CommandTest(Fresh):
    def test_show_and_path(self):
        with mock.patch("builtins.print") as shown:
            self.assertEqual(cli._cheatsheet(["show", "haiku"]), 0)
            self.assertEqual(cli._cheatsheet(["path"]), 0)
            self.assertEqual(cli._cheatsheet(["show", "gpt"]), 2)
        text = "\n".join(str(c.args[0]) for c in shown.call_args_list)
        self.assertIn(cheatsheet.text_for(SMALL), text)
        self.assertIn("haiku: about", text)
        self.assertIn(str(config.home() / "cheatsheets"), text)

    def test_show_agent(self):
        with mock.patch("builtins.print") as shown:
            self.assertEqual(cli._cheatsheet(["show", "agent"]), 0)
        text = "\n".join(str(c.args[0]) for c in shown.call_args_list)
        self.assertIn(cheatsheet.text_for(LARGE, True), text)
        self.assertIn("agent, Haiku: about", text)


class SkillsSheetTest(unittest.TestCase):
    def test_a_subagent_is_not_told_to_hand_work_on_and_playbooks_off_drops_their_line(self):
        self.assertEqual(cheatsheet.skills(), cheatsheet.read("skills"))
        self.assertNotIn("Hand a self-contained", cheatsheet.skills(sub=True))
        self.assertIn("almnc:adopt", cheatsheet.skills(sub=True))
        self.assertIn("playbook_run", cheatsheet.skills())
        self.assertNotIn("playbook_run", cheatsheet.skills(playbooks=False))


class HandoverSkillTest(unittest.TestCase):
    def test_skill_exists_and_carries_the_marker(self):
        text = (Path(cheatsheet.__file__).parent / "bundle" / "almnc" / "skills" / "handover" / "SKILL.md").read_text(encoding="utf-8")
        marker = cheatsheet.HANDBACK_NOTE.rsplit("HANDOVER:", 1)[1].format(agent_type="<agent_type>")
        self.assertIn("HANDOVER:" + marker, text)
        self.assertIn("name: handover", text)


class PlanningSkillsTest(unittest.TestCase):
    BUNDLE = Path(cheatsheet.__file__).parent / "bundle"
    NAMES = ("grilling", "writing-plans", "decision-records")

    def test_the_three_planning_skills_ship_with_their_name_and_credit(self):
        sources = (self.BUNDLE / "SOURCES.md").read_text(encoding="utf-8")
        for name in self.NAMES:
            text = (self.BUNDLE / "almnc" / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("name: " + name, text)
            self.assertIn("almnc/skills/" + name, sources)
            for word in ("graphify", "floorplan", "superpowers"):
                self.assertNotIn(word, text.lower(), name)

    def test_lead_sheet_starts_in_plan_mode_before_the_build_phase(self):
        text = cheatsheet.read("lead")
        self.assertLess(text.index("## Plan"), text.index("## Build"))
        for needle in ("plan mode", "`grilling`", "`writing-plans`", "`decision-records`"):
            self.assertIn(needle, text.split("## Build")[0])
        self.assertIn("Ask only when two readings", text.split("## Build")[1])
        self.assertNotIn("artisan", text)


if __name__ == "__main__":
    unittest.main()
