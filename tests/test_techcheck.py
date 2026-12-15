import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "skills"
sys.path.insert(0, str(ROOT / "panel-review" / "scripts"))
sys.path.insert(0, str(ROOT / "editorial-screening" / "scripts"))
import panel  # noqa: E402
import techcheck  # noqa: E402

MANUSCRIPT = """Sleep duration and incident diabetes: a cohort study

Abstract

Background: Short sleep may raise diabetes risk.

Methods: We followed 1,000 adults for 8 years.

Results: Short sleep was associated with diabetes.

Keywords: sleep; diabetes; cohort

Background

Diabetes is common (Table 1). Sleep is short in many adults (Fig. 1).

Methods

We used Cox models (Figure 3). See Table 2 and Table S1.

Variable | n

Age | 120

Discussion

Short sleep 睡眠 matters.

Declarations

Ethics approval and consent to participate

Approved by the board.

References

1. Smith J. Sleep. 2020.

2. Lee K. Diabetes. 2021.
"""

PROFILE = {
    "journal": "Test Journal",
    "abstract_max_words": 25,
    "abstract_headings": ["Background", "Methods", "Results", "Conclusions"],
    "keywords": {"min": 3, "max": 10},
    "main_text_max_words": 100,
    "references_max": 1,
    "display_items_max": 5,
    "required_sections": ["Ethics approval and consent to participate", "Availability of data and materials"],
    "required_files": ["manuscript", "cover-letter"],
}


class TechcheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        ms = root / "ms.md"
        ms.write_text(MANUSCRIPT, encoding="utf-8")
        self.review = panel.prepare(ms, root / "r1", None)
        panel.add_file(self.review, ms, "manuscript")
        self.review = panel.Review(root / "r1")
        self.result = techcheck.check(self.review, PROFILE)
        self.by_item = {c["item"]: c for c in self.result["checks"]}

    def tearDown(self):
        self.tmp.cleanup()

    def pid(self, text):
        exact = [pid for pid, t in self.review.paragraphs.items() if t == text]
        return exact[0] if exact else next(pid for pid, t in self.review.paragraphs.items() if t.startswith(text))

    def test_sections_are_located_from_headings(self):
        located = self.result["located"]
        self.assertEqual(located["abstract"], [self.pid("Background: Short"), self.pid("Methods: We"), self.pid("Results: Short")])
        self.assertEqual(located["keywords"], self.pid("Keywords"))
        self.assertEqual(located["main"][0], self.pid("Background"))
        self.assertEqual(located["main"][-1], self.pid("Short sleep 睡眠"))
        self.assertEqual(located["references"], [self.pid("1. Smith"), self.pid("2. Lee")])

    def test_counts_against_limits(self):
        self.assertEqual(self.by_item["abstract words"]["status"], "pass")
        self.assertEqual(self.by_item["abstract headings"]["detail"], "missing: Conclusions")
        self.assertEqual(self.by_item["keywords"]["status"], "pass")
        self.assertEqual(self.by_item["references"]["detail"], "2 (limit 1)")
        self.assertEqual(self.by_item["references"]["status"], "fail")
        main = self.by_item["main text words (tables excluded)"]
        self.assertEqual(main["status"], "pass")
        # Background..Discussion text, table rows excluded, two CJK characters counted one each
        self.assertEqual(main["detail"], f"{techcheck.word_count(' '.join(self.main_texts()))} (limit 100)")

    def main_texts(self):
        return [self.review.paragraphs[p] for p in self.result["located"]["main"] if " | " not in self.review.paragraphs[p]]

    def test_display_item_numbering(self):
        self.assertEqual(self.by_item["table numbering"]["status"], "pass")
        figure = self.by_item["figure numbering"]
        self.assertEqual(figure["status"], "fail")
        self.assertIn("not 1..3 without gaps", figure["detail"])
        self.assertEqual(self.by_item["tables + figures"]["detail"], "4 (limit 5)")

    def test_required_sections_and_files(self):
        self.assertEqual(self.by_item["section: Ethics approval and consent to participate"]["status"], "pass")
        self.assertEqual(self.by_item["section: Availability of data and materials"]["status"], "fail")
        self.assertEqual(self.by_item["file: manuscript"]["status"], "pass")
        self.assertEqual(self.by_item["file: cover-letter"]["status"], "fail")

    def test_unlocatable_sections_are_unknown_not_guessed(self):
        tmp = Path(self.tmp.name) / "plain.md"
        tmp.write_text("Just one paragraph without headings.", encoding="utf-8")
        review = panel.prepare(tmp, Path(self.tmp.name) / "plain", None)
        checks = {c["item"]: c for c in techcheck.check(review, PROFILE)["checks"]}
        self.assertEqual(checks["abstract words"]["status"], "unknown")
        self.assertEqual(checks["references"]["status"], "unknown")

    def test_inline_declarations_and_reference_list_end(self):
        # Pattern seen in a real manuscript: inline declaration headings, then references followed by figure legends.
        text = (
            "Abstract\n\nBackground: x.\n\nKeywords: a; b; c\n\nBackground\n\nBody text here.\n\n"
            "List of abbreviations\n\nCI: confidence interval\n\nDeclarations\n\n"
            "Availability of data and materials: The harmonized datasets are available from the Gateway.\n\n"
            "Funding: This work was supported by a national grant with a long description that goes on and on and on "
            "well beyond one hundred and twenty characters in total length.\n\n"
            "References\n\n1. Smith J. Sleep. 2020.\n\n2. Lee K. Diabetes. 2021.\n\n"
            "Figure legends\n\nFig. 1 Selection of participants.\n\nTable 1 Baseline characteristics\n\nAge | 60\n"
        )
        path = Path(self.tmp.name) / "inline.md"
        path.write_text(text, encoding="utf-8")
        review = panel.prepare(path, Path(self.tmp.name) / "inline", None)
        result = techcheck.check(review, {"required_sections": ["Availability of data and materials", "Funding"]})
        checks = {c["item"]: c for c in result["checks"]}
        self.assertEqual(checks["section: Availability of data and materials"]["status"], "pass")
        self.assertEqual(checks["section: Funding"]["status"], "pass")
        self.assertEqual(checks["references"]["detail"], "2")
        main = [review.paragraphs[p] for p in result["located"]["main"]]
        self.assertEqual(main, ["Background", "Body text here."])

    def test_section_needs_heading_position_not_a_passing_mention(self):
        self.assertFalse(techcheck.section_heading_at("funding was obtained from a large national program in 2020 and 2021", "funding"))
        self.assertTrue(techcheck.section_heading_at("funding", "funding"))

    def test_thousands_separator_is_one_word(self):
        self.assertEqual(techcheck.word_count("We followed 12,480 adults"), 4)

    def test_heading_ignores_numbering_and_colon(self):
        self.assertEqual(techcheck.heading("2. Methods:"), "methods")
        self.assertIsNone(techcheck.heading("Methods: We followed adults."))


if __name__ == "__main__":
    unittest.main()
