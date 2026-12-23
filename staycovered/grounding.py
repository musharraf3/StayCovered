"""Groundedness guard v3.

Same contract as ClearAnswer's v2 — each citation names a chunk_id and the
quote must exist verbatim (ignoring case and punctuation; a changed number,
negation or word is never verified) in THAT chunk — plus one
stricter rule for the agentic setting: the cited chunk must actually have been
retrieved through a logged lookup_rules call in this review. A citation to a
chunk the agent never looked up is unverified by definition, even if the quote
happens to match, and that includes a review with no lookups at all. A memo
with no citations is routed to a human. Pure Python, runs in every mode.
"""

from __future__ import annotations

from .corpus import Chunk
from .models import GroundednessReport, ReviewResult
from .strictquote import check_quote

REASONS = {
    "changes_number": "a number differs from the cited chunk",
    "changes_negation": "a negation differs from the cited chunk",
    "changes_wording": "the wording differs from the cited chunk",
    "cuts_off_negation": "quote drops a negation that comes just before it",
    "too_short": "quote too short to verify",
    "empty": "empty quote",
    "not_found": "quote not found in cited chunk",
}


def _check(quote: str, chunk: Chunk) -> tuple[bool, str]:
    c = check_quote(quote, f"{chunk.title}. {chunk.text}")
    return c.ok, REASONS.get(c.reason, c.reason)


def apply_guard(result: ReviewResult, index: dict[str, Chunk]) -> ReviewResult:
    retrieved_ids = {r.chunk_id for r in result.retrieval}
    total = ok = 0
    bad: list[str] = []
    for cit in result.citations:
        total += 1
        chunk = index.get(cit.chunk_id)
        if not chunk:
            cit.verified = False
            bad.append(f"[{cit.chunk_id}] (unknown chunk) “{cit.quote}”")
            continue
        if cit.chunk_id not in retrieved_ids:
            cit.verified = False
            bad.append(f"[{cit.chunk_id}] (cited but never retrieved via lookup_rules) "
                       f"“{cit.quote}”")
            continue
        cit.verified, reason = _check(cit.quote, chunk)
        if cit.verified:
            ok += 1
        else:
            bad.append(f"[{cit.chunk_id}] ({reason}) “{cit.quote}”")
    result.groundedness = GroundednessReport(total_quotes=total, verified_quotes=ok,
                                             unverified=bad)
    if total == 0 and not result.escalate:
        # A memo that cites nothing has nothing the guard can verify. Treat it
        # like an ungrounded memo, not a perfectly grounded one.
        result.escalate = True
        result.escalate_reason = (
            "The memo cites no rule passages, so none of it could be verified "
            "against the sources. Route to a human reviewer.")
    elif total and ok / total < 0.8 and not result.escalate:
        result.escalate = True
        result.escalate_reason = (
            "Groundedness below threshold — too many memo statements could not be "
            "verified against the retrieved sources. Route to a human reviewer.")
    return result
