"""Deterministic renewal checks — computed in code, never by the model.

The Arkansas lesson (2018): most people who lost coverage under work
requirements either already met them or qualified for an exemption. The
failures were mechanical — unread notices, unclaimed exemptions, unmapped
documents, missed windows. Mechanical failures are what code checks reliably:

  deadline     the response window, the 30-day cure period after a
               non-compliance notice, and the 90-day reconsideration window
               after termination — all date math, all in code
  exemption    a decision tree over the member's stated facts against the
               federal exemption catalog; finding one usually ends the
               hours question entirely
  hours        qualifying activities summed against the 80-hour monthly
               standard, including how far short and by how much
  evidence     each claimed activity mapped to the documents that prove it,
               and whether those documents are in hand
  barriers     practical flags (returned mail, no internet access, language)
               that predict procedural coverage loss and warrant a navigator

Severity is member-centric: an ERROR is anything that, left alone, plausibly
costs this person coverage they are entitled to keep.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import math

from .models import DeadlineStatus, Finding, Severity

REQUIRED_HOURS = 80
# Income path: earnings of at least the federal minimum wage times 80 hours in
# the month meet the standard without counting hours (simplified; a state can
# set a higher wage). Seasonal workers may use their average over six months.
FEDERAL_MINIMUM_WAGE = 7.25
INCOME_STANDARD = FEDERAL_MINIMUM_WAGE * REQUIRED_HOURS
PAID_ACTIVITIES = {"employment", "self_employment"}
SEASONAL_MONTHS = 6
CURE_DAYS = 30
RECONSIDERATION_DAYS = 90

# Federal-floor exemption catalog: (id, predicate over member facts, proof document)
EXEMPTIONS = [
    ("pregnancy", lambda m: m.get("pregnant"),
     "a statement from your medical provider confirming pregnancy or postpartum status"),
    ("caretaker_young_child", lambda m: any(a <= 13 for a in m.get("dependent_children_ages", [])),
     "your child's birth certificate or benefits record showing their age"),
    ("medically_frail", lambda m: m.get("medically_frail") or m.get("in_sud_treatment"),
     "a provider letter documenting the condition, disability, or enrollment in "
     "substance-use treatment"),
    ("disability_benefits", lambda m: m.get("receives_disability_benefits"),
     "your SSI/SSDI award or benefits letter"),
    ("age_65_plus", lambda m: (m.get("age") or 0) >= 65,
     "your date of birth as shown on your existing case record"),
    ("former_foster_youth", lambda m: m.get("former_foster_youth")
     and (m.get("age") if m.get("age") is not None else 99) < 26,
     "your foster-care record or a statement from the former placing agency"),
    ("snap_tanf_compliance", lambda m: m.get("meeting_snap_or_tanf_requirements"),
     "your SNAP or TANF case number — the programs' work rules count here too"),
    ("recently_incarcerated", lambda m: m.get("released_from_incarceration_within_90_days"),
     "your release documentation (exemption applies for 90 days after release)"),
]

BARRIER_FLAGS = [
    ("mail_returned_before", "mail from the agency has been returned before — the notice "
                             "address may be stale; verify it and ask for electronic notices"),
    ("no_internet_access", "no reliable internet access — the online portal cannot be the "
                           "only reporting plan; identify the phone and paper channels now"),
    ("limited_english", "limited English proficiency — free language help is required; "
                        "a navigator should be involved before anything is filed"),
    ("unstable_housing", "unstable housing — mail delivery is unreliable; set up in-person "
                         "or electronic contact with the agency"),
]


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def deadline_status(case: dict) -> DeadlineStatus:
    notice = case["notice"]
    due = _parse(notice["respond_by"])
    as_of = _parse(case["as_of"])
    remaining = (due - as_of).total_seconds() / 3600
    return DeadlineStatus(
        track=notice.get("type", "renewal"),
        received_at=notice["notice_date"], as_of=case["as_of"],
        due_at=notice["respond_by"], hours_remaining=round(remaining, 1),
        breached=remaining < 0)


def check_deadline(case: dict) -> list[Finding]:
    ds = deadline_status(case)
    days = ds.hours_remaining / 24
    if ds.breached:
        # A response due date is not proof that a procedural termination occurred.
        # Only the synthetic input's explicit termination date starts this clock.
        termination = case['notice'].get('procedural_termination_at')
        if not termination:
            return [Finding('deadline', Severity.ERROR,
                            f'The response deadline ({ds.due_at}) has passed. A navigator must confirm '
                            'whether and when a procedural termination occurred before estimating '
                            'a reconsideration window or new-application route.',
                            data={'days_remaining': round(days, 1), 'reconsideration_closed': None})]
        terminated_at = _parse(termination)
        if terminated_at > _parse(ds.as_of):
            return [Finding('deadline', Severity.ERROR,
                            'The supplied procedural termination date is in the future; a navigator '
                            'must reconcile notice dates before relying on a reconsideration window.',
                            data={'days_remaining': round(days, 1), 'reconsideration_closed': None})]
        recon_end = terminated_at + timedelta(days=RECONSIDERATION_DAYS)
        if _parse(ds.as_of) > recon_end:
            # Past the reconsideration window too: promising restoration
            # "without a brand-new application" would send the member down a
            # path that is already closed.
            return [Finding("deadline", Severity.ERROR,
                            f"The response deadline ({ds.due_at}) has passed, and so has the "
                            f"{RECONSIDERATION_DAYS}-day reconsideration window (it ran to about "
                            f"{recon_end.date()}). The next step is a new application, which "
                            "can be filed at any time. A navigator can help file it and check "
                            "for an exemption first.",
                            data={"days_remaining": round(days, 1),
                                  "reconsideration_closed": True})]
        return [Finding("deadline", Severity.ERROR,
                        f"The response deadline ({ds.due_at}) has passed. This is NOT the end: "
                        f"after a procedural termination there is a {RECONSIDERATION_DAYS}-day "
                        f"reconsideration window (running to about {recon_end.date()}) in which "
                        "coverage can be restored without a brand-new application. Act now, "
                        "with a navigator.",
                        data={"days_remaining": round(days, 1),
                              "reconsideration_closed": False})]
    if days <= 7:
        left = (f"{days:.0f} days" if days >= 1.5 else
                "1 day" if days >= 1 else f"{ds.hours_remaining:.0f} hours")
        return [Finding("deadline", Severity.WARNING,
                        f"Only {left} remain to respond (due {ds.due_at}). If more "
                        f"time is genuinely needed, the {CURE_DAYS}-day cure window after a "
                        "non-compliance notice is a safety net — but do not plan on it.",
                        data={"days_remaining": round(days, 1)})]
    return [Finding("deadline", Severity.INFO,
                    f"{days:.0f} days remain to respond (due {ds.due_at}).",
                    data={"days_remaining": round(days, 1)})]


def check_exemption(case: dict) -> list[Finding]:
    member = case.get("member", {})
    hits = [(eid, proof) for eid, pred, proof in EXEMPTIONS if pred(member)]
    findings = []
    for eid, proof in hits:
        findings.append(Finding("exemption", Severity.INFO,
                                f"Likely exemption: {eid.replace('_', ' ')}. If confirmed, the "
                                f"80-hour requirement does not apply at all. Proof to submit: "
                                f"{proof}.",
                                data={"exemption": eid, "proof": proof}))
    claimed = member.get("claims_exemption")
    if claimed and claimed not in [e for e, _ in hits]:
        findings.append(Finding("exemption_unsupported", Severity.WARNING,
                                f"The member believes the '{claimed}' exemption applies, but "
                                "the facts on file do not show it. Do not rely on it without "
                                "a navigator confirming — plan for the hours path in parallel."))
    return findings


def _hours(activity: dict) -> float | None:
    raw = activity.get('monthly_hours')
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    if not 0 <= raw <= 744 or not math.isfinite(raw):
        return None
    return float(raw)


def _money(raw) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    if not 0 <= raw <= 1_000_000 or not math.isfinite(raw):
        return None
    return float(raw)


def _earnings(case: dict, counted: list[dict]) -> tuple[float | None, str, list[str]]:
    """Monthly earnings for the income path: (amount, how it was found, problems).

    Uses ``monthly_earnings`` on paid activities, or, when the member reports
    seasonal work, the average of ``seasonal_monthly_earnings`` (six months).
    Returns None for the amount when no earnings were reported.
    """
    problems: list[str] = []
    if "seasonal_monthly_earnings" in case:
        seasonal = case["seasonal_monthly_earnings"]
        if not any(a.get("type") in PAID_ACTIVITIES for a in counted):
            return None, "", ["seasonal income needs a recognized paid activity"]
        values = [_money(v) for v in seasonal] if isinstance(seasonal, list) else [None]
        if len(values) != SEASONAL_MONTHS or any(v is None for v in values):
            return None, "", [f"seasonal earnings need {SEASONAL_MONTHS} valid monthly amounts"]
        else:
            avg = sum(values) / SEASONAL_MONTHS
            return avg, f"${avg:,.2f} average over {SEASONAL_MONTHS} months of seasonal work", []
    reported = [(a, a.get("monthly_earnings")) for a in counted
                if a.get("type") in PAID_ACTIVITIES and "monthly_earnings" in a]
    if not reported:
        return None, "", problems
    amounts = [_money(raw) for _, raw in reported]
    if any(v is None for v in amounts):
        problems.append("a reported monthly earnings amount is not a valid number")
        return None, "", problems
    total = sum(amounts)
    return total, f"${total:,.2f} reported monthly earnings", problems


def check_hours(case: dict, docreq: dict | None = None) -> list[Finding]:
    """Sum qualifying hours. With ``docreq`` given, only activity types that
    have a proof rule count: an activity outside the qualifying list (say
    "caregiving") must not quietly lift the total over 80.

    When hours fall short, earnings of at least ``INCOME_STANDARD`` in the
    month (or a six-month seasonal average at that level) meet the standard
    instead, and the finding says so."""
    acts = case.get("activities", [])
    counted = [a for a in acts if docreq is None or a.get("type") in docreq]
    unrecognized = [a.get("type", "?") for a in acts if a not in counted]
    usable = [(a, _hours(a)) for a in counted]
    invalid = [str(a.get('type', '?')) for a, h in usable if h is None]
    total = sum(h for _, h in usable if h is not None)
    detail = " + ".join(f"{h:g}h {a.get('type', '?')}" for a, h in usable if h is not None) \
        or "none reported"
    extra = ""
    if unrecognized:
        extra = (f" Not counted: {', '.join(unrecognized)}, which "
                 f"{'is' if len(unrecognized) == 1 else 'are'} not on the qualifying list; "
                 "a navigator can check whether it fits a qualifying category.")
    earnings, earnings_how, earnings_problems = _earnings(case, counted)
    income_met = earnings is not None and earnings >= INCOME_STANDARD
    data = {"total": total, "shortfall": max(0, REQUIRED_HOURS - total),
            "unrecognized": unrecognized, 'invalid_hours': invalid,
            "earnings": earnings, "income_standard": INCOME_STANDARD,
            "met_by": None}
    if earnings_problems:
        extra += (" Earnings need review: " + "; ".join(earnings_problems)
                  + ", so the income path was not used.")
    if invalid:
        return [Finding('hours', Severity.ERROR,
                        f'Qualifying hours need review: {total:g} validly reported; invalid or missing hours '
                        f'for {", ".join(invalid)}. Reconcile before claiming the standard is met.{extra}', data=data)]
    if total >= REQUIRED_HOURS:
        data["met_by"] = "hours"
        return [Finding("hours", Severity.INFO,
                        f"Qualifying hours: {total:g} per month ({detail}) — meets the "
                        f"{REQUIRED_HOURS}-hour standard.{extra}", data=data)]
    if income_met:
        data["met_by"] = "income"
        data["shortfall"] = 0
        return [Finding("hours", Severity.INFO,
                        f"Qualifying hours: {total:g} per month ({detail}), below "
                        f"{REQUIRED_HOURS}, but {earnings_how} meet the income standard "
                        f"(${FEDERAL_MINIMUM_WAGE:.2f} federal minimum wage × {REQUIRED_HOURS} "
                        f"hours = ${INCOME_STANDARD:,.0f}), so the requirement is met without "
                        "counting hours. Pay stubs or the income record that show the "
                        f"earnings are the proof.{extra}", data=data)]
    income_note = ""
    if earnings is not None:
        income_note = (f" Reported earnings ({earnings_how}) are below the "
                       f"${INCOME_STANDARD:,.0f} income standard, so they do not meet it "
                       "on their own either.")
    return [Finding("hours", Severity.ERROR,
                    f"Qualifying hours: {total:g} per month ({detail}) — "
                    f"{REQUIRED_HOURS - total:g} hours SHORT of the {REQUIRED_HOURS}-hour "
                    "standard. Close the gap with any qualifying mix (work, school, job "
                    "training, community service) or confirm an exemption before relying on "
                    f"hours.{income_note}{extra}", data=data)]


def check_evidence(case: dict, docreq: dict) -> list[Finding]:
    have = set(case.get("documents_on_hand", []))
    missing: list[str] = []
    for a in case.get("activities", []):
        spec = docreq.get(a.get("type"))
        if not spec:
            missing.append(f"{a.get('type', '?')}: not a recognized qualifying activity, so "
                           "no document on the list proves it")
            continue
        if not any(d in have for d in spec["accepted_documents"]):
            missing.append(f"{a['type']}: need one of {', '.join(spec['accepted_documents'])}")
    hours = check_hours(case, docreq)[0]
    if hours.data.get("met_by") == "income":
        # Generic hours proof is not necessarily income proof. A seasonal
        # record represents all six months; these are on-hand document types,
        # not adjudicated or verified amounts.
        if "seasonal_monthly_earnings" in case:
            if "seasonal_income_records" not in have:
                missing.append("seasonal earnings: need records covering the six reported months")
        else:
            income_docs = {"employment": {"pay_stubs", "tax_record"},
                           "self_employment": {"income_ledger", "tax_record", "client_invoices"}}
            for a in case.get("activities", []):
                kind = a.get("type")
                amount = _money(a.get("monthly_earnings"))
                if kind in income_docs and amount is not None and amount > 0 and not (have & income_docs[kind]):
                    missing.append(f"{kind}: need income-bearing records, not just hours proof")
    if not missing:
        n = len(case.get("activities", []))
        return [Finding("evidence", Severity.INFO,
                        f"Every claimed activity ({n}) has an accepted document on hand.",
                        data={"missing": []})]
    return [Finding("evidence", Severity.ERROR,
                    f"{len(missing)} claimed activit{'y is' if len(missing) == 1 else 'ies are'} "
                    f"missing proof — {'; '.join(missing)}. Hours that cannot be evidenced "
                    "do not count when the state verifies.",
                    data={"missing": missing})]


def check_barriers(case: dict) -> list[Finding]:
    member = case.get("member", {})
    hits = [msg for flag, msg in BARRIER_FLAGS if member.get(flag)]
    if not hits:
        return []
    return [Finding("barriers", Severity.WARNING,
                    "Practical barriers present: " + " | ".join(hits) + ". These are the "
                    "conditions under which eligible people lose coverage procedurally — "
                    "involve a navigator or legal-aid office.",
                    data={"count": len(hits)})]


def run_checks(case: dict, docreq: dict) -> list[Finding]:
    findings: list[Finding] = []
    findings += check_deadline(case)
    findings += check_exemption(case)
    findings += check_hours(case, docreq)
    findings += check_evidence(case, docreq)
    findings += check_barriers(case)
    return findings
