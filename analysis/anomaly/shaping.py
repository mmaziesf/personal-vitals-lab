"""v3 alert shaping: hysteresis, baseline freeze during alerts, max length with baseline reset, merge.

Applied identically to every candidate:
1. Hysteresis: enter when the score is above the high threshold on 2 of the last 3 scored
   nights (including tonight); exit after 2 consecutive scored nights below a lower threshold
   set exit_sd score-SDs below entry.
2. Baseline freeze: nights inside an alert are left out of every trailing baseline window.
3. Max alert length (10 or 14 scored nights): the acute alert closes and is recorded as a
   "sustained shift" (drift channel); each feature's baseline restarts from its latest 14
   observed nights and the frozen nights are released.
4. Merge: an alert starting within 3 nights of the previous one ending continues that episode.
Everything is causal (night t only uses nights before t, plus tonight's values).
Candidates: kofn_k2 (primary), robust_pct (backup), two_tier (kofn_k2 = watch; kofn_k2 AND
Isolation Forest above its 80th percentile = alert).
Personal research only. Deviation from personal baseline; not a medical device.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .scoring import DIRECTION_V2, SCORED, Frame, feature_stats, floored_scale, tail_p
from .v2detectors import KOFN_ALPHA, IForestBank, iforest_matrix, matrices, neglog, robust_raw

CANDIDATES = ("kofn_k2", "robust_pct", "two_tier")
IF_PCT = 80.0
FAST_CHANNELS = ("resting_hr", "wrist_temp")


@dataclass(frozen=True)
class Shape:
    candidate: str
    entry_pct: float
    exit_sd: float
    max_len: int
    merge: int = 3
    enter_k: int = 2
    enter_m: int = 3
    exit_n: int = 2
    reset_obs: int = 14
    # v5 lead-time options (defaults reproduce v3/v4 exactly).
    win_days: int = 0          # >0: count 2-of-3 over observed nights within this many calendar days
    fast_pct: float = 0.0      # >0: one-night entry when the kofn score >= this percentile ...
    fast_ch_pct: float = 0.0   # ... or resting HR / wrist temp robust z >= this percentile
    watch_pct: float = 0.0     # >0: internal early-watch tier on one night above this percentile

    @property
    def key(self) -> str:
        k = f"{self.candidate}|p{self.entry_pct:g}|x{self.exit_sd:g}|L{self.max_len}"
        if self.win_days:
            k += f"|w{self.win_days}d"
        if self.fast_pct or self.fast_ch_pct:
            k += f"|fast{self.fast_pct:g}/{self.fast_ch_pct:g}"
        if self.watch_pct:
            k += f"|watch{self.watch_pct:g}"
        return k


def grid(pcts=(85, 88, 91, 94, 97), exits=(0.5, 1.0), lens=(10, 14), candidates=CANDIDATES) -> list:
    return [Shape(c, float(p), float(x), int(L)) for c in candidates for p in pcts for x in exits for L in lens]


def kofn_static(cache: dict, scored_mask: np.ndarray) -> np.ndarray:
    raw, P = cache["raw"], cache["P"]
    cnt = (np.where(np.isfinite(P), P, 1.0) <= KOFN_ALPHA).sum(axis=1)
    return np.where(scored_mask & np.isfinite(raw), cnt + 0.01 * np.clip(np.nan_to_num(raw), 0, 9), np.nan)


def thresholds(frame: Frame, scores: dict, cache: dict, shape: Shape) -> dict:
    """Thresholds from the real, unshaped v2 score distribution on scored nights."""
    base = scores["robust_pct"] if shape.candidate == "robust_pct" else kofn_static(cache, frame.scored_mask)
    v = base[frame.scored_mask & np.isfinite(base)]
    hi = float(np.percentile(v, shape.entry_pct)) if len(v) else float("inf")
    sd = float(np.std(v)) if len(v) > 1 else 1.0
    ifs = scores.get("iforest_pct", np.array([]))
    ifs = ifs[np.isfinite(ifs)]
    out = {"hi": hi, "lo": hi - shape.exit_sd * sd, "esc": hi + sd, "sd": sd,
           "if_thr": float(np.percentile(ifs, IF_PCT)) if len(ifs) else float("inf")}
    pct = lambda q: float(np.percentile(v, q)) if len(v) else float("inf")  # noqa: E731
    out["fast"] = pct(shape.fast_pct) if shape.fast_pct else float("inf")
    out["watch"] = pct(shape.watch_pct) if shape.watch_pct else float("inf")
    out["fast_z"] = {}
    if shape.fast_ch_pct:
        for f in FAST_CHANNELS:
            if f in cache["stats"]:
                z = np.asarray(cache["stats"][f]["z"], dtype=float) * DIRECTION_V2[f]
                z = z[frame.scored_mask & np.isfinite(z)]
                if len(z):
                    out["fast_z"][f] = float(np.percentile(z, shape.fast_ch_pct))
    return out


def init_state() -> dict:
    return {"in_alert": False, "alen": 0, "below": 0, "hist": (), "last_end": -10 ** 6,
            "tier_last": -10 ** 6, "tier_prev": False, "reset_from": None, "w_last": -10 ** 6, "w_prev": False}


class Runner:
    """Sequential (night-by-night) scorer + alert state machine for one Shape."""

    def __init__(self, frame: Frame, shape: Shape, thr: dict, bank: IForestBank | None = None):
        self.f, self.shape, self.thr, self.bank = frame, shape, thr, bank
        self.ch = list(frame.channels)
        self.op = {f: np.flatnonzero(frame.observed[f]) for f in self.ch}
        self.W, self.excl = frame.window, frame.exclude_recent
        self.min_obs = min(frame.min_obs, frame.window)
        self.two_tier = shape.candidate == "two_tier"
        self.fz = {f: (self.ch.index(f), z) for f, z in thr.get("fast_z", {}).items() if f in self.ch}

    def _stats(self, vals: dict, t: int, frz: np.ndarray, reset_from: dict):
        k = len(self.ch)
        U, P, Z = np.full(k, np.nan), np.full(k, np.nan), np.full(k, np.nan)
        for j, f in enumerate(self.ch):
            x = vals[f][t]
            if not np.isfinite(x):
                continue
            op = self.op[f]
            r = int(np.searchsorted(op, t))
            cand = op[max(0, r - 300): r]
            e = cand[(cand >= reset_from[f]) & ~frz[cand]]
            if len(e) - self.excl < self.min_obs:
                continue
            w = e[: len(e) - self.excl][-self.W:]
            wv = np.asarray(vals[f], dtype=float)[w][None, :]
            u, p = tail_p(np.array([x]), wv, DIRECTION_V2[f])
            med, sc = floored_scale(wv, self.f.res[f], self.f.longrun_sd[f])
            U[j], P[j] = u[0], p[0]
            Z[j] = DIRECTION_V2[f] * (x - med[0]) / sc[0]
        return U, P, neglog(P), Z

    def run(self, vals: dict, t0: int, t1: int, state: dict, frz: np.ndarray, S_hist: np.ndarray,
            raw_hist: np.ndarray, record: bool = False) -> dict:
        f, sh, thr = self.f, self.shape, self.thr
        n = f.n
        st = dict(state)
        st["reset_from"] = dict(st["reset_from"] or {g: 0 for g in self.ch})
        flag = np.zeros(n, dtype=bool)
        tier = np.zeros(n, dtype=bool)
        watch = np.zeros(n, dtype=bool)
        watch_entries, fast_entries = [], []
        score = np.full(n, np.nan)
        entries, tier_entries, resets = [], [], []
        froze = np.zeros(n, dtype=bool)
        unfrozen_at = np.full(n, 10 ** 9)
        snaps = [None] * n if record else None
        U_all = np.full((n, len(self.ch)), np.nan) if record else None
        P_all = np.full((n, len(self.ch)), np.nan) if record else None
        for t in range(t0, t1 + 1):
            U, P, S, Z = self._stats(vals, t, frz, st["reset_from"])
            S_hist[t] = S
            if record:
                U_all[t], P_all[t] = U, P
            scored = bool(f.scored_mask[t])
            raw = robust_raw(S[None, :], Z[None, :], np.array([scored]))[0]
            raw_hist[t] = raw
            cnt = int((np.where(np.isfinite(P), P, 1.0) <= KOFN_ALPHA).sum())
            if sh.candidate == "robust_pct":
                prev = raw_hist[t - 1] if t > 0 else np.nan
                sc = (0.5 * (raw + prev) if np.isfinite(prev) else raw) if np.isfinite(raw) else np.nan
                ok = True
            else:
                sc = cnt + 0.01 * min(max(raw, 0.0), 9.0) if np.isfinite(raw) else np.nan
                ok = cnt >= 2
            score[t] = sc
            flagged, reset_now = False, False
            if scored and np.isfinite(sc):
                above = bool(ok and sc > thr["hi"])
                st["hist"] = (tuple(st["hist"]) + ((t, above),))[-sh.enter_m:]
                recent = [a for d, a in st["hist"] if not sh.win_days or d >= t - (sh.win_days - 1)]
                fast = bool(ok and sc >= thr.get("fast", float("inf")))
                for _f, (j, zt) in self.fz.items():
                    fast = fast or bool(np.isfinite(Z[j]) and Z[j] >= zt)
                if not st["in_alert"] and ((above and sum(recent) >= sh.enter_k) or fast):
                    st.update(in_alert=True, alen=0, below=0)
                    if t - st["last_end"] > sh.merge:
                        entries.append(t)
                        if fast and not (above and sum(recent) >= sh.enter_k):
                            fast_entries.append(t)
                w_on = bool(sh.watch_pct and ok and sc > thr.get("watch", float("inf")) and not st["in_alert"])
                watch[t] = w_on
                if w_on and not st["w_prev"] and t - st["w_last"] > sh.merge:
                    watch_entries.append(t)
                if w_on:
                    st["w_last"] = t
                st["w_prev"] = w_on
                if st["in_alert"]:
                    st["alen"] += 1
                    st["below"] = st["below"] + 1 if sc < thr["lo"] else 0
                    if st["below"] >= sh.exit_n:
                        st["in_alert"] = False
                        st["last_end"] = t - 1
                    elif st["alen"] >= sh.max_len:
                        flagged, reset_now = True, True
                        st["in_alert"] = False
                        st["last_end"] = t
                        resets.append(t)
                        for g in self.ch:
                            op = self.op[g]
                            rr = int(np.searchsorted(op, t, side="right"))
                            st["reset_from"][g] = int(op[max(0, rr - (sh.reset_obs + self.excl))]) if rr > 0 else 0
                        idx = np.flatnonzero(frz[: t + 1])
                        frz[idx] = False
                        unfrozen_at[idx] = np.minimum(unfrozen_at[idx], t)
                    else:
                        flagged = True
            flag[t] = flagged
            if flagged and not reset_now:
                frz[t] = True
                froze[t] = True
            if self.two_tier:
                on = False
                if flagged and self.bank is not None and np.isfinite(raw):
                    lag = S_hist[t - 3][None, :] if t >= 3 else np.full((1, len(self.ch)), np.nan)
                    below = np.array([np.nan_to_num(vals["sleep_drop"][t]) > 0])
                    X = iforest_matrix(S[None, :], lag, below)
                    ifs = self.bank.predict(X, np.array([t]), np.array([True]))[0]
                    on = bool(np.isfinite(ifs) and ifs > thr["if_thr"])
                tier[t] = on
                if on and not st["tier_prev"] and t - st["tier_last"] > sh.merge:
                    tier_entries.append(t)
                if on:
                    st["tier_last"] = t
                st["tier_prev"] = on
            if record:
                snaps[t] = {**st, "reset_from": dict(st["reset_from"])}
        alert = tier if self.two_tier else flag
        alert_entries = tier_entries if self.two_tier else entries
        return {"flag": flag, "tier": tier, "watch": watch, "watch_entries": watch_entries,
                "fast_entries": fast_entries, "alert": alert, "entries": entries, "alert_entries": alert_entries,
                "score": score, "resets": resets, "froze": froze, "unfrozen_at": unfrozen_at, "snaps": snaps,
                "S": S_hist, "raw": raw_hist, "U": U_all, "P": P_all, "state": st}


def real_run(frame: Frame, shape: Shape, thr: dict, bank=None) -> dict:
    n = frame.n
    r = Runner(frame, shape, thr, bank)
    out = r.run(frame.scored, 0, n - 1, init_state(), np.zeros(n, dtype=bool),
                np.full((n, len(frame.channels)), np.nan), np.full(n, np.nan), record=True)
    out.update(summary(frame, out))
    return out


def episodes(alert: np.ndarray, merge: int = 3) -> list[tuple[int, int]]:
    idx = np.flatnonzero(alert)
    if len(idx) == 0:
        return []
    out, a, b = [], idx[0], idx[0]
    for i in idx[1:]:
        if i - b <= merge + 1:
            b = i
        else:
            out.append((int(a), int(b)))
            a = b = i
    out.append((int(a), int(b)))
    return out


def summary(frame: Frame, out: dict) -> dict:
    sc = int(frame.scored_mask.sum())
    eps = episodes(out["alert"])
    lens = [int(out["alert"][a: b + 1].sum()) for a, b in eps]
    return {"starts_per_30": len(out["alert_entries"]) / max(sc, 1) * 30.0,
            "flag_share": float(out["alert"][frame.scored_mask].mean()) if sc else 0.0,
            "watch_share": float(out["flag"][frame.scored_mask].mean()) if sc else 0.0,
            "mean_alert_len": float(np.mean(lens)) if lens else 0.0, "n_episodes": len(eps),
            "n_resets": len(out["resets"])}


def meets_constraints(s: dict, max_starts: float = 2.0, max_share: float = 0.10) -> bool:
    return s["starts_per_30"] <= max_starts + 1e-9 and s["flag_share"] <= max_share + 1e-9


def local_run(frame: Frame, shape: Shape, thr: dict, real: dict, vals: dict, s: int, e: int, bank=None) -> dict:
    """Resume the state machine at night s from the real run's state at s-1 and run to night e."""
    n = frame.n
    state = real["snaps"][s - 1] if s >= 1 else init_state()
    frz = np.zeros(n, dtype=bool)
    if s >= 1:
        frz[:s] = real["froze"][:s] & (real["unfrozen_at"][:s] > s - 1)
    r = Runner(frame, shape, thr, bank)
    return r.run(vals, s, e, state, frz, real["S"].copy(), real["raw"].copy())


