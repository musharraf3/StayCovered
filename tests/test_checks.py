"""Unit tests for the deterministic checks in staycovered/checks.py.

These are the parts of StayCovered that run in code, never in the model, so
they are the parts a reviewer has to be able to trust without a live run.
"""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from staycovered.checks import (
    INCOME_STANDARD,
    REQUIRED_HOURS,
    check_barriers,
    check_deadline,
    check_evidence,
    check_exemption,
    check_hours,
    run_checks,
)
from staycovered.corpus import load_facts
from staycovered.models import Severity

ROOT = Path(__file__).resolve().parent.parent
CASES = sorted((ROOT / "examples" / "cases").glob("*.json"))
GOLD = json.loads((ROOT / "evals" / "gold.json").read_text(encoding="utf-8"))
DOCREQ = load_facts("docreq")


def base_case(**overrides) -> dict:
    case = {
        "request_id": "t",
        "member": {"age": 30},
        "notice": {"type": "verification", "notice_date": "2026-07-01T00:00:00",
                   "respond_by": "2026-07-31T23:59:00"},
        "as_of": "2026-07-10T09:00:00",
        "activities": [{"type": "employment", "monthly_hours": 80}],
        "documents_on_hand": ["pay_stubs"],
    }
    for k, v in overrides.items():
        case[k] = v
    return case


def only(findings, check):
    hits = [f for f in findings if f.check == check]
    assert len(hits) == 1, hits
    return hits[0]


class TestGoldFlags(unittest.TestCase):
    def test_every_case_produces_exactly_its_gold_error_flags(self):
        self.assertEqual(len(CASES), 10)
        for path in CASES:
            case = json.loads(path.read_text(encoding="utf-8"))
            with self.subTest(case=case["request_id"]):
                errors = {f.check for f in run_checks(case, DOCREQ)
                          if f.severity == Severity.ERROR}
                self.assertEqual(errors, set(GOLD[case["request_id"]]["expected_flags"]))


class TestDeadline(unittest.TestCase):
    def test_plenty_of_time_is_info(self):
        f = only(check_deadline(base_case()), "deadline")
        self.assertEqual(f.severity, Severity.INFO)
        self.assertAlmostEqual(f.data["days_remaining"], 21.6, places=1)

    def test_seven_days_or_less_is_a_warning(self):
        f = only(check_deadline(base_case(as_of="2026-07-25T09:00:00")), "deadline")
        self.assertEqual(f.severity, Severity.WARNING)

    def test_under_a_day_says_hours_not_zero_days(self):
        f = only(check_deadline(base_case(as_of="2026-07-31T15:00:00")), "deadline")
        self.assertEqual(f.severity, Severity.WARNING)
        self.assertNotIn("Only 0 days", f.detail)
        self.assertIn("hours", f.detail)

    def test_passed_deadline_points_to_reconsideration_window(self):
        f = only(check_deadline(base_case(as_of="2026-08-10T09:00:00", notice={**base_case()['notice'], 'procedural_termination_at': '2026-07-31T23:59:00'})), "deadline")
        self.assertEqual(f.severity, Severity.ERROR)
        self.assertIn("reconsideration", f.detail)
        self.assertIn("2026-10-29", f.detail)

    def test_reconsideration_window_itself_can_be_over(self):
        # 90 days after a July 31 deadline is Oct 29. On Dec 1 the member can
        # no longer be told coverage "can be restored without a brand-new
        # application"; the honest next step is to reapply, with help.
        f = only(check_deadline(base_case(as_of="2026-12-01T09:00:00", notice={**base_case()['notice'], 'procedural_termination_at': '2026-07-31T23:59:00'})), "deadline")
        self.assertEqual(f.severity, Severity.ERROR)
        self.assertNotIn("without a brand-new application", f.detail)
        self.assertIn("new application", f.detail)
        self.assertTrue(f.data["reconsideration_closed"])

    def test_due_date_does_not_start_the_reconsideration_clock(self):
        f = only(check_deadline(base_case(as_of="2026-12-01T09:00:00")), "deadline")
        self.assertIsNone(f.data["reconsideration_closed"])
        self.assertIn("whether and when", f.detail)
        self.assertNotIn("window has passed", f.detail)


