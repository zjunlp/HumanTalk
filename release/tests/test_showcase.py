import hashlib
import importlib.util
import json
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPACE = ROOT / "huggingface/studio"
SPEC = importlib.util.spec_from_file_location("build_showcase", ROOT / "tools/build_showcase.py")
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


class ShowcaseTests(unittest.TestCase):
    def test_reproducible_standalone_space(self):
        page = (SPACE / "index.html").read_text(encoding="utf-8")
        self.assertEqual(page, builder.build())
        self.assertNotIn("@@", page)
        self.assertNotRegex(page, r'<(?:script|link|img)[^>]+(?:src|href)=["\']https?://')
        self.assertIn("connect-src 'none'", page)
        self.assertIn("sdk: static", (SPACE / "README.md").read_text(encoding="utf-8"))

    def test_inputs_and_outputs_match_1704(self):
        expected = {"academic": (141, "cbf6ae57344b5f22b915f08406e1cf435901062d5ee54afa0e8d3585cea4ee8b"),
                    "readme": (292, "09bf1c753f1f2c41a33fb285f98cae5628014ce9d5eedad9dda3a6bb8a009dc1"),
                    "skill": (326, "9fc557f2e7f15ecfe14a478a301951b3339f2aec0bda615452fe85bfa85c9c1c")}
        info = json.loads((ROOT / "showcase/samples.json").read_text(encoding="utf-8"))
        self.assertEqual(info["checkpoint"], 1704)
        fixtures = {case["id"]: case for case in json.loads((ROOT / "tests/fixtures/real_smoke_cases.json").read_text(encoding="utf-8"))}
        self.assertEqual([case["id"] for case in info["examples"]], list(expected))
        for case in info["examples"]:
            key = case["id"]
            self.assertEqual(case["source"], fixtures[key]["source"])
            self.assertEqual(case["literals"], fixtures[key]["protected_literals"])
            self.assertEqual((len(case["output"]), hashlib.sha256(case["output"].encode()).hexdigest()), expected[key])
        self.assertEqual({name: sum(counts) for name, counts in info["splits"].items()}, {"train": 6801, "validation": 926, "test": 929})

    def test_showcase_links_exist_in_local_readmes(self):
        for card in (ROOT.parent / "README.md", ROOT / "docs/github_readme.md", ROOT / "huggingface/README.md"):
            text = card.read_text(encoding="utf-8")
            self.assertIn("<details>", text)
            for suffix in ("media/cover.png", "media/proof.png", "studio/index.html"):
                links = re.findall(r"\]\(([^\s()]*" + re.escape(suffix) + r")\)", text)
                self.assertTrue(links, f"{card.name}: {suffix}")
                for link in links:
                    self.assertTrue((card.parent / link).is_file(), link)
