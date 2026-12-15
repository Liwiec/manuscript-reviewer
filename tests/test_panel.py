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

GUIDELINES_HTML = b"""<html><head><title>x</title><style>p{}</style><script>var a=1;</script></head>
<body><h2>Article types</h2><p>BMC Series journals do not consider non-commissioned pooled analyses of selected published research.</p>
<p>The abstract should not exceed 350 words.</p></body></html>"""

ENGINES = {sid: engine for sid, _, engine in panel.SCREENING + panel.REVIEWERS}
PASSING = {"tech": "pass", "ae": "pass", "desk": "send"}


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
        self.review = panel.prepare(self.manuscript, self.root / "r1", None, journal="BMC Endocrine Disorders")

    def tearDown(self):
        self.tmp.cleanup()

    def seat_file(self, seat, findings, engine=None, name=None, **extra):
        path = self.root / (name or f"{seat}.json")
        payload = {"seat": seat, "engine": engine or ENGINES.get(seat, "claude"), "summary": "Overall view.",
                   "strengths": [], "findings": findings}
        if seat in PASSING and "outcome" not in extra:
            payload["outcome"] = PASSING[seat]
        payload.update(extra)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def register_all(self, review, findings_by_seat=None, outcomes=None):
        findings_by_seat, outcomes = findings_by_seat or {}, outcomes or {}
        for seat in review.seat_ids():
            extra = {"outcome": outcomes[seat]} if seat in outcomes else {}
            panel.add(review, self.seat_file(seat, findings_by_seat.get(seat, []), name=f"{review.round}-{seat}.json", **extra))
            review = panel.Review(review.folder)
        return review


class PrepareTests(PanelTestCase):
    def test_markdown_paragraphs_are_numbered_and_panel_created(self):
        self.assertEqual(list(self.review.paragraphs), ["P0001", "P0002", "P0003", "P0004"])
        self.assertIn("[P0002] We followed", (self.root / "r1" / "manuscript.txt").read_text(encoding="utf-8"))
        self.assertEqual(self.review.round, 1)
        self.assertEqual(self.review.seat_ids("screening"), ["tech", "ae", "desk"])
        self.assertEqual(self.review.seat_ids("reviewer"), ["fit", "methods", "domain", "reporting", "devil"])
        self.assertEqual(self.review.seat("fit")["name"], "贡献与创新性")
        self.assertEqual(self.review.seat("methods")["engine"], "codex")
        self.assertEqual(self.review.panel["journal"], "BMC Endocrine Disorders")

    def test_docx_reads_paragraphs_table_rows_and_content_controls(self):
        docx = self.root / "ms.docx"
        with zipfile.ZipFile(docx, "w") as archive:
            archive.writestr("word/document.xml", DOCUMENT_XML)
        self.assertEqual(
            panel.read_paragraphs(docx),
            ["Title of the study", "Participants were recruited in 2010.", "Variable | n", "Age | 120", "Inside a content control"],
        )

    def test_pdf_and_existing_round_are_refused(self):
        with self.assertRaisesRegex(panel.ReviewError, "pdf skill"):
            panel.read_paragraphs(self.root / "ms.pdf")
        with self.assertRaisesRegex(panel.ReviewError, "already holds"):
            panel.prepare(self.manuscript, self.root / "r1", None)


class PackageAndSourceTests(PanelTestCase):
    def test_add_file_records_role_and_text(self):
        letter = self.root / "cover.md"
        letter.write_text("Dear Editor,\n\nWe submit our manuscript.", encoding="utf-8")
        entry = panel.add_file(self.review, letter, "cover-letter")
        self.assertEqual(entry["role"], "cover-letter")
        text = (self.root / "r1" / entry["text"]).read_text(encoding="utf-8")
        self.assertIn("We submit our manuscript.", text)
        panel.add_file(self.review, letter, "cover-letter")
        self.assertEqual(len(panel.Review(self.root / "r1").panel["package"]), 1)

    def test_add_source_from_url_strips_markup(self):
        fetched = []

        def fetch(url):
            fetched.append(url)
            return GUIDELINES_HTML, "utf-8"

        path = panel.add_source(self.review, "bmc-guidelines", url="https://example.org/g", fetch=fetch)
        text = path.read_text(encoding="utf-8")
        self.assertEqual(fetched, ["https://example.org/g"])
        self.assertIn("do not consider non-commissioned pooled analyses", text)
        self.assertNotIn("var a=1", text)
        self.assertIn("bmc-guidelines", panel.Review(self.root / "r1").panel["sources"])

    def test_add_source_from_file_and_bad_names(self):
        page = self.root / "guide.txt"
        page.write_text("The abstract should not exceed 350 words.", encoding="utf-8")
        panel.add_source(self.review, "guide", file=page)
        with self.assertRaisesRegex(panel.ReviewError, "lower-case"):
            panel.add_source(self.review, "Guide 1", file=page)

        def failing(url):
            raise OSError("403 Forbidden")

        with self.assertRaisesRegex(panel.ReviewError, "use --file instead"):
            panel.add_source(self.review, "blocked", url="https://example.org", fetch=failing)


