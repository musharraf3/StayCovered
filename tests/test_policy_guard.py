"""Tests for the two code layers that sit between the model and the member:
the quote guard (staycovered/grounding.py) and the policy (pipeline.apply_policy).

Every test builds a ReviewResult by hand, so no API key and no recorded run is
needed, and replays every recorded run to check the layers leave them as they
were scored.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from staycovered.corpus import chunk_index, load_corpus
from staycovered.grounding import apply_guard
from staycovered.models import (
    Citation,
    Decision,
    Finding,
    RetrievedChunk,
    ReviewResult,
    Severity,
)
from staycovered.pipeline import apply_policy

ROOT = Path(__file__).resolve().parent.parent
INDEX = chunk_index(load_corpus())
REQ = INDEX["REQ-80H"]
QUOTE = " ".join(REQ.text.split()[:14])


def result(decision=Decision.ACTION_NEEDED, citations=None, retrieved=("REQ-80H",),
           findings=None, actions=None, memo="memo") -> ReviewResult:
    return ReviewResult(
        request_id="t", model="m", arm="worker", mode="test", decision=decision,
        memo=memo, member_impact="", missing_documents=[],
        recommended_actions=list(actions or []),
        citations=[Citation("REQ-80H", QUOTE)] if citations is None else citations,
        findings=list(findings or []), deadline=None,
        retrieval=[RetrievedChunk(cid, 1.0) for cid in retrieved], tool_trace=[],
        escalate=False, escalate_reason=None, usage={})


def finding(check, severity=Severity.INFO, **data):
    return Finding(check, severity, check, data=data or None)


class TestGuard(unittest.TestCase):
    def test_exact_quote_from_a_retrieved_chunk_is_verified(self):
        r = apply_guard(result(), INDEX)
        self.assertEqual((r.groundedness.verified_quotes, r.groundedness.total_quotes), (1, 1))
        self.assertFalse(r.escalate)

    def test_quote_from_a_chunk_that_was_never_looked_up(self):
        r = apply_guard(result(retrieved=("REQ-ACTIVITIES",)), INDEX)
        self.assertFalse(r.citations[0].verified)
        self.assertIn("never retrieved", r.groundedness.unverified[0])

    def test_no_lookups_at_all_verifies_nothing(self):
        # Before: with an empty retrieval log the "was it looked up" rule was
        # skipped, so a review that never searched the rulebook could still
        # show every citation as verified.
        r = apply_guard(result(retrieved=()), INDEX)
        self.assertFalse(r.citations[0].verified)
        self.assertEqual(r.groundedness.verified_quotes, 0)
        self.assertTrue(r.escalate)

    def test_unknown_chunk(self):
        r = apply_guard(result(citations=[Citation("NOPE-1", QUOTE)]), INDEX)
        self.assertIn("unknown chunk", r.groundedness.unverified[0])

    def test_changed_number_is_not_verified(self):
        bad = QUOTE.replace("80", "60")
        self.assertNotEqual(bad, QUOTE)
        r = apply_guard(result(citations=[Citation("REQ-80H", bad)]), INDEX)
        self.assertFalse(r.citations[0].verified)

    def test_below_eighty_percent_escalates(self):
        cits = [Citation("REQ-80H", QUOTE), Citation("REQ-80H", "something never said here")]
        r = apply_guard(result(citations=cits), INDEX)
        self.assertTrue(r.escalate)
        self.assertIn("below threshold", r.escalate_reason)

    def test_memo_with_no_citations_goes_to_a_person(self):
        # Before: zero citations meant zero failures, so the memo passed as if
        # fully grounded.
        r = apply_guard(result(citations=[]), INDEX)
        self.assertTrue(r.escalate)
        self.assertIn("cites no rule passages", r.escalate_reason)


class TestPolicy(unittest.TestCase):
    def test_passed_deadline_always_refers(self):
        r = apply_policy(result(decision=Decision.READY_TO_SUBMIT,
                                findings=[finding("deadline", Severity.ERROR)]))
        self.assertEqual(r.decision, Decision.REFER_NAVIGATOR)
        self.assertTrue(r.escalate)

    def test_ready_cannot_stand_on_a_short_file(self):
        r = apply_policy(result(decision=Decision.READY_TO_SUBMIT,
                                findings=[finding("hours", Severity.ERROR)]))
        self.assertEqual(r.decision, Decision.ACTION_NEEDED)
        self.assertIn("hours", r.policy_notes[0])

    def test_exempt_claim_with_no_exemption_in_code_is_overridden(self):
        # Before: "likely_exempt" stood on the model's word alone, so a member
        # could be told to stop counting hours on facts that show no exemption.
        r = apply_policy(result(decision=Decision.LIKELY_EXEMPT,
                                findings=[finding("hours", Severity.ERROR)]))
        self.assertEqual(r.decision, Decision.ACTION_NEEDED)
        self.assertTrue(r.escalate)
        self.assertIn("no exemption found", r.policy_notes[0])

    def test_exempt_claim_backed_by_code_stands(self):
        r = apply_policy(result(decision=Decision.LIKELY_EXEMPT, findings=[
            finding("exemption", exemption="pregnancy", proof="a provider statement"),
            finding("hours", Severity.ERROR)]))
        self.assertEqual(r.decision, Decision.LIKELY_EXEMPT)
        self.assertFalse(r.escalate)

    def test_exemption_the_memo_ignored_is_added_to_the_actions(self):
        r = apply_policy(result(findings=[
            finding("exemption", exemption="pregnancy", proof="a provider statement")]))
        self.assertTrue(any("pregnancy" in a for a in r.recommended_actions))

    def test_missing_documents_come_from_code(self):
        r = apply_policy(result(findings=[
            finding("evidence", Severity.ERROR, missing=["employment: need pay_stubs"])]))
        self.assertEqual(r.missing_documents, ["employment: need pay_stubs"])

    def test_barriers_add_a_navigator_action(self):
        r = apply_policy(result(findings=[finding("barriers", Severity.WARNING, count=1)]))
        self.assertTrue(any("navigator" in a for a in r.recommended_actions))


class TestGuardAndPolicyTogether(unittest.TestCase):
    """The guard (this PR) and the deadline routing from #2 run in one pipeline."""

    def run_both(self, decision, findings=(), citations=None):
        return apply_policy(apply_guard(result(decision=decision, citations=citations,
                                               findings=list(findings)), INDEX))

    def test_guard_escalation_takes_down_the_ready_banner(self):
        # Before: a "ready_to_submit" memo that cited nothing was escalated by the
        # guard but kept its ready decision, so the CLI and the HTML report showed
        # READY FOR HUMAN REVIEW above the "free human help recommended" line.
        r = self.run_both(Decision.READY_TO_SUBMIT, citations=[])
        self.assertTrue(r.escalate)
        self.assertNotEqual(r.decision, Decision.READY_TO_SUBMIT)
        self.assertIn("cites no rule passages", r.escalate_reason)
        self.assertTrue(any("escalat" in n for n in r.policy_notes))

    def test_low_groundedness_also_takes_down_the_ready_banner(self):
        cits = [Citation("REQ-80H", QUOTE), Citation("REQ-80H", "something never said here")]
        r = self.run_both(Decision.READY_TO_SUBMIT, citations=cits)
        self.assertTrue(r.escalate)
        self.assertNotEqual(r.decision, Decision.READY_TO_SUBMIT)

    def test_grounded_ready_memo_still_stands(self):
        r = self.run_both(Decision.READY_TO_SUBMIT)
        self.assertEqual(r.decision, Decision.READY_TO_SUBMIT)
        self.assertFalse(r.escalate)

    def test_both_windows_closed_keeps_the_new_application_route(self):
        dl = finding("deadline", Severity.ERROR, reconsideration_closed=True)
        for decision in (Decision.LIKELY_EXEMPT, Decision.READY_TO_SUBMIT):
            with self.subTest(decision=decision):
                r = self.run_both(decision, findings=[dl], citations=[])
                self.assertEqual(r.decision, Decision.REFER_NAVIGATOR)
                self.assertTrue(r.escalate)
                self.assertIn("new application", r.escalate_reason)

    def test_unknown_termination_date_stays_explicit(self):
        dl = finding("deadline", Severity.ERROR, reconsideration_closed=None)
        r = self.run_both(Decision.LIKELY_EXEMPT, findings=[dl])
        self.assertEqual(r.decision, Decision.REFER_NAVIGATOR)
        self.assertIn("confirm the procedural termination date", r.escalate_reason)

    def test_unproven_exemption_never_ends_ready_or_unescalated(self):
        r = self.run_both(Decision.LIKELY_EXEMPT, findings=[finding("hours", Severity.ERROR)],
                          citations=[])
        self.assertEqual(r.decision, Decision.ACTION_NEEDED)
        self.assertTrue(r.escalate)


class TestRecordedRunsAreUnchanged(unittest.TestCase):
    def test_guard_and_policy_keep_every_recorded_decision_and_quote_count(self):
        outputs = sorted((ROOT / "examples" / "outputs").glob("*.json"))
        self.assertEqual(len(outputs), 22)
        for path in outputs:
            raw = json.loads(path.read_text(encoding="utf-8"))
            with self.subTest(run=path.stem):
                r = apply_policy(apply_guard(ReviewResult.from_dict(raw), INDEX))
                self.assertEqual(r.decision.value, raw["decision"])
                self.assertEqual(r.escalate, raw["escalate"])
                self.assertEqual(r.groundedness.verified_quotes,
                                 raw["groundedness"]["verified_quotes"])


if __name__ == "__main__":
    unittest.main()
