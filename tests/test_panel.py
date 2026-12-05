import contextlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "panel-review" / "scripts"))
import panel  # noqa: E402

MANUSCRIPT = """# Association of sleep duration with incident diabetes

We followed 12,480 adults without diabetes at baseline for a median of 8.2 years.

Sleep duration was self-reported at baseline and categorised as <6, 6–8 and >8 hours.

Short sleep was associated with incident diabetes (HR 1.32, 95% CI 1.10–1.58), which proves that sleep causes diabetes.
"""

DOCUMENT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
  <w:p><w:r><w:t>Title of the study</w:t></w:r></w:p>
  <w:p/>
  <w:p><w:r><w:t xml:space="preserve">Participants were </w:t></w:r><w:r><w:t>recruited in 2010.</w:t></w:r></w:p>
  <w:tbl>
    <w:tr><w:tc><w:p><w:r><w:t>Variable</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>n</w:t></w:r></w:p></w:tc></w:tr>
    <w:tr><w:tc><w:p><w:r><w:t>Age</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>120</w:t></w:r></w:p></w:tc></w:tr>
  </w:tbl>
  <w:sdt><w:sdtContent><w:p><w:r><w:t>Inside a content control</w:t></w:r></w:p></w:sdtContent></w:sdt>
</w:body></w:document>"""


def finding(**overrides):
    base = {
        "severity": "major",
        "type": "interpretation",
        "location": ["P0004"],
        "quote": "which proves that sleep causes diabetes",
        "observation": "Causal language for an observational association.",
        "basis": "Cohort design cannot exclude residual confounding.",
        "impact": "The main conclusion overstates the evidence.",
        "request": "Rephrase as an association.",
    }
    base.update(overrides)
    return base


class PanelTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manuscript = self.root / "ms.md"
        self.manuscript.write_text(MANUSCRIPT, encoding="utf-8")
        self.review = panel.prepare(self.manuscript, self.root / "r1", None)

    def tearDown(self):
        self.tmp.cleanup()

    def seat_file(self, seat, findings, engine=None, name=None, **extra):
        engine = engine or dict((s, e) for s, _, e in panel.SEATS)[seat]
        path = self.root / (name or f"{seat}.json")
        payload = {"seat": seat, "engine": engine, "summary": "Overall view.", "strengths": [], "findings": findings}
        payload.update(extra)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def register_all(self, review, findings_by_seat=None):
        findings_by_seat = findings_by_seat or {}
        for seat, _, _ in panel.SEATS:
            panel.add(review, self.seat_file(seat, findings_by_seat.get(seat, []), name=f"{review.round}-{seat}.json"))
        return panel.Review(review.folder)


class PrepareTests(PanelTestCase):
    def test_markdown_paragraphs_are_numbered_and_panel_created(self):
        self.assertEqual(list(self.review.paragraphs), ["P0001", "P0002", "P0003", "P0004"])
        self.assertTrue(self.review.paragraphs["P0003"].startswith("Sleep duration"))
        self.assertIn("[P0002] We followed", (self.root / "r1" / "manuscript.txt").read_text(encoding="utf-8"))
        self.assertEqual(self.review.round, 1)
        self.assertEqual([s["id"] for s in self.review.panel["seats"]], ["fit", "methods", "domain", "reporting", "devil"])
        self.assertEqual(self.review.seat("methods")["engine"], "codex")

    def test_docx_reads_paragraphs_table_rows_and_content_controls(self):
        docx = self.root / "ms.docx"
        with zipfile.ZipFile(docx, "w") as archive:
            archive.writestr("word/document.xml", DOCUMENT_XML)
        self.assertEqual(
            panel.read_paragraphs(docx),
            [
                "Title of the study",
                "Participants were recruited in 2010.",
                "Variable | n",
                "Age | 120",
                "Inside a content control",
            ],
        )

    def test_pdf_and_existing_round_are_refused(self):
        with self.assertRaisesRegex(panel.ReviewError, "pdf skill"):
            panel.read_paragraphs(self.root / "ms.pdf")
        with self.assertRaisesRegex(panel.ReviewError, "already holds"):
            panel.prepare(self.manuscript, self.root / "r1", None)


class AddTests(PanelTestCase):
    def test_valid_findings_get_round_prefixed_ids(self):
        numbered = panel.add(self.review, self.seat_file("devil", [finding(), finding(severity="minor")]))
        self.assertEqual([f["id"] for f in numbered], ["R1-devil-1", "R1-devil-2"])
        saved = json.loads((self.root / "r1" / "findings.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["seats"]["devil"]["findings"][0]["quote"], "which proves that sleep causes diabetes")

    def test_quote_matching_tolerates_whitespace_and_typographic_variants(self):
        quote = "categorised as <6, 6-8   and >8 hours"  # hyphen and extra spaces vs en dash in the text
        panel.add(self.review, self.seat_file("methods", [finding(location=["P0003"], quote=quote)]))

    def test_quote_may_span_the_cited_paragraphs(self):
        quote = "median of 8.2 years. Sleep duration was"
        panel.add(self.review, self.seat_file("methods", [finding(location=["P0002", "P0003"], quote=quote)]))

    def test_invalid_findings_are_rejected_without_writing(self):
        cases = {
            "not found verbatim": finding(quote="sleep definitely causes diabetes"),
            "do not exist": finding(location=["P0099"]),
            "at least": finding(quote="proves"),
            "severity must be": finding(severity="critical"),
            "unknown field": finding(comment="x"),
            "basis is required": finding(basis=" "),
            "necessity must be": finding(necessity="nice"),
            "only allowed in a re-review": finding(follows_up="R1-devil-1", resolution="resolved"),
        }
        for message, bad in cases.items():
            with self.subTest(message=message):
                with self.assertRaisesRegex(panel.ReviewError, message):
                    panel.add(self.review, self.seat_file("devil", [finding(), bad]))
        self.assertFalse((self.root / "r1" / "findings.json").exists())

    def test_engine_must_match_panel_and_seat_must_exist(self):
        with self.assertRaisesRegex(panel.ReviewError, "does not match panel.json"):
            panel.add(self.review, self.seat_file("methods", [finding()], engine="claude"))
        with self.assertRaisesRegex(panel.ReviewError, "not on this panel"):
            panel.add(self.review, self.seat_file("statistician", [finding()], engine="claude"))

    def test_strength_quotes_are_checked(self):
        bad = {"location": ["P0002"], "quote": "followed 99,999 adults", "note": "Large cohort."}
        with self.assertRaisesRegex(panel.ReviewError, "strength 1"):
            panel.add(self.review, self.seat_file("fit", [], strengths=[bad]))

    def test_re_adding_a_seat_replaces_its_findings(self):
        panel.add(self.review, self.seat_file("devil", [finding(), finding()]))
        panel.add(self.review, self.seat_file("devil", [finding()]))
        reloaded = panel.Review(self.root / "r1")
        self.assertEqual([f["id"] for _, f in reloaded.findings()], ["R1-devil-1"])


class ReRoundTests(PanelTestCase):
    def setUp(self):
        super().setUp()
        self.r1 = self.register_all(self.review, {"devil": [finding()], "methods": [finding(severity="minor")]})
        revised = self.root / "ms-v2.md"
        revised.write_text(MANUSCRIPT.replace("which proves that sleep causes diabetes", "an association that may reflect residual confounding"), encoding="utf-8")
        self.r2 = panel.prepare(revised, self.root / "r2", self.root / "r1")

    def test_round_two_links_to_previous_findings(self):
        self.assertEqual(self.r2.round, 2)
        follow = finding(
            severity="minor",
            quote="an association that may reflect residual confounding",
            follows_up="R1-devil-1",
            resolution="resolved",
        )
        numbered = panel.add(self.r2, self.seat_file("devil", [follow], name="r2-devil.json"))
        self.assertEqual(numbered[0]["id"], "R2-devil-1")

    def test_follow_up_must_name_a_previous_finding_and_resolution(self):
        quote = "an association that may reflect residual confounding"
        with self.assertRaisesRegex(panel.ReviewError, "not a finding of the previous round"):
            panel.add(self.r2, self.seat_file("devil", [finding(quote=quote, follows_up="R1-devil-9", resolution="resolved")]))
        with self.assertRaisesRegex(panel.ReviewError, "resolution must be one of"):
            panel.add(self.r2, self.seat_file("devil", [finding(quote=quote, follows_up="R1-devil-1")]))

    def test_previous_major_findings_need_a_conclusion(self):
        r2 = self.register_all(self.r2)
        report = self.root / "r2" / "report.md"
        report.write_text("No issues remain.", encoding="utf-8")
        errors, _ = panel.check_report(r2, report)
        self.assertEqual(errors, ["previous-round major finding R1-devil-1 has no conclusion in this re-review"])
        report.write_text("R1-devil-1 resolved: the causal claim was removed (P0004).", encoding="utf-8")
        self.assertEqual(panel.check_report(r2, report)[0], [])


class ReportTests(PanelTestCase):
    def test_missing_seats_unknown_ids_and_unhandled_majors_are_errors(self):
        panel.add(self.review, self.seat_file("devil", [finding(), finding(severity="query")]))
        report = self.root / "r1" / "report.md"
        report.write_text("M1 draws on R1-methods-4.", encoding="utf-8")
        errors, notes = panel.check_report(panel.Review(self.root / "r1"), report)
        self.assertIn("seats without registered findings: fit, methods, domain, reporting", errors)
        self.assertIn("report cites findings that were never registered: R1-methods-4", errors)
        self.assertIn("major finding R1-devil-1 is not addressed in the report", errors)
        self.assertEqual(notes, ["minor/query findings not cited (fine if merged or dropped on purpose): R1-devil-2"])

    def test_complete_report_passes_and_render_lists_findings(self):
        review = self.register_all(self.review, {"devil": [finding()]})
        report = self.root / "r1" / "report.md"
        report.write_text("### M1. Causal language\nSources: R1-devil-1", encoding="utf-8")
        self.assertEqual(panel.check_report(review, report), ([], []))
        rendered = panel.render(review)
        self.assertIn("### R1-devil-1（major；interpretation）", rendered)
        self.assertIn("“which proves that sleep causes diabetes”", rendered)

    def test_command_line_reports_failure_with_exit_code(self):
        bad = self.seat_file("devil", [finding(quote="not in the manuscript at all")])
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = panel.main(["add", str(self.root / "r1"), str(bad)])
        self.assertEqual(code, 1)
        self.assertIn("was not registered", stderr.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(panel.main(["status", str(self.root / "r1")]), 0)
        self.assertIn("Missing: fit, methods, domain, reporting, devil", out.getvalue())


if __name__ == "__main__":
    unittest.main()
