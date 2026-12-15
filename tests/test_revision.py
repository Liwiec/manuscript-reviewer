import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "skills"
sys.path.insert(0, str(ROOT / "panel-review" / "scripts"))
sys.path.insert(0, str(ROOT / "revision-assistant" / "scripts"))
import panel  # noqa: E402
import revision  # noqa: E402

MANUSCRIPT = """Sleep and diabetes

We followed 12,480 adults for a median of 8.2 years.

Short sleep was associated with incident diabetes, which proves that sleep causes diabetes.
"""

MAJOR = {
    "severity": "major", "type": "interpretation", "location": ["P0003"],
    "quote": "which proves that sleep causes diabetes", "observation": "Causal claim.",
    "basis": "Observational design.", "impact": "Overstated conclusion.", "request": "Rephrase as an association.",
}
MINOR = {**MAJOR, "severity": "minor", "type": "reporting gap", "location": ["P0002"],
         "quote": "for a median of 8.2 years", "request": "Report the follow-up range."}


class RevisionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        ms = self.root / "ms.md"
        ms.write_text(MANUSCRIPT, encoding="utf-8")
        review = panel.prepare(ms, self.root / "r1", None)
        engines = {sid: eng for sid, _, eng in panel.SCREENING + panel.REVIEWERS}
        outcomes = {"tech": "pass", "ae": "pass", "desk": "send"}
        for seat in review.seat_ids():
            payload = {"seat": seat, "engine": engines[seat], "summary": "s", "strengths": [],
                       "findings": [MAJOR, MINOR] if seat == "devil" else []}
            if seat in outcomes:
                payload["outcome"] = outcomes[seat]
            path = self.root / f"{seat}.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            panel.add(panel.Review(self.root / "r1"), path)
        self.review = panel.Review(self.root / "r1")

    def tearDown(self):
        self.tmp.cleanup()

    def entry(self, **fields):
        path = self.root / "entry.json"
        path.write_text(json.dumps(fields, ensure_ascii=False), encoding="utf-8")
        return path

    def test_check_requires_a_decision_for_every_major_finding(self):
        errors, notes = revision.check(self.review)
        self.assertEqual(errors, ["major findings without a decision: R1-devil-1"])
        self.assertEqual(notes, ["minor/query findings without a decision: R1-devil-2"])

    def test_record_validates_before_text_and_decision_rules(self):
        cases = {
            "not registered": dict(finding="R1-devil-9", decision="revise", response="r",
                                   changes=[{"location": ["P0003"], "before": "which proves that sleep", "after": "x"}]),
            "before is not found verbatim": dict(finding="R1-devil-1", decision="revise", response="r",
                                                 changes=[{"location": ["P0003"], "before": "sleep definitely causes", "after": "x"}]),
            "reason is required": dict(finding="R1-devil-1", decision="decline", response="r"),
            "needs at least one change": dict(finding="R1-devil-1", decision="revise", response="r"),
            "response": dict(finding="R1-devil-1", decision="decline", reason="r"),
            "differ from before": dict(finding="R1-devil-1", decision="revise", response="r",
                                       changes=[{"location": ["P0003"], "before": "which proves that sleep", "after": "which proves that sleep"}]),
        }
        for message, fields in cases.items():
            with self.subTest(message=message):
                with self.assertRaisesRegex(panel.ReviewError, message):
                    revision.record(self.review, self.entry(**fields))
        self.assertFalse((self.root / "r1" / "revision" / "revision-log.json").exists())

    def test_recorded_changes_render_plan_and_letter_and_flag_placeholders(self):
        revision.record(self.review, self.entry(
            finding="R1-devil-1", decision="revise",
            response="We have rephrased the conclusion as an association.",
            changes=[{"location": ["P0003"], "before": "which proves that sleep causes diabetes",
                      "after": "an association that may reflect residual confounding"}]))
        revision.record(self.review, self.entry(
            finding="R1-devil-2", decision="partial", reason="Range is in the supplement.",
            response="Follow-up ranged from [[待补：最短随访]] to 10.1 years.",
            analysis_needed="Compute minimum follow-up in the project.",
            changes=[{"location": ["P0002"], "before": "for a median of 8.2 years",
                      "after": "for a median of 8.2 years (range [[待补：最短随访]]-10.1)"}]))
        errors, notes = revision.check(self.review)
        self.assertEqual(errors, [])
        self.assertIn("R1-devil-2 still has placeholders: [[待补：最短随访]]; [[待补：最短随访]]", notes)
        self.assertIn("analyses to run in the owner's project before the reply is final: R1-devil-2", notes)
        plan, letter = revision.render(self.review)
        self.assertIn("> 修改前：which proves that sleep causes diabetes", plan)
        self.assertIn("处理决定：部分修改；理由：Range is in the supplement.", plan)
        self.assertIn("**Comment R1-devil-1.**", letter)
        self.assertIn("(Revised text: P0003.)", letter)

    def test_re_recording_replaces_the_entry(self):
        revision.record(self.review, self.entry(finding="R1-devil-1", decision="decline", reason="a", response="r"))
        revision.record(self.review, self.entry(finding="R1-devil-1", decision="decline", reason="b", response="r"))
        log = revision.load_log(self.review)
        self.assertEqual(log["entries"]["R1-devil-1"]["reason"], "b")


    def test_journal_round_letter_quotes_the_reviewer_verbatim(self):
        letter = self.root / "letter.txt"
        letter.write_text("Reviewer 2: Please avoid causal language in the conclusion.", encoding="utf-8")
        journal = panel.prepare(self.root / "ms.md", self.root / "j1", None, origin="journal")
        panel.add_source(journal, "decision-letter", file=letter)
        comments = self.root / "c.json"
        comments.write_text(json.dumps({"seat": "reviewer2", "name": "Reviewer 2", "source": "decision-letter", "comments": [
            {"severity": "major", "type": "interpretation", "comment": "Please avoid causal language in the conclusion.",
             "request": "Rephrase as association."}]}), encoding="utf-8")
        panel.add_comments(panel.Review(self.root / "j1"), comments)
        journal = panel.Review(self.root / "j1")
        self.assertEqual(revision.check(journal)[0], ["major findings without a decision: J1-reviewer2-1"])
        revision.record(journal, self.entry(
            finding="J1-reviewer2-1", decision="revise", response="We now describe an association.",
            changes=[{"location": ["P0003"], "before": "which proves that sleep causes diabetes",
                      "after": "which may reflect residual confounding"}]))
        self.assertEqual(revision.check(journal)[0], [])
        plan, letter_text = revision.render(journal)
        self.assertIn("# 第 1 轮返修修改方案", plan)
        self.assertIn("## Reviewer 2", letter_text)
        self.assertIn("**Comment J1-reviewer2-1.** Please avoid causal language in the conclusion.", letter_text)

if __name__ == "__main__":
    unittest.main()
