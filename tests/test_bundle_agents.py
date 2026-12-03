import re
import unittest
import yaml
from getalmnc import mcp
from pathlib import Path

from getalmnc.cli import COMMANDS

BUNDLE = Path(__file__).resolve().parent.parent / "src" / "getalmnc" / "bundle" / "almnc"
AGENTS = sorted((BUNDLE / "agents").glob("*.md"))
SKILLS = sorted((BUNDLE / "skills").glob("*/SKILL.md"))
TICKED = re.compile(r"`([^`\n]+)`")
SKILL_REF = re.compile(r"^(\w[\w-]*):([\w-]+)$")
CMD_REF = re.compile(r"^almnc (\w[\w-]*)")
JS_FILE = re.compile(r"\w\.tsx?\b")
READ_ONLY = ("inspector", "instructor", "surveyor")


def _front(path):
    parts = path.read_text(encoding="utf-8").split("---", 2)
    return yaml.safe_load(parts[1]) if len(parts) == 3 else {}




class BundleAgents(unittest.TestCase):
    def test_reviewer_and_inspector_share_one_output_format(self):
        sections = []
        for name in ("reviewer", "inspector"):
            text = (BUNDLE / "agents" / (name + ".md")).read_text(encoding="utf-8")
            self.assertIn("## Output Format", text, name)
            sections.append(text.split("## Output Format", 1)[1].split("\n## ", 1)[0].strip())
            for gone in ("evidence", "BLOCKED", "Required evidence keys"):
                self.assertNotIn(gone, text, (name, gone))
        self.assertEqual(sections[0], sections[1])
        for needle in ('"findings": [{"path"', '"line"', '"issue"', '"sources"', "<REVIEW BASE_SHA HEAD_SHA", "INSPECT OWNER/REPO#N"):
            self.assertIn(needle, sections[0])

    def test_pr_merge_review_skill_explains_the_review_count(self):
        text = (BUNDLE / "skills" / "pr-merge-review" / "SKILL.md").read_text(encoding="utf-8")
        for needle in ("red-check", "AskUserQuestion", "inspector"):
            self.assertIn(needle, text)

    def test_agents_exist(self):
        self.assertTrue(AGENTS)

    def test_frontmatter(self):
        for f in AGENTS:
            with self.subTest(agent=f.name):
                head = _front(f)
                for key in ("name", "description", "model", "effort"):
                    self.assertTrue(head.get(key), key)
                self.assertEqual(head.get("name"), f.stem)

    def test_every_agent_can_read_a_removed_result_back(self):
        for f in AGENTS:
            with self.subTest(agent=f.name):
                tools = [t.strip() for t in str(_front(f).get("tools") or "").split(",")]
                self.assertIn("mcp__almnc__memory_read", tools)

    def test_skill_references(self):
        for f in AGENTS + SKILLS:
            for span in TICKED.findall(f.read_text(encoding="utf-8")):
                m = SKILL_REF.match(span)
                if m and span != "plugin:skill":  # the adopt skill names the form itself
                    with self.subTest(file=str(f.relative_to(BUNDLE)), ref=span):
                        self.assertEqual(m.group(1), "almnc")
                        self.assertTrue((BUNDLE / "skills" / m.group(2) / "SKILL.md").is_file() or (BUNDLE / "agents" / f"{m.group(2)}.md").is_file(), m.group(0))

    def test_no_foreign_plugin_names(self):
        for f in AGENTS:
            for span in TICKED.findall(f.read_text(encoding="utf-8")):
                with self.subTest(agent=f.name, ref=span):
                    self.assertFalse(re.match(r"(ponytail:|crew)", span))

    def test_cli_commands_exist(self):
        for f in AGENTS + SKILLS:
            for span in TICKED.findall(f.read_text(encoding="utf-8")):
                m = CMD_REF.match(span)
                if m:
                    with self.subTest(file=str(f.relative_to(BUNDLE)), ref=span):
                        self.assertIn(m.group(1), COMMANDS)

    def test_no_javascript_leftovers(self):
        for f in AGENTS + SKILLS:
            text = f.read_text(encoding="utf-8")
            with self.subTest(file=str(f.relative_to(BUNDLE))):
                self.assertNotIn("npm ", text)
                self.assertNotIn(".catch(", text)
                self.assertIsNone(JS_FILE.search(text))

    def test_skill_tool_listed(self):
        for f in AGENTS:
            tools = _front(f).get("tools")
            names = [n for n in re.findall(r"almnc:([\w-]+)", f.read_text(encoding="utf-8")) if (BUNDLE / "skills" / n).is_dir()]
            if tools and names:
                with self.subTest(agent=f.name):
                    self.assertIn("Skill", [t.strip() for t in tools.split(",")])

    def test_read_only_agents(self):
        for name in READ_ONLY:
            with self.subTest(agent=name):
                tools = _front(BUNDLE / "agents" / f"{name}.md").get("tools", "")
                shell = set() if name == "inspector" else {"Bash", "PowerShell"}
                self.assertFalse(({"Edit", "Write"} | shell) & {t.strip() for t in tools.split(",")})

    def test_no_foreign_text(self):
        for f in AGENTS:
            text = f.read_text(encoding="utf-8")
            with self.subTest(agent=f.name):
                self.assertNotIn("ECC", text)

    def test_skill_name_matches_folder(self):
        for f in SKILLS:
            with self.subTest(skill=f.parent.name):
                self.assertEqual(_front(f).get("name"), f.parent.name)

    def test_every_agent_lists_its_tools(self):
        for f in sorted((BUNDLE / "agents").glob("*.md")):
            with self.subTest(file=f.name):
                self.assertTrue(_front(f).get("tools"))

    def test_agent_tools_match_server_and_role(self):
        available = {t["name"] for t in mcp.TOOLS}
        writes = {"memory_review"}
        for f in AGENTS:
            names = set(_front(f)["tools"].split(", "))
            grants = {n.removeprefix("mcp__almnc__") for n in names if n.startswith("mcp__almnc__")}
            with self.subTest(f=f.name):
                if f.stem in ("builder", "verifier"):
                    continue  # Their exact allowlists are checked below.
                self.assertIn("Skill", names)
                self.assertTrue(available - writes <= grants <= available)
                if f.stem in READ_ONLY:
                    self.assertEqual(grants & writes, {"memory_review"} if f.stem == "instructor" else set())

    def test_every_agent_compacts_near_100k(self):
        for f in AGENTS:
            with self.subTest(f.name):
                self.assertEqual(_front(f).get("autoCompactWindow"), None if f.stem == "inspector" else 113000)

    def test_builder_starts_lean(self):
        front = _front(BUNDLE / "agents" / "builder.md")
        self.assertIs(front.get("omitClaudeMd"), True)
        self.assertEqual(front.get("effort"), "low")
        self.assertEqual(set(front["tools"].split(", ")), {"Read", "Edit", "Write", "Bash", "mcp__almnc__memory_search", "mcp__almnc__memory_read"})

    def test_verifier_runs_checks_and_cannot_edit(self):
        path = BUNDLE / "agents" / "verifier.md"
        front = _front(path)
        self.assertEqual((front.get("model"), front.get("effort")), ("haiku", "low"))
        self.assertEqual(set(front["tools"].split(", ")), {"Read", "Bash", "Grep", "Glob", "mcp__almnc__memory_search", "mcp__almnc__memory_read"})
        text = path.read_text(encoding="utf-8")
        self.assertIn("almnc red-check", text)
        self.assertIn("PYTHONPATH=../src", text)

    def test_reviewer_agent_reads_and_runs_git_only(self):
        path = BUNDLE / "agents" / "reviewer.md"
        front = _front(path)
        self.assertEqual((front.get("model"), front.get("effort")), ("sonnet", "medium"))
        names = set(front["tools"].split(", "))
        self.assertFalse({"Edit", "Write", "PowerShell"} & names)
        self.assertTrue({"Read", "Grep", "Glob", "Bash", "Skill"} <= names)
        writes = {"memory_review"}
        grants = {n.removeprefix("mcp__almnc__") for n in names if n.startswith("mcp__almnc__")}
        self.assertFalse(grants & writes)
        self.assertIn("git diff", path.read_text(encoding="utf-8"))

    def test_no_agent_is_granted_a_pin_or_goal_tool(self):
        for f in AGENTS:
            with self.subTest(f=f.name):
                self.assertNotIn("memory_pin", _front(f)["tools"])

    def test_the_lead_cheatsheet_and_orch_pipeline_no_longer_use_the_goal_loop(self):
        sheet = BUNDLE.parent.parent / "cheatsheets" / "lead.md"
        for path in (sheet, BUNDLE / "skills" / "orch-pipeline" / "SKILL.md"):
            text = path.read_text(encoding="utf-8").lower()
            with self.subTest(path=path.name):
                self.assertNotIn("/goal", text)
                self.assertNotIn("goal pinned", text)

    def test_pr_merge_review_skill_dispatches_the_agents(self):
        self.assertFalse((BUNDLE / "skills" / "reviewer").exists())
        text = " ".join((BUNDLE / "skills" / "pr-merge-review" / "SKILL.md").read_text(encoding="utf-8").split())
        self.assertIn("name: pr-merge-review", text)
        self.assertIn("REVIEW <base", text)
        self.assertIn("INSPECT ", text)
        self.assertNotIn("do not spawn an agent", text.lower())
        self.assertIn("almnc:verifier", text)
        self.assertIn("almnc:reviewer", text)


if __name__ == "__main__":
    unittest.main()