class TestExemption(unittest.TestCase):
    def facts(self, **member):
        return check_exemption(base_case(member=member))

    def ids(self, findings):
        return {f.data["exemption"] for f in findings if f.check == "exemption"}

    def test_caretaker_boundary_is_thirteen(self):
        self.assertEqual(self.ids(self.facts(dependent_children_ages=[13])),
                         {"caretaker_young_child"})
        self.assertEqual(self.ids(self.facts(dependent_children_ages=[14])), set())

    def test_age_boundary_is_sixty_five(self):
        self.assertEqual(self.ids(self.facts(age=65)), {"age_65_plus"})
        self.assertEqual(self.ids(self.facts(age=64)), set())

    def test_former_foster_youth_only_under_26(self):
        self.assertEqual(self.ids(self.facts(former_foster_youth=True, age=25)),
                         {"former_foster_youth"})
        self.assertEqual(self.ids(self.facts(former_foster_youth=True, age=26)), set())

    def test_sud_treatment_counts_as_medically_frail(self):
        self.assertEqual(self.ids(self.facts(in_sud_treatment=True)), {"medically_frail"})

    def test_several_exemptions_are_all_listed(self):
        self.assertEqual(self.ids(self.facts(pregnant=True, receives_disability_benefits=True)),
                         {"pregnancy", "disability_benefits"})

    def test_unknown_age_does_not_crash(self):
        self.assertEqual(self.ids(self.facts(age=None)), set())

    def test_claimed_exemption_the_facts_do_not_show_is_a_warning(self):
        findings = self.facts(claims_exemption="medically_frail")
        f = only(findings, "exemption_unsupported")
        self.assertEqual(f.severity, Severity.WARNING)

    def test_claimed_exemption_the_facts_do_show_is_not_flagged(self):
        findings = self.facts(claims_exemption="pregnancy", pregnant=True)
        self.assertEqual([f for f in findings if f.check == "exemption_unsupported"], [])


class TestHours(unittest.TestCase):
    def test_exactly_eighty_meets_the_standard(self):
        f = only(check_hours(base_case()), "hours")
        self.assertEqual(f.severity, Severity.INFO)
        self.assertEqual(f.data["shortfall"], 0)

    def test_shortfall_is_reported(self):
        acts = [{"type": "employment", "monthly_hours": 50},
                {"type": "community_service", "monthly_hours": 22}]
        f = only(check_hours(base_case(activities=acts)), "hours")
        self.assertEqual(f.severity, Severity.ERROR)
        self.assertEqual((f.data["total"], f.data["shortfall"]), (72, 8))

    def test_no_activities(self):
        f = only(check_hours(base_case(activities=[])), "hours")
        self.assertEqual(f.data["shortfall"], REQUIRED_HOURS)
        self.assertIn("none reported", f.detail)

    def test_missing_hours_count_as_zero_instead_of_crashing(self):
        acts = [{"type": "employment"}, {"type": "education", "monthly_hours": None}]
        f = only(check_hours(base_case(activities=acts)), "hours")
        self.assertEqual(f.data["total"], 0)

    def test_activity_that_is_not_on_the_qualifying_list_is_not_counted(self):
        # Before: 60h of a recognised job plus 30h of "caregiving" summed to 90
        # and the file read as meeting the standard.
        acts = [{"type": "employment", "monthly_hours": 60},
                {"type": "caregiving", "monthly_hours": 30}]
        f = only(check_hours(base_case(activities=acts), DOCREQ), "hours")
        self.assertEqual(f.severity, Severity.ERROR)
        self.assertEqual(f.data["total"], 60)
        self.assertEqual(f.data["unrecognized"], ["caregiving"])
        self.assertIn("caregiving", f.detail)

    def test_invalid_hours_cannot_make_the_file_ready(self):
        for invalid in (float("inf"), float("nan"), -5, "80", True, 745):
            with self.subTest(invalid=invalid):
                acts = [{"type": "employment", "monthly_hours": 80},
                        {"type": "education", "monthly_hours": invalid}]
                f = only(check_hours(base_case(activities=acts), DOCREQ), "hours")
                self.assertEqual(f.severity, Severity.ERROR)
                self.assertEqual(f.data["total"], 80)
                self.assertEqual(f.data["invalid_hours"], ["education"])


