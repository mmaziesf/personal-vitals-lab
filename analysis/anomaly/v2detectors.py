"""v2 detectors on percentile (tail-p) scores, plus the alert-budget calibration.

Primary: robust_pct (directional robust baseline on tail p), iforest_pct (Isolation Forest on
tail scores + 3-day deltas + missingness, 10 seeds averaged), ensemble (robust AND iForest).
Drift channel: cusum_drift (two-sided CuSum on resting HR and wrist temp, floored z).
Challengers: kofn_k2/3/4 (k-of-n on tail p), rollmed_resid (rolling-median 10-90% band),
chronos_* (added by chronos_scorer when torch is available).
Every score is causal. Personal research only; not a medical device.
"""

from __future__ import annotations

import numpy as np

from .scoring import DIRECTION_V2, SCORED, Frame, feature_stats, gather

PRIMARY = ["robust_pct", "iforest_pct", "ensemble"]
CHALLENGERS = ["kofn_k2", "kofn_k3", "kofn_k4", "rollmed_resid"]
DRIFT = ["cusum_drift"]
ALERTERS = PRIMARY + CHALLENGERS
FORECAST_FEATURES = ["resting_hr", "hrv_sdnn_night", "wrist_temp"]
KOFN_ALPHA = 0.10
IFOREST_SEEDS = 10
IFOREST_TREES = 100
P_FILL = 0.5


def neglog(p):
    with np.errstate(divide="ignore", invalid="ignore"):
        return -np.log10(p)


