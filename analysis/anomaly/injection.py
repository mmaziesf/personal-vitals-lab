"""Synthetic injection harness: illness-like bumps injected into REAL Era B nights.

Each injection is applied to a fresh copy of the real values, only on nights where the
feature was observed (gaps are never filled). Size is k times the person's own trailing
robust SD at the start night. An injection whose ramp+peak nights are mostly unscored is
counted as "undetectable" and left out of the hit-rate denominator.
A hit is a NEW alert (not already present on the real data) from start-1 to peak end+1, at a
threshold fixed on the real data at the shared alert budget.
Personal research only; not a medical device. Real data never leaves the machine it runs on.
"""

from __future__ import annotations

import multiprocessing as mp

import numpy as np

from .scoring import Frame, derive, floored_scale, gather, resolution, window_index
from .v2detectors import FORECAST_FEATURES, DIRECTION_V2, alert_flags, exceed, forecast_contexts, local_scores

KS = (0.5, 1.0, 1.5, 2.0, 3.0)
MULTI = {"resting_hr": 1.0, "night_hr": 1.0, "hrv_sdnn_night": -1.0, "rmssd_night": -1.0,
         "wrist_temp": 0.8, "resp_rate_night": 0.5, "sleep_efficiency": -0.5}
VARIANTS = {"multi": MULTI, "rhr": {"resting_hr": 1.0}, "night_hr": {"night_hr": 1.0},
            "hrv": {"hrv_sdnn_night": -1.0, "rmssd_night": -1.0}, "temp": {"wrist_temp": 1.0},
            "resp": {"resp_rate_night": 1.0}, "sleep": {"sleep_efficiency": -1.0}}


def profile(r: int, p: int, c: int) -> np.ndarray:
    """Ramp r nights up, p nights at peak, c nights recovering (values in (0, 1])."""
    return np.concatenate([np.arange(1, r + 1) / (r + 1), np.ones(p), 1 - np.arange(1, c + 1) / (c + 1)])


def plan(frame: Frame, n_inj: int, seed: int = 0, event_mask=None, skip_first: int = 30) -> list[tuple]:
    """Random (start, ramp, peak, recovery) with starts after the first skip_first scored nights and
    at least 14 days away from any recalled episode."""
    n = frame.n
    sc = np.flatnonzero(frame.scored_mask)
    if len(sc) <= skip_first:
        return []
    first = int(sc[skip_first])
    excluded = np.zeros(n, dtype=bool)
    if event_mask is not None:
        for t in np.flatnonzero(np.asarray(event_mask)):
            excluded[max(0, t - 14): t + 15] = True
    rng = np.random.default_rng(seed)
    out, tries = [], 0
    while len(out) < n_inj and tries < n_inj * 50:
        tries += 1
        r, p, c = int(rng.integers(1, 4)), int(rng.integers(2, 5)), int(rng.integers(3, 6))
        L = r + p + c
        if n - L + 1 <= first:
            break
        s = int(rng.integers(first, n - L + 1))
        if excluded[s: s + L].any():
            continue
        out.append((s, r, p, c))
    return out


def sd_table(frame: Frame, feats) -> dict:
    """Trailing robust SD (floored scale over observed nights) of each base feature, per night."""
    out = {}
    for f in feats:
        vals = np.asarray(frame.base[f], dtype=float)
        obs = np.isfinite(vals)
        lr = float(np.std(vals[obs])) if obs.sum() > 1 else float("nan")
        idx, ok = window_index(obs, frame.window, frame.exclude_recent, min(frame.min_obs, frame.window))
        _, s = floored_scale(gather(vals, idx), resolution(vals[obs]), lr)
        out[f] = np.where(ok & np.isfinite(s), s, lr)
    return out


def inject(frame: Frame, inj: tuple, feats: dict, k: float, sd: dict) -> dict:
    s, r, p, c = inj
    prof = profile(r, p, c)
    L = len(prof)
    base = dict(frame.base)
    for f, mult in feats.items():
        amp = mult * k * sd[f][s]
        if not np.isfinite(amp):
            continue
        v = base[f].copy()
        seg = v[s: s + L]
        obs = np.isfinite(seg)
        seg[obs] = seg[obs] + amp * prof[: len(seg)][obs]
        v[s: s + L] = seg
        base[f] = v
    return base


def detectable(frame: Frame, inj: tuple, feats: dict) -> bool:
    s, r, p, _ = inj
    key = np.arange(s, min(frame.n, s + r + p))
    seen = np.zeros(len(key), dtype=bool)
    for f in feats:
        seen |= np.isfinite(frame.base[f][key])
    return bool((seen & frame.scored_mask[key]).mean() >= 0.5)


_G: dict = {}
ONSET = "@onset"
REFRACTORY = 6


def _first_onset(new_days, real_flag: np.ndarray, ps: int):
    """Stricter hit: a new flag with no real-data flag in the previous REFRACTORY nights, i.e. a new
    alert onset rather than the extension of an alert that was already running."""
    for d in new_days:
        if not real_flag[max(0, int(d) - REFRACTORY): int(d) + 1].any():
            return int(d - ps)
    return None


