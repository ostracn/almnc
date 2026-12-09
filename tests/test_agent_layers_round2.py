import json, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import golden_rewrite  # noqa: F401
from getalmnc import agents, library, mcp
from getalmnc.memory import Memory
from getalmnc.store import Store

SECRET = "quagga"


def mem():
    return Memory(Store(Path(tempfile.mkdtemp()) / "almnc.db"))


def reply(text):
    return {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}


def work(prompt, tag):
    group = [{"role": "user", "content": prompt}]
    for i in range(6):
        group.append({"role": "assistant", "content": [{"type": "tool_use", "id": f"t{tag}{i}", "name": "Read", "input": {"file_path": f"src/{tag}{i}.py"}}]})
        group.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{tag}{i}", "content": f"{SECRET} out {tag}{i}"}]})
    return group


class EveryToolIsGated(unittest.TestCase):
    GATED = {"memory_search", "memory_read", "memory_projects", "memory_list", "memory_handover", "memory_user_messages", "library_find"}
    OPEN = {"errors"}

    def test_the_gate_table_names_every_tool(self):
        self.assertEqual({t["name"] for t in mcp.TOOLS}, self.GATED | self.OPEN)

    def test_a_default_caller_gets_no_stored_text_from_any_gated_tool(self):
        m = mem()
        m.store.run("insert into project (key, name, root, first_seen, last_seen) values ('pp', 'pp', '', 0, 0)")
        m.index("L", "s", "pp", work(f"owner {SECRET} plan", "l"), reply(f"owner {SECRET} done"), finished=True)
        library.record(m, "L", work(f"owner {SECRET} plan", "l") + [{"role": "assistant", "content": reply("x")["content"]}], 0)
        lead = m.convo_of("L")["id"]
        node = m.leaves("L")[0]
        calls = {"memory_search": [{"query": SECRET, "project": "all"}, {"conversation": lead}],
                 "memory_read": [{"id": node}, {"id": node, "full": True}, {"result": "tl0"}],
                 "memory_projects": [{}], "memory_list": [{"project": "all"}], "memory_handover": [{}, {"conversation": lead}],
                 "memory_user_messages": [{"project": "all"}, {"conversation": lead}], "library_find": [{"query": f"owner {SECRET} plan"}]}
        self.assertEqual(set(calls), self.GATED)
        for name, variants in calls.items():
            for args in variants:
                with self.subTest(tool=name, args=args):
                    self.assertNotIn(SECRET, mcp.call(m, name, args, os.getcwd(), "someone").lower())
        self.assertIn(SECRET, mcp.call(m, "memory_read", {"id": node, "full": True}, os.getcwd(), None))


class ReportsAreOwnerOnly(unittest.TestCase):
    def test_inspection_and_error_kinds_and_recall_findings_need_the_owner(self):
        m = mem()
        m.store.run("insert into project (key, name, root, first_seen, last_seen) values ('pp', 'pp', '', 0, 0)")
        m.store.run("insert into logerror (\"where\", error) values ('x', ?)", (f"{SECRET} boom",))
        for kind in ("inspection", "error"):
            args = {"query": SECRET, "kind": kind}
            self.assertEqual(mcp.call(m, "memory_search", args, os.getcwd(), "someone"), "Nothing stored matches.")
        self.assertIn(SECRET, mcp.call(m, "memory_search", {"query": SECRET, "kind": "error"}, os.getcwd(), None))
        m.store.run("insert into finding (project, file, line, text, pr, sha, agent) values ('pp', 'a.py', 1, ?, '', '', '')", (f"{SECRET} finding",))
        self.assertNotIn(SECRET, m.recall("pp", "look at a.py", "lane", 3000, agent_type="someone"))


class OneNormaliser(unittest.TestCase):
    def test_usage_counts_find_rows_for_any_spelling_of_the_header(self):
        m = mem()
        m.index("L", "s", "pp", work("owner task", "l"), reply("ok"), finished=True)
        p = m.convo_of("L")["id"]
        for n, header in enumerate(("Zed", "", "lead")):
            g = work(f"sub task {n}", f"s{n}")
            m.index(f"S{n}", "s", "pp", g, reply("ok"), finished=True, parent=p, agent_type=header)
            library.record(m, f"S{n}", g + [{"role": "assistant", "content": reply("ok")["content"]}], 0)
        for spelling in ("zed", "ZED", " Zed "):
            self.assertEqual(library.recently_used(m.store, "tool", "pp", agent_type=spelling).get("Read"), 1, spelling)
        for spelling in ("", "lead", "agent", "Lead"):
            self.assertEqual(library.recently_used(m.store, "tool", "pp", agent_type=spelling).get("Read"), 2, spelling)


class ScanSkipsWhatIsNotInstalled(unittest.TestCase):
    def test_marketplace_clones_and_skill_agents_are_skipped_and_names_are_trimmed(self):
        home = Path(tempfile.mkdtemp())
        for rel, text in (("agents/a.md", "---\nname: \"Quoted\"\n---\n"), ("agents/noname.md", "no front matter"),
                          ("plugins/marketplaces/m/p/agents/clone.md", "x"), ("plugins/cache/m/p/1/skills/s/agents/inner.md", "x"),
                          ("plugins/cache/m/p/1/agents/in.md", "x"), ("plugins/cache/m/p/1/.claude-plugin/plugin.json", "{bad")):
            f = home / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        os.environ["CLAUDE_CONFIG_DIR"] = str(home)
        try:
            self.assertEqual(agents.scan(), ["Quoted", "noname", "p:in"])
        finally:
            del os.environ["CLAUDE_CONFIG_DIR"]


if __name__ == "__main__":
    unittest.main()
