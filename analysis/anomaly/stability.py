"""Stability of real-data alerts across reruns (iForest seeds, start offsets, window lengths).

Jaccard overlap of alert days between the base run and each rerun, restricted to nights both
runs scored. A detector with mean overlap below about 0.5 is rejected.
Personal research only; not a medical device.
"""

from __future__ import annotations

import multiprocessing as mp

import numpy as np
import pandas as pd

from .scoring import build_frame
from .v2detectors import alert_flags, calibrate, full_scores

SEED_BASES = tuple(range(0, 100, 10))
OFFSETS = (30, 60, 90)
WINDOWS = (21, 45)
_S: dict = {}


def configs() -> list[tuple]:
    out = [("base", "base", 0, 30, 0)]
    out += [("seeds", f"seeds{b}", 0, 30, b) for b in SEED_BASES if b != 0]
    out += [("start", f"offset{o}", o, 30, 0) for o in OFFSETS]
    out += [("window", f"window{w}", 0, w, 0) for w in WINDOWS]
    return out


def _alerts(cfg):
    family, label, offset, window, seed_base = cfg
    daily, start, budget = _S["daily"], _S["start"], _S["budget"]
    frame = build_frame(daily, pd.Timestamp(start) + pd.Timedelta(days=offset), window=window)
    scores, _ = full_scores(frame, seeds=range(seed_base, seed_base + 10))
    out = {}
    for name, s in scores.items():
        thr = calibrate(s, frame.scored_mask, budget)
        a = alert_flags(s, thr, frame.scored_mask)
        out[name] = (set(frame.days[a].normalize()), set(frame.days[np.isfinite(s) & frame.scored_mask]))
    return family, label, out


def jaccard(a: set, b: set, common: set) -> float:
    A, B = a & common, b & common
    if not A and not B:
        return float("nan")
    return len(A & B) / len(A | B)


def run_stability(daily: pd.DataFrame, start, budget: float = 2.0, jobs: int = 1) -> tuple[dict, dict]:
    _S.update(daily=daily, start=start, budget=budget)
    cfgs = configs()
    if jobs > 1:
        with mp.get_context("fork").Pool(min(jobs, len(cfgs))) as pool:
            runs = pool.map(_alerts, cfgs)
    else:
        runs = [_alerts(c) for c in cfgs]
    base = next(r for r in runs if r[0] == "base")[2]
    table = {}
    for name in base:
        fam: dict = {}
        for family, label, out in runs:
            if family == "base" or name not in out:
                continue
            common = base[name][1] & out[name][1]
            fam.setdefault(family, []).append(jaccard(base[name][0], out[name][0], common))
        per = {f: float(np.nanmean(v)) if np.isfinite(v).any() else float("nan") for f, v in fam.items()}
        allv = [x for v in fam.values() for x in v if np.isfinite(x)]
        table[name] = {"jaccard_seeds": per.get("seeds", float("nan")), "jaccard_start": per.get("start", float("nan")),
                       "jaccard_window": per.get("window", float("nan")),
                       "jaccard_overall": float(np.mean(allv)) if allv else float("nan")}
    return table, {"configs": [c[1] for c in cfgs]}


def fixed_score_stability(score: np.ndarray, days: pd.DatetimeIndex, scored_mask: np.ndarray,
                          budget: float = 2.0, warm: int = 14) -> dict:
    """For a score that does not depend on window or seed (e.g. Chronos): only start offsets matter.
    Each offset rerun drops the first offset days plus a warm-up of warm scored nights."""
    base_thr = calibrate(score, scored_mask, budget)
    base_a = set(days[alert_flags(score, base_thr, scored_mask)])
    vals = []
    for o in OFFSETS:
        m = scored_mask & (days >= days[0] + pd.Timedelta(days=o))
        idx = np.flatnonzero(m)
        if len(idx) > warm:
            m[idx[:warm]] = False
        thr = calibrate(score, m, budget)
        a = set(days[alert_flags(score, thr, m)])
        common = set(days[m & np.isfinite(score)])
        vals.append(jaccard(base_a, a, common))
    good = [v for v in vals if np.isfinite(v)]
    j = float(np.mean(good)) if good else float("nan")
    return {"jaccard_seeds": 1.0, "jaccard_start": j, "jaccard_window": 1.0,
            "jaccard_overall": float(np.mean([v for v in vals if np.isfinite(v)] + [1.0] * 10 + [1.0] * 2))
            if good else float("nan")}
