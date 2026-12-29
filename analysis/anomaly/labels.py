"""Labels-later hook: leave-one-event-out threshold (alert budget) tuning.

Used only when 5-20 recalled illness-like episodes exist. With fewer, recalled episodes are
used only to check hits and lead times. Nothing is tuned on labels yet.
Personal research only; not a medical device.
"""

from __future__ import annotations

import numpy as np

from .v2detectors import alert_flags, calibrate

BUDGETS = (1.0, 1.5, 2.0, 3.0, 4.0)


def event_hits(flags: np.ndarray, starts: list[int], before: int = 7, after: int = 1) -> list[bool]:
    n = len(flags)
    return [bool(flags[max(0, s - before): min(n, s + after + 1)].any()) for s in starts]


def loeo_budget(score: np.ndarray, scored_mask: np.ndarray, event_starts: list[int],
                budgets=BUDGETS, min_events: int = 5, max_events: int = 20) -> dict:
    """For each held-out episode pick the smallest budget that maximises hits on the others,
    then check whether the held-out episode is hit. Returns status and the per-fold choices."""
    k = len(event_starts)
    if k < min_events:
        return {"status": "not_tuned", "reason": f"{k} recalled episodes (< {min_events}); check only"}
    if k > max_events:
        return {"status": "not_tuned", "reason": f"{k} recalled episodes (> {max_events}); use a stacked model instead"}
    flags_by = {b: alert_flags(score, calibrate(score, scored_mask, b), scored_mask) for b in budgets}
    folds = []
    for i, held in enumerate(event_starts):
        rest = [s for j, s in enumerate(event_starts) if j != i]
        best_b, best_h = budgets[0], -1
        for b in budgets:
            h = sum(event_hits(flags_by[b], rest))
            if h > best_h:
                best_b, best_h = b, h
        folds.append({"held_out": int(held), "budget": best_b,
                      "held_out_hit": event_hits(flags_by[best_b], [held])[0]})
    return {"status": "tuned", "folds": folds,
            "held_out_hit_rate": float(np.mean([f["held_out_hit"] for f in folds])),
            "budget_median": float(np.median([f["budget"] for f in folds]))}