class AddTests(PanelTestCase):
    def test_valid_findings_get_round_prefixed_ids(self):
        numbered = panel.add(self.review, self.seat_file("devil", [finding(), finding(severity="minor")]))
        self.assertEqual([f["id"] for f in numbered], ["R1-devil-1", "R1-devil-2"])

    def test_quote_matching_tolerates_whitespace_and_typographic_variants(self):
        quote = "categorised as <6, 6-8   and >8 hours"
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

    def test_engine_outcome_and_seat_are_checked(self):
        with self.assertRaisesRegex(panel.ReviewError, "does not match panel.json"):
            panel.add(self.review, self.seat_file("methods", [finding()], engine="claude"))
        with self.assertRaisesRegex(panel.ReviewError, "not a stage or reviewer"):
            panel.add(self.review, self.seat_file("statistician", [finding()], engine="claude"))
        with self.assertRaisesRegex(panel.ReviewError, "outcome for desk must be one of reject, send"):
            panel.add(self.review, self.seat_file("desk", [], outcome="accept"))
        with self.assertRaisesRegex(panel.ReviewError, "reviewers do not give an outcome"):
            panel.add(self.review, self.seat_file("devil", [], outcome="pass"))

    def test_policy_findings_must_quote_a_saved_journal_text(self):
        policy = finding(type="policy", quote="We followed 12,480 adults", location=["P0002"])
        with self.assertRaisesRegex(panel.ReviewError, "must cite the journal text"):
            panel.add(self.review, self.seat_file("ae", [policy]))
        with self.assertRaisesRegex(panel.ReviewError, "has not been saved"):
            panel.add(self.review, self.seat_file("ae", [{**policy, "source": "guide", "source_quote": "pooled analyses of selected"}]))
        page = self.root / "guide.html"
        page.write_bytes(GUIDELINES_HTML)
        panel.add_source(self.review, "guide", file=page)
        with self.assertRaisesRegex(panel.ReviewError, "source_quote is not found verbatim"):
            panel.add(self.review, self.seat_file("ae", [{**policy, "source": "guide", "source_quote": "pooled analyses are never accepted"}]))
        ok = {**policy, "source": "guide", "source_quote": "do not consider non-commissioned pooled analyses"}
        numbered = panel.add(self.review, self.seat_file("ae", [ok], outcome="return"))
        self.assertEqual(numbered[0]["id"], "R1-ae-1")
        self.assertIn("期刊原文（guide）", panel.render(panel.Review(self.root / "r1")))

    def test_strength_quotes_are_checked(self):
        bad = {"location": ["P0002"], "quote": "followed 99,999 adults", "note": "Large cohort."}
        with self.assertRaisesRegex(panel.ReviewError, "strength 1"):
            panel.add(self.review, self.seat_file("fit", [], strengths=[bad]))

    def test_re_adding_a_seat_replaces_its_findings(self):
        panel.add(self.review, self.seat_file("devil", [finding(), finding()]))
        panel.add(self.review, self.seat_file("devil", [finding()]))
        self.assertEqual([f["id"] for _, f in panel.Review(self.root / "r1").findings()], ["R1-devil-1"])


class GateTests(PanelTestCase):
    def test_blocking_stage_stops_reviewers_until_owner_decides(self):
        panel.add(self.review, self.seat_file("desk", [finding(type="scope")], outcome="reject"))
        review = panel.Review(self.root / "r1")
        self.assertEqual(review.blocking_stages(), [("desk", "reject")])
        with self.assertRaisesRegex(panel.ReviewError, "screening stopped the manuscript"):
            panel.add(review, self.seat_file("devil", [finding()]))
        with self.assertRaisesRegex(panel.ReviewError, "record who decided"):
            panel.proceed(review, " ")
        panel.proceed(review, "负责人 2026-12-14 要求继续送审")
        review = panel.Review(self.root / "r1")
        panel.add(review, self.seat_file("devil", [finding()]))
        self.assertIn("owner chose to continue", "\n".join(panel.status_lines(panel.Review(self.root / "r1"))))

    def test_proceed_needs_a_blocking_stage(self):
        with self.assertRaisesRegex(panel.ReviewError, "nothing to override"):
            panel.proceed(self.review, "继续")

    def test_screening_scope_needs_only_the_three_stages(self):
        panel.set_scope(self.review, "screening")
        review = panel.Review(self.root / "r1")
        for seat in ("tech", "ae"):
            panel.add(review, self.seat_file(seat, []))
        panel.add(review, self.seat_file("desk", [finding(type="scope")], outcome="reject"))
        report = self.root / "r1" / "report.md"
        report.write_text("Desk: R1-desk-1", encoding="utf-8")
        self.assertEqual(panel.check_report(panel.Review(self.root / "r1"), report), ([], []))

    def test_full_scope_report_fails_without_owner_decision(self):
        panel.add(self.review, self.seat_file("tech", [], outcome="return"))
        report = self.root / "r1" / "report.md"
        report.write_text("nothing", encoding="utf-8")
        errors, _ = panel.check_report(panel.Review(self.root / "r1"), report)
        self.assertIn("a screening stage stopped the manuscript but no owner decision to continue is recorded", errors)