def static_iforest_inputs(frame: Frame, vals: dict) -> tuple[np.ndarray, np.ndarray]:
    """Unshaped v2 Isolation Forest inputs on (possibly injected) values, for refitting."""
    stats = feature_stats(frame, vals)
    S, P, Z = matrices(stats)
    raw = robust_raw(S, Z, frame.scored_mask)
    lag = np.vstack([np.full((3, S.shape[1]), np.nan), S[:-3]])
    below = np.nan_to_num(vals["sleep_drop"]) > 0
    return iforest_matrix(S, lag, below), np.isfinite(raw)


def refit_bank(bank: IForestBank, frame: Frame, vals: dict, s: int, e: int) -> IForestBank:
    """Refit only the forest blocks whose training data would include injected nights (s < start <= e)."""
    from sklearn.ensemble import IsolationForest

    hit = [i for i, st in enumerate(bank.block_start) if s < st <= e]
    if not hit:
        return bank
    X, valid = static_iforest_inputs(frame, vals)
    nb = IForestBank(bank.seeds, bank.n_estimators, bank.refit_every, bank.min_train)
    nb.block_start, nb.blocks = bank.block_start, list(bank.blocks)
    for i in hit:
        st = int(bank.block_start[i])
        train = X[:st][valid[:st]]
        nb.blocks[i] = [IsolationForest(n_estimators=bank.n_estimators, random_state=int(sd)).fit(train)
                        for sd in bank.seeds]
    return nb
