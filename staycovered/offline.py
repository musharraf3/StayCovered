"""Offline demo mode: replays memos from REAL API runs (bundled in
examples/outputs/), so the demo needs no key — while the groundedness guard
and the policy layer still execute live in Python on your machine, every time.
The tool trace shown is the trace of the real run that produced the memo."""

from __future__ import annotations

import json
from pathlib import Path

from .safe_paths import scoped_file

from .corpus import chunk_index, load_corpus, load_facts
from .checks import deadline_status, run_checks
from .grounding import apply_guard
from .models import ReviewResult
from .pipeline import apply_policy

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "examples" / "outputs"
CASE_DIR = OUTPUT_DIR.parent / 'cases'


def run_offline(request: dict, arm: str = "worker+skill") -> ReviewResult:
    fixture = scoped_file(CASE_DIR, f"{request['request_id']}.json")
    if not fixture.is_file() or json.loads(fixture.read_text(encoding='utf-8')) != request:
        raise ValueError('Offline mode replays exact bundled synthetic cases only; the cached memo does not match edited inputs.')
    path = scoped_file(OUTPUT_DIR, f"{request['request_id']}__{arm.replace('+', '_')}.json")
    if not path.exists():
        raise FileNotFoundError(
            f"No cached output for {request['request_id']} / arm '{arm}'. "
            f"Set ANTHROPIC_API_KEY and use --live for live mode, or use a bundled example.")
    result = ReviewResult.from_dict(json.loads(path.read_text(encoding="utf-8")))
    result.mode = "offline-cache"
    # Recorded prose/tool trace are historical; deterministic findings always reflect current checks.
    result.findings = run_checks(request, load_facts('docreq'))
    result.deadline = deadline_status(request)
    result = apply_guard(result, chunk_index(load_corpus()))
    return apply_policy(result)