class ReRoundTests(PanelTestCase):
    def setUp(self):
        super().setUp()
        self.r1 = self.register_all(self.review, {"devil": [finding()], "methods": [finding(severity="minor")]})
        self.revised = self.root / "ms-v2.md"
        self.revised.write_text(MANUSCRIPT.replace("which proves that sleep causes diabetes",
                                                   "an association that may reflect residual confounding"), encoding="utf-8")
        self.r2 = panel.prepare(self.revised, self.root / "r2", self.root / "r1")

    def test_round_two_inherits_panel_and_links_to_previous_findings(self):
        self.assertEqual(self.r2.round, 2)
        self.assertEqual(self.r2.panel["journal"], "BMC Endocrine Disorders")
        self.assertEqual(self.r2.seat_ids(), self.r1.seat_ids())
        follow = finding(severity="minor", quote="an association that may reflect residual confounding",
                         follows_up="R1-devil-1", resolution="resolved")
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

    def test_round_made_before_screening_stages_still_works(self):
        old = self.root / "old"
        old_review = panel.prepare(self.manuscript, old, None)
        legacy = old_review.panel
        legacy["seats"] = [{k: v for k, v in s.items() if k != "kind"} for s in legacy["seats"] if s["id"] not in PASSING]
        for key in ("journal", "scope", "gate_override", "package", "sources"):
            legacy.pop(key)
        panel.write_json(old / "panel.json", legacy)
        old_review = panel.Review(old)
        self.assertEqual(old_review.seat_ids("screening"), [])
        self.assertEqual(old_review.required_ids(), ["fit", "methods", "domain", "reporting", "devil"])
        old_review = self.register_all(old_review, {"devil": [finding()]})
        report = old / "report.md"
        report.write_text("R1-devil-1", encoding="utf-8")
        self.assertEqual(panel.check_report(old_review, report), ([], []))
        r2 = panel.prepare(self.revised, self.root / "old-r2", old)
        self.assertEqual(r2.seat_ids("screening"), ["tech", "ae", "desk"])
        self.assertEqual(r2.seat_ids("reviewer"), ["fit", "methods", "domain", "reporting", "devil"])