class TestIncomePath(unittest.TestCase):
    def test_standard_is_federal_minimum_wage_times_eighty(self):
        self.assertEqual(INCOME_STANDARD, 580.0)

    def test_earnings_meet_the_standard_when_hours_fall_short(self):
        # 60 hours at $12/hour: 20 hours short, but $720 clears $580.
        acts = [{"type": "employment", "monthly_hours": 60, "monthly_earnings": 720}]
        f = only(check_hours(base_case(activities=acts), DOCREQ), "hours")
        self.assertEqual(f.severity, Severity.INFO)
        self.assertEqual((f.data["met_by"], f.data["shortfall"], f.data["earnings"]),
                         ("income", 0, 720.0))
        self.assertIn("$580", f.detail)

    def test_earnings_add_up_across_paid_jobs_only(self):
        acts = [{"type": "employment", "monthly_hours": 30, "monthly_earnings": 300},
                {"type": "self_employment", "monthly_hours": 20, "monthly_earnings": 290},
                {"type": "community_service", "monthly_hours": 10, "monthly_earnings": 999}]
        f = only(check_hours(base_case(activities=acts), DOCREQ), "hours")
        self.assertEqual((f.data["met_by"], f.data["earnings"]), ("income", 590.0))

    def test_earnings_below_the_standard_keep_the_shortfall(self):
        acts = [{"type": "employment", "monthly_hours": 60, "monthly_earnings": 579.99}]
        f = only(check_hours(base_case(activities=acts), DOCREQ), "hours")
        self.assertEqual(f.severity, Severity.ERROR)
        self.assertEqual(f.data["shortfall"], 20)
        self.assertIn("below the $580 income standard", f.detail)

    def test_seasonal_average_over_six_months(self):
        acts = [{"type": "employment", "monthly_hours": 10}]
        ok = base_case(activities=acts, seasonal_monthly_earnings=[1500, 1200, 900, 0, 0, 0])
        f = only(check_hours(ok, DOCREQ), "hours")
        self.assertEqual((f.data["met_by"], f.data["earnings"]), ("income", 600.0))
        short = base_case(activities=acts, seasonal_monthly_earnings=[1500, 1200, 0, 0, 0, 0])
        self.assertEqual(only(check_hours(short, DOCREQ), "hours").severity, Severity.ERROR)

    def test_bad_earnings_never_meet_the_standard(self):
        for bad in (float("inf"), float("nan"), -1, "900", True):
            with self.subTest(bad=bad):
                acts = [{"type": "employment", "monthly_hours": 60, "monthly_earnings": bad}]
                f = only(check_hours(base_case(activities=acts), DOCREQ), "hours")
                self.assertEqual(f.severity, Severity.ERROR)
                self.assertIn("Earnings need review", f.detail)
        for seasonal in ([900] * 5, [900] * 5 + ["x"], "900"):
            with self.subTest(seasonal=seasonal):
                case = base_case(activities=[{"type": "employment", "monthly_hours": 10}],
                                 seasonal_monthly_earnings=seasonal)
                self.assertEqual(only(check_hours(case, DOCREQ), "hours").severity,
                                 Severity.ERROR)

    def test_invalid_hours_still_need_review_even_with_high_earnings(self):
        acts = [{"type": "employment", "monthly_hours": "40", "monthly_earnings": 2000}]
        f = only(check_hours(base_case(activities=acts), DOCREQ), "hours")
        self.assertEqual(f.severity, Severity.ERROR)

    def test_hours_path_is_unchanged_when_hours_are_met(self):
        acts = [{"type": "employment", "monthly_hours": 85, "monthly_earnings": 100}]
        f = only(check_hours(base_case(activities=acts), DOCREQ), "hours")
        self.assertEqual((f.severity, f.data["met_by"]), (Severity.INFO, "hours"))

    def test_invalid_seasonal_input_cannot_fall_back_to_monthly_income(self):
        acts = [{"type": "employment", "monthly_hours": 20, "monthly_earnings": 900}]
        for bad in (None, [900] * 5, [10 ** 400] * 6):
            f = only(check_hours(base_case(activities=acts, seasonal_monthly_earnings=bad), DOCREQ), "hours")
            self.assertEqual(f.severity, Severity.ERROR)
            self.assertIsNone(f.data["met_by"])

    def test_seasonal_income_without_paid_activity_cannot_pass(self):
        f = only(check_hours(base_case(activities=[], seasonal_monthly_earnings=[600]*6), DOCREQ), "hours")
        self.assertEqual(f.severity, Severity.ERROR)

    def test_income_path_requires_income_bearing_records(self):
        acts = [{"type": "employment", "monthly_hours": 20, "monthly_earnings": 900}]
        f = only(check_evidence(base_case(activities=acts, documents_on_hand=["employer_letter"]), DOCREQ), "evidence")
        self.assertEqual(f.severity, Severity.ERROR)
        self.assertIn("income-bearing", f.detail)
        f = only(check_evidence(base_case(activities=acts, documents_on_hand=["pay_stubs"]), DOCREQ), "evidence")
        self.assertEqual(f.severity, Severity.INFO)

    def test_seasonal_path_requires_six_month_income_records(self):
        case = base_case(activities=[{"type": "employment", "monthly_hours": 20}], seasonal_monthly_earnings=[600]*6)
        self.assertEqual(only(check_evidence(case, DOCREQ), "evidence").severity, Severity.ERROR)
        case["documents_on_hand"].append("seasonal_income_records")
        self.assertEqual(only(check_evidence(case, DOCREQ), "evidence").severity, Severity.INFO)

    def test_no_bundled_case_reports_earnings(self):
        # The recorded runs predate the income path; none of them is changed by it.
        for path in CASES:
            case = json.loads(path.read_text(encoding="utf-8"))
            self.assertIsNone(only(check_hours(case, DOCREQ), "hours").data["earnings"])


