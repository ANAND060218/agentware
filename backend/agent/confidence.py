"""Evidence-based confidence scorer.

Confidence is NEVER taken from the LLM's self-report. It is computed
deterministically in Python from observed test and diff evidence:
  - Repro test failed before patch & passed after patch (+0.45)
  - Full test suite passed with zero regressions (+0.35)
  - Diff is small and scoped (<= 20 lines, <= 2 files under src/) (+0.20)
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ConfidenceEvidence:
    """Observed evidence used to score confidence."""

    repro_failed_before: bool = False
    repro_passed_after: bool = False
    full_suite_passed: bool = False
    files_touched: int = 0
    lines_changed: int = 0
    all_writes_in_src: bool = True


def compute_confidence(ev: ConfidenceEvidence) -> float:
    """Compute evidence-based confidence in [0.0, 1.0]."""
    score = 0.0

    if ev.repro_failed_before and ev.repro_passed_after:
        score += 0.45
    elif ev.repro_passed_after:
        score += 0.20

    if ev.full_suite_passed:
        score += 0.35

    if ev.all_writes_in_src and 1 <= ev.files_touched <= 3 and ev.lines_changed <= 40:
        if ev.lines_changed <= 15 and ev.files_touched == 1:
            score += 0.20
        else:
            score += 0.12

    return round(min(max(score, 0.0), 1.0), 2)