def matrices(stats: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    S = np.column_stack([neglog(stats[f]["p"]) for f in SCORED])
    P = np.column_stack([stats[f]["p"] for f in SCORED])
    Z = np.column_stack([stats[f]["z"] for f in SCORED])
    return S, P, Z


def _top_mean(M: np.ndarray, k: int = 3) -> np.ndarray:
    srt = -np.sort(-np.where(np.isfinite(M), M, -np.inf), axis=1)[:, :k]
    srt = np.where(np.isfinite(srt), srt, np.nan)
    with np.errstate(invalid="ignore"):
        cnt = np.isfinite(srt).sum(axis=1)
        out = np.nansum(srt, axis=1) / np.maximum(cnt, 1)
    return np.where(cnt > 0, out, np.nan)


def robust_raw(S: np.ndarray, Z: np.ndarray, scored: np.ndarray) -> np.ndarray:
    """Mean of the top-3 directional -log10(tail p); floored z only breaks ties (x0.01)."""
    n_feat = np.isfinite(S).sum(axis=1)
    top = _top_mean(S)
    ztop = _top_mean(np.clip(Z, 0, 8))
    raw = top + 0.01 * np.nan_to_num(ztop)
    return np.where(scored & (n_feat >= 3), raw, np.nan)


def smooth2(raw: np.ndarray, prev: np.ndarray | None = None) -> np.ndarray:
    """Two-night mean (deviations that persist rank above one-night noise)."""
    if prev is None:
        prev = np.concatenate([[np.nan], raw[:-1]])
    both = np.isfinite(raw) & np.isfinite(prev)
    return np.where(np.isfinite(raw), np.where(both, 0.5 * (raw + prev), raw), np.nan)


def iforest_matrix(S: np.ndarray, S_lag3: np.ndarray, sleep_below: np.ndarray) -> np.ndarray:
    fill = neglog(P_FILL)
    miss = (~np.isfinite(S)).sum(axis=1, keepdims=True).astype(float)
    Sf = np.where(np.isfinite(S), S, fill)
    L = np.where(np.isfinite(S_lag3), S_lag3, fill)
    return np.hstack([Sf, Sf - L, miss, sleep_below[:, None].astype(float)])


class IForestBank:
    """Walk-forward Isolation Forest: refit every refit_every days on earlier valid nights only,
    one forest per seed, scores averaged across seeds."""

    def __init__(self, seeds=range(10), n_estimators: int = 100, refit_every: int = 14, min_train: int = 30):
        self.seeds, self.n_estimators = list(seeds), n_estimators
        self.refit_every, self.min_train = refit_every, min_train
        self.block_start = np.array([], dtype=int)
        self.blocks: list = []

    def fit(self, X: np.ndarray, valid: np.ndarray) -> "IForestBank":
        from sklearn.ensemble import IsolationForest

        csum = np.concatenate([[0], np.cumsum(valid)])
        t0 = int(np.searchsorted(csum, self.min_train, side="left"))
        starts, blocks = [], []
        for st in range(max(t0, 1), len(X), self.refit_every):
            train = X[:st][valid[:st]]
            if len(train) < self.min_train:
                continue
            blocks.append([IsolationForest(n_estimators=self.n_estimators, random_state=int(s)).fit(train)
                           for s in self.seeds])
            starts.append(st)
        self.block_start, self.blocks = np.array(starts, dtype=int), blocks
        return self

    def predict(self, X_rows: np.ndarray, rows: np.ndarray, valid_rows: np.ndarray) -> np.ndarray:
        out = np.full(len(rows), np.nan)
        if len(self.block_start) == 0:
            return out
        b = np.searchsorted(self.block_start, rows, side="right") - 1
        for bi in np.unique(b[(b >= 0) & valid_rows]):
            m = (b == bi) & valid_rows
            out[m] = np.mean([-mdl.score_samples(X_rows[m]) for mdl in self.blocks[bi]], axis=0)
        return out


def ecdf_rank(sorted_ref: np.ndarray, x: np.ndarray) -> np.ndarray:
    if len(sorted_ref) == 0:
        return np.full(len(x), np.nan)
    r = np.searchsorted(sorted_ref, x, side="right") / len(sorted_ref)
    return np.where(np.isfinite(x), r, np.nan)


def kofn(P: np.ndarray, raw: np.ndarray, scored: np.ndarray, k: int) -> np.ndarray:
    cnt = (np.where(np.isfinite(P), P, 1.0) <= KOFN_ALPHA).sum(axis=1).astype(float)
    score = cnt + 0.01 * np.clip(np.nan_to_num(raw), 0, 9)
    return np.where(scored & (cnt >= k), score, np.nan)


def cusum_run(z_list: list, state: np.ndarray, k: float = 0.5) -> tuple[np.ndarray, np.ndarray]:
    """Two-sided CuSum over several z series. state = [S+_1, S-_1, S+_2, S-_2, ...].
    Returns (score per row = max over all sides, state after each row)."""
    n = len(z_list[0])
    st = state.astype(float).copy()
    out = np.zeros(n)
    states = np.zeros((n, len(st)))
    for i in range(n):
        for j, z in enumerate(z_list):
            zi = z[i]
            if np.isfinite(zi):
                st[2 * j] = max(0.0, st[2 * j] + zi - k)
                st[2 * j + 1] = max(0.0, st[2 * j + 1] - zi - k)
        out[i] = st.max()
        states[i] = st
    return out, states


def exceed(x, q10, q90, res: float, direction: int) -> np.ndarray:
    """Distance outside the forecast 10-90% band in the direction of interest, in band widths."""
    width = np.fmax(q90 - q10, max(res, 1e-9))
    with np.errstate(invalid="ignore"):
        e = (x - q90) / width if direction > 0 else (q10 - x) / width
    return np.where(np.isfinite(x) & np.isfinite(q10), np.maximum(e, 0.0), np.nan)


def left_pad(w: np.ndarray) -> np.ndarray:
    """Move each row's finite values to the right end (Chronos expects the latest value last)."""
    out = np.full_like(w, np.nan)
    fin = np.isfinite(w)
    for i in range(len(w)):
        v = w[i][fin[i]]
        if len(v):
            out[i, -len(v):] = v
    return out


def forecast_contexts(frame: Frame, scored_vals: dict, f: str, rows: np.ndarray):
    """Context = last 30 observed nights before t (left padded); target = the night's value."""
    rows = np.asarray(rows)
    x = scored_vals[f][rows]
    ok = frame.ctx_valid[f][rows] & np.isfinite(x) & frame.scored_mask[rows]
    ctx = gather(scored_vals[f], frame.ctx_idx[f][rows[ok]])
    return left_pad(ctx), x[ok], ok


def rollmed_quantiles(ctx: np.ndarray):
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        q = np.nanquantile(ctx, [0.1, 0.5, 0.9], axis=1)
    return q[0], q[1], q[2]


def forecast_score(frame: Frame, scored_vals: dict, rows: np.ndarray, quantile_fn) -> np.ndarray:
    """Mean directional band exceedance over FORECAST_FEATURES (NaN if none observed)."""
    rows = np.asarray(rows)
    acc = np.zeros(len(rows))
    cnt = np.zeros(len(rows))
    for f in FORECAST_FEATURES:
        ctx, x, ok = forecast_contexts(frame, scored_vals, f, rows)
        if ok.sum() == 0:
            continue
        q10, _, q90 = quantile_fn(ctx, f)
        e = exceed(x, q10, q90, frame.res[f], DIRECTION_V2[f])
        good = np.isfinite(e)
        pos = np.flatnonzero(ok)[good]
        acc[pos] += e[good]
        cnt[pos] += 1
    with np.errstate(invalid="ignore"):
        return np.where(cnt > 0, acc / np.maximum(cnt, 1), np.nan)


def _rollmed_fn(ctx, f):
    return rollmed_quantiles(ctx)


def full_scores(frame: Frame, seeds=None, n_estimators: int | None = None) -> tuple[dict, dict]:
    """All v2 scores on the real (non-injected) nights, plus a cache for fast local rescoring."""
    seeds = range(IFOREST_SEEDS) if seeds is None else seeds
    n_estimators = n_estimators or IFOREST_TREES
    n = frame.n
    rows = np.arange(n)
    stats = feature_stats(frame, frame.scored)
    S, P, Z = matrices(stats)
    raw = robust_raw(S, Z, frame.scored_mask)
    robust = smooth2(raw)
    S_lag3 = np.vstack([np.full((3, S.shape[1]), np.nan), S[:-3]]) if n > 3 else np.full_like(S, np.nan)
    below = np.nan_to_num(frame.scored["sleep_drop"]) > 0
    X = iforest_matrix(S, S_lag3, below)
    valid = np.isfinite(raw)
    bank = IForestBank(seeds, n_estimators=n_estimators).fit(X, valid)
    ifs = bank.predict(X, rows, valid)
    ref_r = np.sort(robust[np.isfinite(robust)])
    ref_i = np.sort(ifs[np.isfinite(ifs)])
    ens = np.fmin(ecdf_rank(ref_r, robust), ecdf_rank(ref_i, ifs))
    ens = np.where(np.isfinite(robust) & np.isfinite(ifs), ens, np.nan)
    zr = stats["resting_hr"]["z"] * DIRECTION_V2["resting_hr"]
    zt = stats["wrist_temp"]["z"] * DIRECTION_V2["wrist_temp"]
    cus, cus_states = cusum_run([zr, zt], np.zeros(4))
    cus = np.where(frame.scored_mask, cus, np.nan)
    scores = {"robust_pct": robust, "iforest_pct": ifs, "ensemble": ens,
              "kofn_k2": kofn(P, raw, frame.scored_mask, 2), "kofn_k3": kofn(P, raw, frame.scored_mask, 3),
              "kofn_k4": kofn(P, raw, frame.scored_mask, 4), "cusum_drift": cus,
              "rollmed_resid": forecast_score(frame, frame.scored, rows, _rollmed_fn)}
    cache = {"stats": stats, "S": S, "P": P, "Z": Z, "raw": raw, "bank": bank, "ref_r": ref_r,
             "ref_i": ref_i, "cusum_states": cus_states}
    return scores, cache


def local_scores(frame: Frame, scored_vals: dict, cache: dict, s: int, e: int) -> tuple[np.ndarray, dict]:
    """Rescore nights E = [s-1, e] after the values from night s on were changed.
    Uses the real-data iForest models, ECDF references and CuSum state before s."""
    n = frame.n
    a = max(0, s - 4)
    R = np.arange(a, min(n, e + 1))
    E = np.arange(max(0, s - 1), min(n, e + 1))
    stats = feature_stats(frame, scored_vals, R)
    S_l, P_l, Z_l = matrices(stats)
    S = cache["S"].copy()
    S[R] = S_l
    raw_full_R = robust_raw(S_l, Z_l, frame.scored_mask[R])
    raw = cache["raw"].copy()
    raw[R] = raw_full_R
    ePos = E - a
    prev = np.where(E - 1 >= 0, raw[np.maximum(E - 1, 0)], np.nan)
    robust = smooth2(raw[E], prev)
    lag = np.where((E - 3)[:, None] >= 0, S[np.maximum(E - 3, 0)], np.nan)
    below = np.nan_to_num(scored_vals["sleep_drop"][E]) > 0
    X = iforest_matrix(S[E], lag, below)
    valid = np.isfinite(raw[E])
    ifs = cache["bank"].predict(X, E, valid)
    ens = np.fmin(ecdf_rank(cache["ref_r"], robust), ecdf_rank(cache["ref_i"], ifs))
    ens = np.where(np.isfinite(robust) & np.isfinite(ifs), ens, np.nan)
    P_E = P_l[ePos]
    sm = frame.scored_mask[E]
    # CuSum from night s on, starting from the real state at s-1.
    start_state = cache["cusum_states"][s - 1] if s >= 1 else np.zeros(4)
    from_s = E >= s
    zr = stats["resting_hr"]["z"][ePos] * DIRECTION_V2["resting_hr"]
    zt = stats["wrist_temp"]["z"][ePos] * DIRECTION_V2["wrist_temp"]
    cus_after, _ = cusum_run([zr[from_s], zt[from_s]], start_state)
    cus = np.full(len(E), np.nan)
    cus[~from_s] = cache["cusum_states"][E[~from_s]].max(axis=1)
    cus[from_s] = cus_after
    cus = np.where(sm, cus, np.nan)
    out = {"robust_pct": robust, "iforest_pct": ifs, "ensemble": ens,
           "kofn_k2": kofn(P_E, raw[E], sm, 2), "kofn_k3": kofn(P_E, raw[E], sm, 3),
           "kofn_k4": kofn(P_E, raw[E], sm, 4), "cusum_drift": cus,
           "rollmed_resid": forecast_score(frame, scored_vals, E, _rollmed_fn)}
    return E, out


def onset_count(flags: np.ndarray, refractory: int = 6) -> int:
    last, count = -10 ** 9, 0
    for i in np.flatnonzero(flags):
        if i - last > refractory:
            count += 1
            last = i
    return count


def calibrate(score: np.ndarray, scored_mask: np.ndarray, budget: float = 2.0, refractory: int = 6) -> float:
    """Fixed threshold so alert onsets on real nights stay <= budget per 30 scored nights."""
    s = np.where(scored_mask & np.isfinite(score), score, np.nan)
    n_scored = int(scored_mask.sum())
    vals = np.unique(s[np.isfinite(s)])[::-1]
    if n_scored == 0 or len(vals) == 0:
        return float("inf")

    def rate(thr):
        with np.errstate(invalid="ignore"):
            return onset_count(s > thr, refractory) / n_scored * 30.0

    lo, hi, best = 0, len(vals) - 1, float("inf")
    while lo <= hi:
        mid = (lo + hi) // 2
        if rate(vals[mid]) <= budget:
            best = float(vals[mid])
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def alert_flags(score: np.ndarray, thr: float, scored_mask: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        return scored_mask & np.isfinite(score) & (score > thr)


def alert_rate(score: np.ndarray, thr: float, scored_mask: np.ndarray, refractory: int = 6) -> float:
    n = int(scored_mask.sum())
    return onset_count(alert_flags(score, thr, scored_mask), refractory) / max(n, 1) * 30.0