class TestEvidence(unittest.TestCase):
    def test_any_accepted_document_is_enough(self):
        f = only(check_evidence(base_case(documents_on_hand=["tax_record"]), DOCREQ), "evidence")
        self.assertEqual(f.severity, Severity.INFO)

    def test_missing_proof_lists_the_accepted_documents(self):
        f = only(check_evidence(base_case(documents_on_hand=[]), DOCREQ), "evidence")
        self.assertEqual(f.severity, Severity.ERROR)
        self.assertIn("pay_stubs", f.data["missing"][0])

    def test_unrecognized_activity_is_not_reported_as_proven(self):
        # Before: an activity type with no entry in documentation.json was
        # skipped, and the finding said "Every claimed activity (2) has an
        # accepted document on hand."
        acts = [{"type": "employment", "monthly_hours": 60},
                {"type": "caregiving", "monthly_hours": 30}]
        f = only(check_evidence(base_case(activities=acts), DOCREQ), "evidence")
        self.assertEqual(f.severity, Severity.ERROR)
        self.assertNotIn("Every claimed activity", f.detail)
        self.assertTrue(any("caregiving" in m for m in f.data["missing"]))


class TestBarriers(unittest.TestCase):
    def test_no_barriers_no_finding(self):
        self.assertEqual(check_barriers(base_case()), [])

    def test_barriers_are_counted(self):
        member = {"mail_returned_before": True, "no_internet_access": True}
        f = only(check_barriers(base_case(member=member)), "barriers")
        self.assertEqual(f.data["count"], 2)


class TestPolicyUsesTheDeadlineFinding(unittest.TestCase):
    def review(self, as_of):
        from staycovered.models import Decision, GroundednessReport, ReviewResult
        from staycovered.pipeline import apply_policy
        case = base_case(as_of=as_of, notice={**base_case()['notice'], 'procedural_termination_at': '2026-07-31T23:59:00'})
        r = ReviewResult(request_id="t", model="m", arm="worker", mode="test",
                         decision=Decision.ACTION_NEEDED, memo="", member_impact="",
                         missing_documents=[], recommended_actions=[], citations=[],
                         findings=run_checks(case, DOCREQ), deadline=None,
                         retrieval=[], tool_trace=[], escalate=False,
                         escalate_reason=None, usage={})
        r.groundedness = GroundednessReport(total_quotes=0, verified_quotes=0, unverified=[])
        return apply_policy(r)

    def test_open_window_reason(self):
        r = self.review("2026-08-10T09:00:00")
        self.assertEqual(r.decision.value, "refer_navigator")
        self.assertIn("window is running", r.escalate_reason)

    def test_closed_window_reason(self):
        r = self.review("2026-12-01T09:00:00")
        self.assertEqual(r.decision.value, "refer_navigator")
        self.assertIn("new application", r.escalate_reason)


class TestOfflineInputs(unittest.TestCase):
    def test_cached_review_rejects_modified_case(self):
        from staycovered.offline import run_offline
        case = json.loads(CASES[0].read_text(encoding="utf-8"))
        case["as_of"] = "2026-12-12T00:00:00"
        with self.assertRaises(ValueError):
            run_offline(case)

    def test_cached_review_refreshes_current_code_findings(self):
        from staycovered.offline import run_offline
        case = next(json.loads(p.read_text(encoding="utf-8")) for p in CASES if p.stem == "case_05")
        result = run_offline(case)
        current = only(result.findings, "deadline")
        self.assertIsNone(current.data["reconsideration_closed"])
        self.assertTrue(result.escalate)
        self.assertIn("termination date", result.escalate_reason)


class TestRunChecks(unittest.TestCase):
    def test_does_not_mutate_the_case(self):
        case = base_case()
        before = copy.deepcopy(case)
        run_checks(case, DOCREQ)
        self.assertEqual(case, before)


if __name__ == "__main__":
    unittest.main()