class ReportTests(PanelTestCase):
    def test_missing_seats_unknown_ids_and_unhandled_majors_are_errors(self):
        panel.add(self.review, self.seat_file("devil", [finding(), finding(severity="query")]))
        report = self.root / "r1" / "report.md"
        report.write_text("M1 draws on R1-methods-4.", encoding="utf-8")
        errors, notes = panel.check_report(panel.Review(self.root / "r1"), report)
        self.assertIn("stages or reviewers without registered findings: tech, ae, desk, fit, methods, domain, reporting", errors)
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
        self.assertIn("结论：send", rendered)

    def test_command_line_reports_failure_with_exit_code(self):
        bad = self.seat_file("devil", [finding(quote="not in the manuscript at all")])
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = panel.main(["add", str(self.root / "r1"), str(bad)])
        self.assertEqual(code, 1)
        self.assertIn("was not registered", stderr.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(panel.main(["status", str(self.root / "r1")]), 0)
        self.assertIn("Missing: tech, ae, desk, fit, methods, domain, reporting, devil", out.getvalue())


LETTER = """Decision: major revision.

Reviewer #1
1. The authors state that short sleep proves causation. Please temper this claim given the observational design.
2. How was sleep duration measured?
"""


class JournalLetterTests(PanelTestCase):
    def setUp(self):
        super().setUp()
        self.journal = panel.prepare(self.manuscript, self.root / "j1", None, journal="BMC Endocrine Disorders", origin="journal")
        letter = self.root / "letter.txt"
        letter.write_text(LETTER, encoding="utf-8")
        panel.add_source(self.journal, "decision-letter", file=letter)
        self.journal = panel.Review(self.root / "j1")

    def comments_file(self, comments, seat="reviewer1", name="Reviewer #1", source="decision-letter"):
        path = self.root / f"{seat}-comments.json"
        path.write_text(json.dumps({"seat": seat, "name": name, "source": source, "comments": comments}), encoding="utf-8")
        return path

    def causal(self, **overrides):
        base = {"severity": "major", "type": "interpretation",
                "comment": "The authors state that short sleep proves causation. Please temper this claim given the observational design.",
                "request": "Rephrase the conclusion as an association.",
                "location": ["P0004"], "quote": "which proves that sleep causes diabetes"}
        base.update(overrides)
        return base

    def test_journal_round_has_no_panel_seats_and_refuses_panel_findings(self):
        self.assertEqual(self.journal.origin, "journal")
        self.assertEqual(self.journal.panel["seats"], [])
        with self.assertRaisesRegex(panel.ReviewError, "add-comments"):
            panel.add(self.journal, self.seat_file("devil", [finding()]))
        with self.assertRaisesRegex(panel.ReviewError, "journal rounds"):
            panel.add_comments(self.review, self.comments_file([self.causal()]))

    def test_comments_copied_verbatim_from_the_letter_get_j_ids(self):
        numbered = panel.add_comments(self.journal, self.comments_file([
            self.causal(),
            {"severity": "query", "type": "reporting gap", "comment": "How was sleep duration measured?",
             "request": "Describe the sleep measure."},
        ]))
        self.assertEqual([f["id"] for f in numbered], ["J1-reviewer1-1", "J1-reviewer1-2"])
        review = panel.Review(self.root / "j1")
        self.assertEqual(review.seat("reviewer1")["name"], "Reviewer #1")
        self.assertEqual(review.required_ids(), ["reviewer1"])
        rendered = panel.render(review)
        self.assertIn("审稿意见原文：“How was sleep duration measured?”", rendered)
        self.assertIn("稿件原文：“which proves that sleep causes diabetes”", rendered)

    def test_paraphrased_or_unsourced_comments_are_refused(self):
        cases = {
            "not found verbatim in journal source": [self.causal(comment="Short sleep cannot be shown to cause diabetes here.")],
            "quote is not found verbatim": [self.causal(quote="sleep definitely causes diabetes")],
            "severity must be": [self.causal(severity="critical")],
            "request is required": [self.causal(request="")],
        }
        for message, comments in cases.items():
            with self.subTest(message=message):
                with self.assertRaisesRegex(panel.ReviewError, message):
                    panel.add_comments(self.journal, self.comments_file(comments))
        with self.assertRaisesRegex(panel.ReviewError, "has not been saved"):
            panel.add_comments(self.journal, self.comments_file([self.causal()], source="other-letter"))
        with self.assertRaisesRegex(panel.ReviewError, "short lower-case id"):
            panel.add_comments(self.journal, self.comments_file([self.causal()], seat="Reviewer 1"))
        self.assertEqual(panel.Review(self.root / "j1").panel["seats"], [])

    def test_a_seat_is_registered_once(self):
        panel.add_comments(self.journal, self.comments_file([self.causal()]))
        with self.assertRaisesRegex(panel.ReviewError, "already registered"):
            panel.add_comments(panel.Review(self.root / "j1"), self.comments_file([self.causal()]))

    def test_re_review_after_a_letter_uses_the_panel_and_follows_up_journal_comments(self):
        panel.add_comments(self.journal, self.comments_file([self.causal()]))
        r2 = panel.prepare(self.manuscript, self.root / "r2", self.root / "j1")
        self.assertEqual(r2.round, 2)
        self.assertEqual(r2.origin, "panel")
        self.assertEqual(r2.seat_ids("reviewer"), ["fit", "methods", "domain", "reporting", "devil"])
        self.assertEqual(r2.panel["journal"], "BMC Endocrine Disorders")
        follow = finding(follows_up="J1-reviewer1-1", resolution="resolved", severity="minor")
        r2 = self.register_all(r2, {"devil": [follow]})
        report = self.root / "report.md"
        report.write_text("J1-reviewer1-1 resolved (R2-devil-1).", encoding="utf-8")
        self.assertEqual(panel.check_report(r2, report)[0], [])

    def test_journal_options_are_checked(self):
        with self.assertRaisesRegex(panel.ReviewError, "do not pass --previous"):
            panel.prepare(self.manuscript, self.root / "j2", self.root / "j1", origin="journal")
        with self.assertRaisesRegex(panel.ReviewError, "only set for journal rounds"):
            panel.prepare(self.manuscript, self.root / "x", None, round_no=2)
        j2 = panel.prepare(self.manuscript, self.root / "j2", None, origin="journal", round_no=2)
        self.assertEqual(j2.id_prefix + str(j2.round), "J2")

if __name__ == "__main__":
    unittest.main()