def evaluate_one(frame, cache, thr, real_flags, sd, inj, variant, k, want_ctx=False):
    feats = VARIANTS[variant]
    s, r, p, c = inj
    ps, pe = s + r, s + r + p - 1
    scored = derive(inject(frame, inj, feats, k, sd), frame.transforms)
    E, sc = local_scores(frame, scored, cache, s, min(frame.n - 1, pe + 1))
    row = {"detectable": detectable(frame, inj, feats)}
    for name, arr in sc.items():
        new = alert_flags(arr, thr[name], frame.scored_mask[E]) & ~real_flags[name][E]
        row[name] = int(E[int(np.argmax(new))] - ps) if new.any() else None
        row[name + ONSET] = _first_onset(E[new], real_flags[name], ps)
    ctx = []
    if want_ctx and any(f in feats for f in FORECAST_FEATURES):
        for fi, f in enumerate(FORECAST_FEATURES):
            cx, x, ok = forecast_contexts(frame, scored, f, E)
            ctx.append((E[ok], fi, cx.astype(np.float32), x.astype(np.float32)))
    return row, E, ps, ctx


def _work(task):
    variant, k, items, want_ctx = task
    g = _G
    out = []
    for i, inj in items:
        row, E, ps, ctx = evaluate_one(g["frame"], g["cache"], g["thr"], g["real_flags"], g["sd"], inj,
                                       variant, k, want_ctx)
        out.append((i, row, E, ps, ctx))
    return variant, k, out


def run_injections(frame: Frame, cache: dict, thr: dict, real_flags: dict, n_inj: int = 400,
                   ks=KS, variants=None, jobs: int = 1, seed: int = 20261229, event_mask=None,
                   want_ctx: bool = False) -> dict:
    """Returns {"plan": plans, "results": {(variant, k): [(i, row, E, ps, ctx), ...]}}."""
    variants = list(variants or VARIANTS)
    plans = plan(frame, n_inj, seed, event_mask)
    feats = sorted({f for v in variants for f in VARIANTS[v]})
    sd = sd_table(frame, feats)
    _G.update(frame=frame, cache=cache, thr=thr, real_flags=real_flags, sd=sd)
    tasks = []
    chunk = max(1, len(plans) // max(1, jobs * 2))
    items = list(enumerate(plans))
    for v in variants:
        for k in ks:
            for j in range(0, len(items), chunk):
                tasks.append((v, k, items[j: j + chunk], want_ctx))
    results: dict = {}
    if jobs > 1:
        with mp.get_context("fork").Pool(jobs) as pool:
            for v, k, out in pool.imap_unordered(_work, tasks):
                results.setdefault((v, k), []).extend(out)
    else:
        for t in tasks:
            v, k, out = _work(t)
            results.setdefault((v, k), []).extend(out)
    for key in results:
        results[key].sort(key=lambda x: x[0])
    return {"plan": plans, "results": results, "sd": sd}


def add_forecaster(inj_out: dict, frame: Frame, name: str, quantile_fn, thr: float, real_flags: np.ndarray):
    """Score injections for a forecaster (e.g. Chronos) from the contexts collected by the workers."""
    for (v, k), rows in inj_out["results"].items():
        parts = [(i, part) for i, (_, _, _, _, ctx) in enumerate(rows) for part in ctx]
        if not parts:
            for _, row, _, _, _ in rows:
                row[name] = None
                row[name + ONSET] = None
            continue
        cx = np.concatenate([p[2] for _, p in parts]).astype(float)
        q10, _, q90 = quantile_fn(cx, None)
        pos = 0
        acc: dict = {}
        for i, (Er, fi, c, x) in parts:
            m = len(x)
            f = FORECAST_FEATURES[fi]
            e = exceed(x.astype(float), q10[pos: pos + m], q90[pos: pos + m], frame.res[f], DIRECTION_V2[f])
            pos += m
            a = acc.setdefault(i, {})
            for t, ev in zip(Er, e):
                if np.isfinite(ev):
                    a.setdefault(int(t), []).append(float(ev))
        for i, (_, row, E, ps, _) in enumerate(rows):
            a = acc.get(i, {})
            new = [int(t) for t in E if a.get(int(t)) and frame.scored_mask[t]
                   and np.mean(a[int(t)]) > thr and not real_flags[t]]
            row[name] = int(new[0] - ps) if new else None
            row[name + ONSET] = _first_onset(new, real_flags, ps)


def summarize(inj_out: dict, detectors: list[str]) -> list[dict]:
    rows = []
    for (v, k), res in sorted(inj_out["results"].items(), key=lambda x: (x[0][0], x[0][1])):
        det_ok = [r for _, r, _, _, _ in res if r["detectable"]]
        for d in detectors:
            leads = [r.get(d) for r in det_ok]
            hits = [x for x in leads if x is not None]
            rows.append({"variant": v, "k": k, "detector": d, "n": len(res), "detectable": len(det_ok),
                         "undetectable": len(res) - len(det_ok), "hits": len(hits),
                         "hit_rate": len(hits) / len(det_ok) if det_ok else float("nan"),
                         "median_lead": float(np.median(hits)) if hits else float("nan")})
    return rows


def mde(summary: list[dict], detector: str, variant: str = "multi", target: float = 0.8):
    ks = sorted({r["k"] for r in summary if r["variant"] == variant and r["detector"] == detector})
    for k in ks:
        r = next(x for x in summary if x["variant"] == variant and x["detector"] == detector and x["k"] == k)
        if r["hit_rate"] >= target:
            return k
    return None
