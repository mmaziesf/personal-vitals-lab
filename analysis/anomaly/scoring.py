"""v2 scoring primitives: observed-night windows, empirical tail probabilities, floored z, ceilings.

All windows are built over OBSERVED nights of each feature (not calendar days), so gaps
do not shrink a baseline. Every score is causal: night t only uses nights before t.
Personal research only. Deviation from personal baseline; not a medical device.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

MAD_SCALE = 1.4826
SN_SCALE = 1.1926

# Features scored in v2. sleep_drop = drop below the personal sleep-efficiency ceiling.
SCORED = ["resting_hr", "night_hr", "hr_steps_ratio", "hrv_sdnn_night", "rmssd_night",
          "resp_rate_night", "wrist_temp", "spo2_night_median", "sleep_drop"]
# +1: higher is the deviation direction of interest; -1: lower is.
DIRECTION_V2 = {"resting_hr": 1, "night_hr": 1, "hr_steps_ratio": 1, "hrv_sdnn_night": -1,
                "rmssd_night": -1, "resp_rate_night": 1, "wrist_temp": 1, "spo2_night_median": -1,
                "sleep_drop": 1, "sleep_efficiency": -1, "steps": -1}
# A night is scored only if >= 3 of these 5 core signal groups are present.
CORE_GROUPS = {"rhr": ["resting_hr"], "night_hr": ["night_hr"], "hrv": ["hrv_sdnn_night", "rmssd_night"],
               "resp": ["resp_rate_night"], "temp": ["wrist_temp"]}
BASE = ["resting_hr", "night_hr", "hrv_sdnn_night", "rmssd_night", "resp_rate_night", "wrist_temp",
        "spo2_night_median", "sleep_efficiency", "steps"]
CEILING_SHARE = 0.30
EXTRAS_KEY = "__extras__"


def _extra_directions():
    from .rhythm import DIRECTION_EXTRA

    DIRECTION_V2.update({k: v for k, v in DIRECTION_EXTRA.items() if k not in DIRECTION_V2})


_extra_directions()


def resolution(values) -> float:
    """Smallest positive step between distinct observed values (the feature's resolution)."""
    v = np.asarray(values, dtype=float)
    v = np.unique(np.round(v[np.isfinite(v)], 6))
    if len(v) < 2:
        return 0.0
    d = np.diff(v)
    d = d[d > 1e-9]
    return float(d.min()) if len(d) else 0.0


def ceiling_check(values, threshold: float = CEILING_SHARE) -> dict:
    """Share of observed values equal to the mode; > threshold counts as a ceiling."""
    v = np.asarray(values, dtype=float)
    v = v[np.isfinite(v)]
    if len(v) == 0:
        return {"n": 0, "mode": float("nan"), "mode_share": 0.0, "ceiling": False, "at_max": False, "at_min": False}
    vals, counts = np.unique(np.round(v, 6), return_counts=True)
    i = int(np.argmax(counts))
    share = float(counts[i] / len(v))
    return {"n": int(len(v)), "mode": float(vals[i]), "mode_share": share, "ceiling": share > threshold,
            "at_max": bool(np.isclose(vals[i], v.max())), "at_min": bool(np.isclose(vals[i], v.min()))}


def one_sided_excess(x, mode: float, direction: int) -> np.ndarray:
    """Ceiling handling: only movement beyond the ceiling in the direction of interest counts."""
    x = np.asarray(x, dtype=float)
    with np.errstate(invalid="ignore"):
        out = np.maximum(0.0, direction * (x - mode))
    return np.where(np.isfinite(x), out, np.nan)


def window_index(observed, window: int = 30, exclude_recent: int = 3,
                 min_obs: int = 14) -> tuple[np.ndarray, np.ndarray]:
    """Per day t: positions of the last window observed nights before t, skipping the most
    recent exclude_recent observed nights. Returns (index matrix, -1 padded; valid mask)."""
    observed = np.asarray(observed, dtype=bool)
    n = len(observed)
    obs = np.flatnonzero(observed)
    if len(obs) == 0:
        return np.full((n, window), -1, dtype=np.int64), np.zeros(n, dtype=bool)
    r = np.searchsorted(obs, np.arange(n), side="left")  # observed nights strictly before t
    hi = np.maximum(r - exclude_recent, 0)
    lo = np.maximum(hi - window, 0)
    offs = lo[:, None] + np.arange(window)[None, :]
    mask = offs < hi[:, None]
    idx = np.where(mask, obs[np.clip(offs, 0, len(obs) - 1)], -1)
    valid = (hi - lo) >= min_obs
    return idx, valid


def gather(values, idx: np.ndarray) -> np.ndarray:
    w = np.asarray(values, dtype=float)[np.clip(idx, 0, None)]
    w[idx < 0] = np.nan
    return w


def tail_p(x, w: np.ndarray, direction: int) -> tuple[np.ndarray, np.ndarray]:
    """Empirical percentile u (mid-rank for ties) of x within its window and the one-sided tail p
    in the direction of interest. p lies in (0, 1); a value tied with most of its window
    (a ceiling) gets p near 0.5 or above, never an extreme."""
    x = np.asarray(x, dtype=float)
    fin = np.isfinite(w)
    n = fin.sum(axis=1)
    xc = x[:, None]
    with np.errstate(invalid="ignore"):
        tol = 1e-9 * np.maximum(1.0, np.abs(xc))
        eq = ((np.abs(w - xc) <= tol) & fin).sum(axis=1)
        lt = ((w < xc - tol) & fin).sum(axis=1)
        gt = ((w > xc + tol) & fin).sum(axis=1)
    u = (lt + 0.5 * eq + 0.5) / (n + 1.0)
    if direction > 0:
        p = (gt + 0.5 * eq + 0.5) / (n + 1.0)
    elif direction < 0:
        p = (lt + 0.5 * eq + 0.5) / (n + 1.0)
    else:
        p = 2 * np.minimum(u, 1 - u)
    bad = ~np.isfinite(x) | (n == 0)
    return np.where(bad, np.nan, u), np.where(bad, np.nan, p)


def _nanmedian(a, axis):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(a, axis=axis)


def sn_rows(w: np.ndarray) -> np.ndarray:
    """Rousseeuw-Croux Sn per row (NaN-aware): c * med_i med_j |x_i - x_j|."""
    d = np.abs(w[:, :, None] - w[:, None, :])
    return SN_SCALE * _nanmedian(_nanmedian(d, 2), 1)


def floored_scale(w: np.ndarray, res: float, longrun_sd: float) -> tuple[np.ndarray, np.ndarray]:
    """Median and scale = max(1.4826*MAD, Sn, resolution, 0.25*long-run SD) per row."""
    med = _nanmedian(w, 1)
    mad = _nanmedian(np.abs(w - med[:, None]), 1)
    sn = sn_rows(w)
    floor = max(res, 0.25 * longrun_sd if np.isfinite(longrun_sd) else 0.0, 1e-9)
    scale = np.fmax(np.fmax(MAD_SCALE * mad, sn), floor)
    return med, np.where(np.isfinite(med), scale, np.nan)


def core_count(daily: pd.DataFrame) -> pd.Series:
    n = pd.Series(0, index=daily.index)
    for cols in CORE_GROUPS.values():
        present = pd.Series(False, index=daily.index)
        for c in cols:
            if c in daily:
                present |= daily[c].notna()
        n += present.astype(int)
    return n


def era_b_start(daily: pd.DataFrame, need: int = 7, span: int = 30):
    """First day with >= 3 core groups present followed by >= need such days within span."""
    ok = core_count(daily).to_numpy() >= 3
    csum = np.concatenate([[0], np.cumsum(ok)])
    for t in np.flatnonzero(ok):
        if csum[min(t + span, len(ok))] - csum[t] >= need:
            return daily.index[t]
    return None


@dataclass
class Frame:
    """Era B night table plus everything needed to rescore any subset of nights quickly."""

    days: pd.DatetimeIndex
    base: dict
    scored: dict
    observed: dict
    idx: dict
    valid: dict
    ctx_idx: dict
    ctx_valid: dict
    res: dict
    longrun_sd: dict
    ceilings: dict
    transforms: dict
    core_n: np.ndarray
    scored_mask: np.ndarray
    window: int
    exclude_recent: int
    min_obs: int
    extra: dict = field(default_factory=dict)
    channels: list = field(default_factory=lambda: list(SCORED))

    @property
    def n(self) -> int:
        return len(self.days)


def derive(base: dict, transforms: dict) -> dict:
    """Scored features from base features (also re-run after an injection)."""
    out = {}
    for f in ("resting_hr", "night_hr", "hrv_sdnn_night", "rmssd_night", "resp_rate_night",
              "wrist_temp", "spo2_night_median"):
        x = np.asarray(base[f], dtype=float)
        out[f] = one_sided_excess(x, transforms[f], DIRECTION_V2[f]) if f in transforms else x
    hr = np.where(np.isfinite(base["resting_hr"]), base["resting_hr"], base["night_hr"])
    steps = np.asarray(base["steps"], dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        out["hr_steps_ratio"] = np.where(np.isfinite(steps), hr / np.log10(np.fmax(steps, 0) + 10.0), np.nan)
    out["sleep_drop"] = one_sided_excess(base["sleep_efficiency"], transforms["sleep_efficiency"], -1)
    for c in transforms.get(EXTRAS_KEY, ()):
        if c == "dipping":
            from .rhythm import dipping_from

            out[c] = dipping_from(base["day_hr"], base["night_hr"])
        else:
            out[c] = np.asarray(base[c], dtype=float)
    return out


def build_frame(daily: pd.DataFrame, start=None, window: int = 30, exclude_recent: int = 3,
                min_obs: int = 14, ctx_len: int = 30, extra=(), carry=()) -> Frame:
    """extra: optional extra scored channels (columns of daily, e.g. from rhythm.build_rhythm).
    carry: unscored columns kept in frame.base (e.g. for injections into rhythm channels)."""
    if start is None:
        start = era_b_start(daily)
    if start is None:
        raise ValueError("No Era B: no stretch with >= 3 core night signals.")
    d = daily.loc[daily.index >= pd.Timestamp(start)]
    extra = list(extra)
    need = (set(BASE) | {c for c in extra if c != "dipping"} | ({"day_hr"} if "dipping" in extra else set())
            | set(carry))
    base = {f: (d[f].to_numpy(dtype=float) if f in d else np.full(len(d), np.nan)) for f in need}
    ceilings = {f: ceiling_check(base[f]) for f in BASE if f != "steps"}
    transforms = {}
    for f, c in ceilings.items():
        if f == "sleep_efficiency":
            continue
        # A mode holding > 30% of nights at the edge opposite the direction of interest is a
        # ceiling: only movement beyond it in the direction of interest is scored.
        if c["ceiling"] and ((DIRECTION_V2[f] < 0 and c["at_max"]) or (DIRECTION_V2[f] > 0 and c["at_min"])):
            transforms[f] = c["mode"]
    se = ceilings["sleep_efficiency"]
    fin = base["sleep_efficiency"][np.isfinite(base["sleep_efficiency"])]
    transforms["sleep_efficiency"] = se["mode"] if (se["ceiling"] and se["at_max"]) else (
        float(fin.max()) if len(fin) else 1.0)
    transforms[EXTRAS_KEY] = tuple(extra)
    channels = list(SCORED) + [c for c in extra if c not in SCORED]
    scored = derive(base, transforms)
    observed = {f: np.isfinite(scored[f]) for f in channels}
    idx, valid, ctx_idx, ctx_valid, res, sd = {}, {}, {}, {}, {}, {}
    for f in channels:
        idx[f], valid[f] = window_index(observed[f], window, exclude_recent, min(min_obs, window))
        ctx_idx[f], ctx_valid[f] = window_index(observed[f], ctx_len, 0, min(min_obs, ctx_len))
        v = scored[f][observed[f]]
        res[f] = resolution(v)
        sd[f] = float(np.std(v)) if len(v) > 1 else float("nan")
    cn = core_count(d).to_numpy()
    return Frame(days=d.index, base=base, scored=scored, observed=observed, idx=idx, valid=valid,
                 ctx_idx=ctx_idx, ctx_valid=ctx_valid, res=res, longrun_sd=sd, ceilings=ceilings,
                 transforms=transforms, core_n=cn, scored_mask=cn >= 3, window=window,
                 exclude_recent=exclude_recent, min_obs=min_obs, channels=channels)


def feature_stats(frame: Frame, scored: dict, rows=None) -> dict:
    """Per feature for the given rows: percentile u, directional tail p, directional floored z."""
    rows = np.arange(frame.n) if rows is None else np.asarray(rows)
    out = {}
    for f in frame.channels:
        x = scored[f][rows]
        w = gather(scored[f], frame.idx[f][rows])
        u, p = tail_p(x, w, DIRECTION_V2[f])
        med, scale = floored_scale(w, frame.res[f], frame.longrun_sd[f])
        z = DIRECTION_V2[f] * (x - med) / scale
        ok = frame.valid[f][rows]
        out[f] = {"u": np.where(ok, u, np.nan), "p": np.where(ok, p, np.nan), "z": np.where(ok, z, np.nan)}
    return out


def robust_sd_at(frame: Frame, f: str, t: int) -> float:
    """Trailing robust SD (floored scale over observed nights) of base feature f at night t."""
    vals = np.asarray(frame.base[f], dtype=float)
    obs = np.isfinite(vals)
    if obs.sum() < 2:
        return float("nan")
    idx, ok = window_index(obs, frame.window, frame.exclude_recent, min(frame.min_obs, frame.window))
    w = gather(vals, idx[[t]])
    lr = float(np.std(vals[obs]))
    _, s = floored_scale(w, resolution(vals[obs]), lr)
    return float(s[0]) if ok[t] and np.isfinite(s[0]) else lr
