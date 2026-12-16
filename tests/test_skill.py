from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/musicman"


class Structure(unittest.TestCase):
    def test_skill_metadata_and_linked_tools(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        header = text.split("---", 2)[1]
        self.assertIn("name: musicman\n", header)
        self.assertRegex(header, r"description: .{20,}")
        self.assertIn("$musicman", (SKILL / "agents/openai.yaml").read_text(encoding="utf-8"))
        for script in (SKILL / "scripts").glob("*.py"):
            compile(script.read_text(encoding="utf-8"), str(script), "exec")
            self.assertIn(f"(scripts/{script.name})", text)

    def test_links_exist(self):
        for f in [ROOT / "README.md", *SKILL.rglob("*.md")]:
            text = f.read_text(encoding="utf-8")
            for link in re.findall(r"\]\(([^)]+)\)", text):
                if not link.startswith(("https://", "#")):
                    self.assertTrue((f.parent / link.split("#")[0]).exists(), (f, link))
