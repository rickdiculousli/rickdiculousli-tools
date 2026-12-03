"""The anti-slop plugin states its shared rules once per doc skill; these keep the copies and the reviewer in step."""

from pathlib import Path
import re
import unittest


PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "anti-slop"
DOC_TYPES = ("architecture", "readme", "spec", "runbook")
SECTIONS = ("In scope", "Out of scope", "Altitude test", "Rules for every doc", "Second pass")


def frontmatter(path: Path) -> tuple[str, str]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"---\n(.*?)\n---\n(.*)", text, re.DOTALL)
    if not match:
        raise AssertionError(f"{path} has no frontmatter")
    return match.group(1), match.group(2)


def sections(body: str) -> dict[str, str]:
    parts = re.split(r"^## (.+)\n", body, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2]))


class DocSkills(unittest.TestCase):
    def setUp(self):
        self.skills = {kind: sections(frontmatter(PLUGIN / "skills" / f"{kind}-doc" / "SKILL.md")[1]) for kind in DOC_TYPES}

    def test_each_doc_skill_has_the_same_sections_in_order(self):
        for kind, found in self.skills.items():
            self.assertEqual(tuple(found), SECTIONS, kind)

    def test_shared_rules_are_identical_in_every_doc_skill(self):
        rules = {found["Rules for every doc"] for found in self.skills.values()}
        self.assertEqual(len(rules), 1)

    def test_each_doc_skill_names_its_own_doc_type(self):
        for kind, found in self.skills.items():
            self.assertIn(f"Doc type: `{kind}`", found["Second pass"])

    def test_descriptions_fit_the_listing(self):
        for path in sorted((PLUGIN / "skills").glob("*/SKILL.md")):
            front, _ = frontmatter(path)
            description = re.search(r"^description: (.+)$", front, re.MULTILINE).group(1)
            self.assertLessEqual(len(description), 320, path.parent.name)
            self.assertIn(f"name: {path.parent.name}", front)


class Reviewer(unittest.TestCase):
    def setUp(self):
        self.front, self.body = frontmatter(PLUGIN / "agents" / "doc-reviewer.md")

    def test_reviewer_preloads_exactly_the_doc_skills(self):
        self.assertEqual(
            re.findall(r"^  - anti-slop:(.+)$", self.front, re.MULTILINE),
            [f"{kind}-doc" for kind in DOC_TYPES],
        )

    def test_reviewer_can_only_read_and_edit(self):
        tools = re.search(r"^tools:\n((?:  - .+\n)+)", self.front + "\n", re.MULTILINE).group(1)
        self.assertEqual(tools, "  - Read\n  - Edit\n")

    def test_reviewer_and_dispatch_skill_accept_the_same_doc_types(self):
        dispatch = frontmatter(PLUGIN / "skills" / "review-doc" / "SKILL.md")[1]
        for kind in (*DOC_TYPES, "other"):
            self.assertIn(kind, self.front, kind)
            self.assertIn(f"`{kind}`", dispatch, kind)
        for kind in DOC_TYPES:
            self.assertIn(f"`{kind}-doc`", self.body, kind)

    def test_dispatch_skill_paths_resolve_inside_the_plugin(self):
        skill_dir = PLUGIN / "skills" / "review-doc"
        self.assertTrue((skill_dir / "../../agents/doc-reviewer.md").resolve().is_file())
        for kind in DOC_TYPES:
            self.assertTrue((skill_dir / f"../{kind}-doc/SKILL.md").resolve().is_file(), kind)


class OutputStyle(unittest.TestCase):
    def test_style_keeps_the_coding_instructions(self):
        front, body = frontmatter(PLUGIN / "output-styles" / "lean-chat.md")
        self.assertIn("name: lean-chat", front)
        self.assertIn("keep-coding-instructions: true", front)
        self.assertNotIn("force-for-plugin", front)
        self.assertTrue(body.strip())


if __name__ == "__main__":
    unittest.main()
