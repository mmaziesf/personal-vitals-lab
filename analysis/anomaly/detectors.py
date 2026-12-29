"""Detectors. Every detector is causal: the score for day t uses only data up to day t.

A Detector returns a daily score where higher = more unusual for personal review.
Flags are not set here; thresholds are chosen later for one shared alert budget.
Personal research only; not a medical device.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

import numpy as np
import pandas as pd

from .features import DIRECTION, FEATURES

MAD_SCALE = 1.4826
PHYSIO = ["resting_hr", "night_hr", "hr_steps_ratio", "hrv_sdnn_night", "rmssd_night",
         "resp_rate_night", "wrist_temp", "spo2_night_median"]
CORE = ["resting_hr", "night_hr", "hr_steps_ratio", "hrv_sdnn_night", "rmssd_night",
        "resp_rate_night", "wrist_temp", "spo2_night_median", "sleep_hours", "steps"]


class Detector(ABC):
    """Extension point. Subclass, set ``name``, implement ``score``.

    ``score(daily, context)`` gets the daily feature frame from features.build_features
    and a context dict (e.g. ``event_days``: boolean Series of logged illness/symptom days,
    usable only for excluding training windows). It returns a float Series on daily.index.
    Later models (e.g. a Chronos/MOMENT forecaster residual) plug in by subclassing this
    and registering in ``build_detectors``.
    """

    name = "detector"
    requires: tuple[str, ...] = ()

    @abstractmethod
    def score(self, daily: pd.DataFrame, context: dict | None = None) -> pd.Series:
        ...

    @staticmethod
    def available() -> tuple[bool, str]:
        return True, ""


def filled(daily: pd.DataFrame, name: str) -> pd.Series:
    col = f"{name}_filled"
    return daily[col] if col in daily.columns else daily[name]


def robust_z(series: pd.Series, window: int = 42, exclude_recent: int = 3, min_periods: int = 14) -> pd.DataFrame:
    """Trailing robust baseline: median and MAD over [t-exclude_recent-window, t-exclude_recent).

    Excluding the most recent days keeps an ongoing deviation from entering its own baseline.
    Returns columns baseline, scale, z.
    """
    x = series.astype(float)
    past = x.shift(exclude_recent)
    roll = past.rolling(window, min_periods=min_periods)
    med = roll.median()
    mad = roll.apply(lambda v: np.median(np.abs(v - np.median(v))), raw=True)
    std = roll.std()
    scale = (MAD_SCALE * mad).where(MAD_SCALE * mad > 1e-9, std)
    # Floor the scale at a small fraction of the level so flat signals don't explode.
    floor = 0.005 * med.abs()
    scale = scale.where(scale > floor, floor).where(lambda s: s > 1e-9)
    z = (x - med) / scale
    return pd.DataFrame({"baseline": med, "scale": scale, "z": z}, index=series.index)


def directional_z(daily: pd.DataFrame, window: int = 42, exclude_recent: int = 3) -> pd.DataFrame:
    """Robust z per feature, signed so positive = illness-like direction."""
    out = {}
    for name in FEATURES:
        z = robust_z(filled(daily, name), window, exclude_recent)["z"]
        d = DIRECTION[name]
        out[name] = z * d if d != 0 else z.abs()
    return pd.DataFrame(out, index=daily.index)


class RobustBaseline(Detector):
    """Combined personal-baseline score: mean of the top-3 directional robust z-scores.

    Per-signal baselines follow the RHR-Diff idea of comparing each day with a trailing
    personal baseline (Mishra et al. 2020, Nat Biomed Eng,
    https://www.nature.com/articles/s41551-020-00640-6).
    """

    name = "robust_baseline"

    def __init__(self, window: int = 42, exclude_recent: int = 3, top: int = 3):
        self.window, self.exclude_recent, self.top = window, exclude_recent, top

    def zscores(self, daily: pd.DataFrame) -> pd.DataFrame:
        return directional_z(daily, self.window, self.exclude_recent)

    def score(self, daily, context=None):
        z = self.zscores(daily)[PHYSIO].clip(lower=0)
        # Mean positive deviation across the physiological signals, so one noisy
        # behavioural feature (steps, sleep) cannot raise the combined score alone.
        enough = z.notna().sum(axis=1) >= 3
        score = z.fillna(0).sum(axis=1) / z.notna().sum(axis=1).clip(lower=1)
        # Two-day mean: illness-like deviations persist for several days, one-day noise does not.
        return score.where(enough).rolling(2, min_periods=1).mean()


class CusumRHR(Detector):
    """One-sided CuSum on resting heart rate (falls back to night HR).

    Online cumulative sum of residual RHR elevations above the personal baseline,
    S_t = max(0, S_{t-1} + z_t - k). After Mishra et al. 2020, Nat Biomed Eng
    (CuSum detector), https://www.nature.com/articles/s41551-020-00640-6.
    """

    name = "cusum_rhr"

    def __init__(self, k: float = 0.5):
        self.k = k

    def score(self, daily, context=None):
        x = filled(daily, "resting_hr")
        if x.notna().sum() < 20:
            x = filled(daily, "night_hr")
        z = robust_z(x)["z"].to_numpy(dtype=float)
        s, out = 0.0, np.zeros(len(z))
        for i, zi in enumerate(z):
            if np.isfinite(zi):
                s = max(0.0, s + zi - self.k)
            out[i] = s
        return pd.Series(out, index=daily.index)


class NightSignal(Detector):
    """NightSignal-style rule on night-time heart rate.

    Night-time RHR compared with the personal baseline; the score is the mean directional
    z over the last two nights, so a flag needs a sustained night-time elevation.
    After Alavi et al. 2022, Nat Med, https://www.nature.com/articles/s41591-021-01593-2;
    code https://github.com/StanfordBioinformatics/wearable-infection.
    """

    name = "nightsignal"

    def score(self, daily, context=None):
        x = filled(daily, "night_hr")
        if x.notna().sum() < 20:
            x = filled(daily, "resting_hr")
        z = robust_z(x)["z"]
        return z.rolling(2, min_periods=1).mean()


class TwoSidedCusum(Detector):
    """Two-sided CuSum on RHR, HRV, wrist temperature and respiratory rate.

    For each signal, S+ accumulates illness-direction deviations and S- the opposite;
    the score is the largest S+ across the signals (opposite-direction shifts are kept
    in ``opposite`` for review). Standard two-sided CuSum (Page 1954).
    """

    name = "cusum_two_sided"
    SIGNALS = {"resting_hr": 1, "night_hr": 1, "hrv_sdnn_night": -1, "wrist_temp": 1, "resp_rate_night": 1}

    def __init__(self, k: float = 0.5):
        self.k = k
        self.opposite: pd.Series | None = None

    def score(self, daily, context=None):
        ups, downs = [], []
        for name, sign in self.SIGNALS.items():
            z = robust_z(filled(daily, name))["z"].to_numpy(dtype=float) * sign
            sp, sn = 0.0, 0.0
            up, down = np.zeros(len(z)), np.zeros(len(z))
            for i, zi in enumerate(z):
                if np.isfinite(zi):
                    sp = max(0.0, sp + zi - self.k)
                    sn = max(0.0, sn - zi - self.k)
                up[i], down[i] = sp, sn
            ups.append(up)
            downs.append(down)
        self.opposite = pd.Series(np.max(downs, axis=0), index=daily.index)
        return pd.Series(np.max(ups, axis=0), index=daily.index)


class KofNVote(Detector):
    """Vote: how many features are beyond 2.5 MAD in the illness-like direction.

    Score = count + 0.01 * mean excess, so days with more/stronger deviations rank higher.
    """

    name = "k_of_n_vote"

    def __init__(self, threshold: float = 2.5):
        self.threshold = threshold

    def score(self, daily, context=None):
        z = directional_z(daily)[PHYSIO]
        beyond = (z > self.threshold).sum(axis=1).astype(float)
        excess = z.clip(lower=0).mean(axis=1).fillna(0)
        score = beyond + 0.01 * excess.clip(upper=9)
        score[z.notna().sum(axis=1) < 2] = np.nan
        return score


def model_matrix(daily: pd.DataFrame) -> pd.DataFrame:
    """Multivariate daily vector: directional robust z per feature plus missingness masks."""
    z = directional_z(daily)
    cols = [c for c in CORE if c in z.columns]
    x = z[cols].clip(-6, 8)
    for c in cols:
        x[f"miss_{c}"] = daily[f"miss_{c}"] if f"miss_{c}" in daily.columns else daily[c].isna().astype(int)
    x["watch_worn"] = daily.get("watch_worn", 1)
    return x


def _prep(x: np.ndarray, med: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    if med is None:
        med = np.nanmedian(np.where(np.isfinite(x), x, np.nan), axis=0)
        med = np.where(np.isfinite(med), med, 0.0)
    out = np.where(np.isfinite(x), x, med)
    return out, med


class _WalkForwardModel(Detector):
    """Base for ML models refit on an expanding window of past days only."""

    min_train = 60
    refit_every = 14

    def make_model(self):
        raise NotImplementedError

    def score(self, daily, context=None):
        x_df = model_matrix(daily)
        x = x_df.to_numpy(dtype=float)
        n = len(x)
        valid_row = np.isfinite(x[:, : len(CORE)]).sum(axis=1) >= 2
        out = np.full(n, np.nan)
        model, med, next_fit = None, None, self.min_train
        for t in range(self.min_train, n):
            if t >= next_fit:
                train_idx = [i for i in range(0, t) if valid_row[i]]
                if len(train_idx) >= self.min_train // 2:
                    train, med = _prep(x[train_idx])
                    model = self.make_model()
                    model.fit(train)
                next_fit = t + self.refit_every
            if model is None or not valid_row[t]:
                continue
            row, _ = _prep(x[t: t + 1], med)
            out[t] = self.row_score(model, row)
        return pd.Series(out, index=daily.index)

    @staticmethod
    def row_score(model, row) -> float:
        return float(-model.score_samples(row)[0])


class IsolationForestDetector(_WalkForwardModel):
    """Isolation Forest (Liu et al. 2008) on the multivariate daily vector, walk-forward."""

    name = "isolation_forest"

    def make_model(self):
        from sklearn.ensemble import IsolationForest

        return IsolationForest(n_estimators=150, random_state=0)


class PyodDetector(_WalkForwardModel):
    """Optional pyod ECOD / COPOD, walk-forward. Skipped if pyod is not installed."""

    def __init__(self, kind: str = "ecod"):
        self.kind = kind
        self.name = f"pyod_{kind}"

    @staticmethod
    def available():
        try:
            import pyod  # noqa: F401
        except Exception as exc:
            return False, f"pyod not installed ({exc.__class__.__name__})"
        return True, ""

    def make_model(self):
        if self.kind == "copod":
            from pyod.models.copod import COPOD

            return COPOD()
        from pyod.models.ecod import ECOD

        return ECOD()

    @staticmethod
    def row_score(model, row) -> float:
        return float(model.decision_function(row)[0])


class MatrixProfileDiscord(Detector):
    """Optional stumpy matrix-profile discord on contiguous RHR / HRV segments.

    Left matrix profile: the discord score of a subsequence ending on day t is compared
    only with earlier subsequences, so it is causal. Window 5 days (within 3-7).
    Skipped if stumpy is not installed.
    """

    name = "matrix_profile"

    def __init__(self, window: int = 5):
        self.window = window

    @staticmethod
    def available():
        try:
            import stumpy  # noqa: F401
        except Exception as exc:
            return False, f"stumpy not installed ({exc.__class__.__name__})"
        return True, ""

    def score(self, daily, context=None):
        import stumpy

        m = self.window
        scores = []
        for name in ("resting_hr", "hrv_sdnn_night"):
            x = filled(daily, name).to_numpy(dtype=float)
            out = np.full(len(x), np.nan)
            i = 0
            while i < len(x):
                if not np.isfinite(x[i]):
                    i += 1
                    continue
                j = i
                while j < len(x) and np.isfinite(x[j]):
                    j += 1
                seg = x[i:j]
                if len(seg) >= 4 * m:
                    prof = np.full(len(seg) - m + 1, np.nan)
                    try:
                        mp = stumpy.stump(seg, m=m, ignore_trivial=True)
                        dist = stumpy.core.mass
                        for k in range(len(prof)):
                            left = int(mp[k, 2])
                            if left >= 0:
                                # Distance to the nearest earlier subsequence only (causal).
                                prof[k] = float(dist(seg[k: k + m], seg)[left])
                    except Exception:
                        pass
                    out[i + m - 1: i + m - 1 + len(prof)] = prof
                i = j
            s = pd.Series(out, index=daily.index)
            # Normalize by trailing median so segments are comparable.
            scores.append(s / s.shift(1).rolling(60, min_periods=10).median())
        return pd.concat(scores, axis=1).max(axis=1)


class ChangepointDetector(Detector):
    """Optional ruptures changepoint score: cost reduction from a break in the last 3 days
    of a trailing 30-day window of the combined directional z. Skipped without ruptures.
    """

    name = "changepoint"

    @staticmethod
    def available():
        try:
            import ruptures  # noqa: F401
        except Exception as exc:
            return False, f"ruptures not installed ({exc.__class__.__name__})"
        return True, ""

    def score(self, daily, context=None):
        import ruptures as rpt

        z = directional_z(daily)[[c for c in CORE]].clip(-6, 8)
        arr = z.to_numpy(dtype=float)
        out = np.full(len(arr), np.nan)
        for t in range(30, len(arr)):
            win = arr[t - 29: t + 1]
            keep = np.isfinite(win).mean(axis=0) > 0.6
            if keep.sum() == 0:
                continue
            win = win[:, keep]
            med = np.nanmedian(win, axis=0)
            win = np.where(np.isfinite(win), win, med)
            base = rpt.costs.CostL2().fit(win).error(0, len(win))
            best = 0.0
            for b in range(len(win) - 4, len(win) - 1):
                cost = rpt.costs.CostL2().fit(win)
                gain = base - (cost.error(0, b) + cost.error(b, len(win)))
                # Only upward (illness-like) shifts count.
                if win[b:].mean() > win[:b].mean():
                    best = max(best, gain)
            out[t] = best
        return pd.Series(out, index=daily.index)


class AutoencoderDetector(Detector):
    """Small 1D-conv autoencoder on 14-day windows, walk-forward, masked reconstruction loss.

    Trains only on windows that contain no logged illness/symptom day and end before the
    scored block. Input = directional robust z (short-gap filled) plus missingness masks.
    Uses CUDA if available, else CPU. Skipped if torch is not installed.
    """

    name = "autoencoder"
    window = 14

    def __init__(self, epochs: int = 40, refit_every: int = 60, min_train: int = 60, seed: int = 0):
        self.epochs, self.refit_every, self.min_train, self.seed = epochs, refit_every, min_train, seed

    @staticmethod
    def available():
        try:
            import torch  # noqa: F401
        except Exception as exc:
            return False, f"torch not installed ({exc.__class__.__name__})"
        return True, ""

    def score(self, daily, context=None):
        import torch
        from torch import nn

        torch.manual_seed(self.seed)
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        z = directional_z(daily)[CORE].clip(-6, 8)
        mask = pd.DataFrame({c: 1.0 - (daily[f"miss_{c}"] if f"miss_{c}" in daily else daily[c].isna()).astype(float)
                             for c in CORE}, index=daily.index)
        values = z.to_numpy(dtype=float)
        observed = np.isfinite(values)
        values = np.where(observed, values, 0.0)
        feats = np.concatenate([values, mask.to_numpy(dtype=float)], axis=1).astype(np.float32)
        loss_mask = (observed & (mask.to_numpy() > 0)).astype(np.float32)
        event = np.zeros(len(daily), dtype=bool)
        if context and "event_days" in context:
            event = context["event_days"].reindex(daily.index).fillna(False).to_numpy(dtype=bool)
        w = self.window
        n = len(daily)

        def windows(end_indices):
            xs = np.stack([feats[e - w + 1: e + 1] for e in end_indices])
            ms = np.stack([loss_mask[e - w + 1: e + 1] for e in end_indices])
            return xs, ms

        class AE(nn.Module):
            def __init__(self, c):
                super().__init__()
                self.enc = nn.Sequential(nn.Conv1d(c, 16, 3, padding=1), nn.ReLU(), nn.Conv1d(16, 8, 3, padding=1), nn.ReLU())
                self.dec = nn.Sequential(nn.Conv1d(8, 16, 3, padding=1), nn.ReLU(), nn.Conv1d(16, c, 3, padding=1))

            def forward(self, x):
                return self.dec(self.enc(x))

        out = np.full(n, np.nan)
        start = max(self.min_train, w)
        for block in range(start, n, self.refit_every):
            ends = [e for e in range(w - 1, block) if not event[e - w + 1: e + 1].any()]
            if len(ends) < 20:
                continue
            xs, ms = windows(ends)
            xt = torch.tensor(xs).permute(0, 2, 1).to(device)
            mt = torch.tensor(ms).permute(0, 2, 1).to(device)
            model = AE(feats.shape[1]).to(device)
            opt = torch.optim.Adam(model.parameters(), lr=1e-2)
            target = xt[:, : len(CORE)]
            for _ in range(self.epochs):
                opt.zero_grad()
                rec = model(xt)[:, : len(CORE)]
                loss = (((rec - target) ** 2) * mt).sum() / mt.sum().clamp(min=1.0)
                loss.backward()
                opt.step()
            model.eval()
            block_ends = list(range(block, min(n, block + self.refit_every)))
            xs, ms = windows(block_ends)
            with torch.no_grad():
                xt = torch.tensor(xs).permute(0, 2, 1).to(device)
                rec = model(xt)[:, : len(CORE)].cpu().numpy().transpose(0, 2, 1)
            err = ((rec - xs[:, :, : len(CORE)]) ** 2) * ms
            # Error on the last 3 days of each window, so the score tracks recent change.
            recent_err = err[:, -3:, :].sum(axis=(1, 2))
            recent_n = ms[:, -3:, :].sum(axis=(1, 2))
            for e, se, sn in zip(block_ends, recent_err, recent_n):
                if sn > 0:
                    out[e] = se / sn
        return pd.Series(out, index=daily.index)


def build_detectors(include_autoencoder: bool = True) -> tuple[list[Detector], dict[str, str]]:
    """Return usable detectors and a dict of skipped optional detectors with reasons."""
    detectors: list[Detector] = [RobustBaseline(), CusumRHR(), NightSignal(), TwoSidedCusum(),
                                 KofNVote(), IsolationForestDetector()]
    skipped: dict[str, str] = {}
    optional: list[Detector] = [ChangepointDetector(), MatrixProfileDiscord(), PyodDetector("ecod"), PyodDetector("copod")]
    if include_autoencoder:
        optional.append(AutoencoderDetector())
    else:
        skipped["autoencoder"] = "disabled with --no-autoencoder"
    for det in optional:
        ok, reason = det.available()
        if ok:
            detectors.append(det)
        else:
            skipped[det.name] = reason
    return detectors, skipped
