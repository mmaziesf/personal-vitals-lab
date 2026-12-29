"""Chronos-Bolt challenger: one-night-ahead forecast residual scorer (needs torch + chronos-forecasting).

Predicts each night of resting HR, HRV (SDNN) and wrist temperature from the last 30 observed
nights and scores how far the real value falls outside the predicted 10-90% band in the
direction of interest. Kept only if its interval calibration beats a rolling-median forecast.
Models: amazon/chronos-bolt-tiny and amazon/chronos-bolt-small (Apache-2.0).
Personal research only; not a medical device.
"""

from __future__ import annotations

import numpy as np

from .scoring import Frame
from .v2detectors import FORECAST_FEATURES, forecast_contexts, rollmed_quantiles

MODELS = {"tiny": "amazon/chronos-bolt-tiny", "small": "amazon/chronos-bolt-small"}


def available() -> tuple[bool, str]:
    try:
        import chronos  # noqa: F401
        import torch  # noqa: F401
    except Exception as exc:
        return False, f"torch/chronos not installed ({exc.__class__.__name__})"
    return True, ""


class ChronosForecaster:
    def __init__(self, size: str = "tiny", device: str | None = None, batch: int = 2048):
        import torch
        from chronos import BaseChronosPipeline

        self.torch = torch
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.pipe = BaseChronosPipeline.from_pretrained(MODELS[size], device_map=self.device,
                                                        torch_dtype=torch.float32)
        self.batch = batch
        self.name = f"chronos_{size}"

    def quantiles(self, ctx: np.ndarray, f: str | None = None):
        """ctx: (m, L) left-padded with NaN. Returns q10, q50, q90 arrays (m,)."""
        m = len(ctx)
        out = np.full((m, 3), np.nan)
        torch = self.torch
        for i in range(0, m, self.batch):
            c = torch.tensor(ctx[i:i + self.batch], dtype=torch.float32)
            with torch.no_grad():
                q, _ = self.pipe.predict_quantiles(c, prediction_length=1, quantile_levels=[0.1, 0.5, 0.9])
            out[i:i + self.batch] = q[:, 0, :].float().cpu().numpy()
        return out[:, 0], out[:, 1], out[:, 2]


def interval_metrics(x, q10, q50, q90, scale: float) -> dict:
    """Coverage of the 10-90% band (target 0.80), Winkler interval score and pinball loss, both
    divided by the feature's long-run SD so features are comparable."""
    a = 0.2
    ok = np.isfinite(x) & np.isfinite(q10) & np.isfinite(q90)
    x, q10, q50, q90 = x[ok], q10[ok], q50[ok], q90[ok]
    if len(x) == 0:
        return {"n": 0}
    cov = float(np.mean((x >= q10) & (x <= q90)))
    wink = (q90 - q10) + (2 / a) * np.maximum(q10 - x, 0) + (2 / a) * np.maximum(x - q90, 0)
    pin = 0.0
    for q, lev in ((q10, 0.1), (q50, 0.5), (q90, 0.9)):
        d = x - q
        pin += np.mean(np.maximum(lev * d, (lev - 1) * d))
    s = scale if scale and np.isfinite(scale) and scale > 0 else 1.0
    return {"n": int(len(x)), "coverage": cov, "coverage_error": abs(cov - 0.8),
            "interval_score": float(np.mean(wink) / s), "pinball": float(pin / 3 / s),
            "mae_median": float(np.mean(np.abs(x - q50)) / s)}


def calibration_table(frame: Frame, forecaster) -> list[dict]:
    """Real-data interval calibration of the forecaster vs the rolling-median baseline."""
    rows = np.arange(frame.n)
    out = []
    for f in FORECAST_FEATURES:
        ctx, x, ok = forecast_contexts(frame, frame.scored, f, rows)
        if len(x) == 0:
            continue
        rm = interval_metrics(x, *rollmed_quantiles(ctx), frame.longrun_sd[f])
        ch = interval_metrics(x, *forecaster.quantiles(ctx, f), frame.longrun_sd[f])
        out.append({"feature": f, "model": "rolling_median", **rm})
        out.append({"feature": f, "model": forecaster.name, **ch})
    return out


def beats_rolling_median(table: list[dict], name: str) -> tuple[bool, str]:
    """Keep rule: smaller coverage error on >= 2 of 3 features and a mean interval score no worse."""
    by = {}
    for r in table:
        by.setdefault(r["feature"], {})[r["model"]] = r
    wins, iscore_c, iscore_r = 0, [], []
    for f, d in by.items():
        if name in d and "rolling_median" in d and d[name].get("n"):
            wins += d[name]["coverage_error"] < d["rolling_median"]["coverage_error"]
            iscore_c.append(d[name]["interval_score"])
            iscore_r.append(d["rolling_median"]["interval_score"])
    if not iscore_c:
        return False, "no forecastable nights"
    ok = wins >= min(2, len(iscore_c)) and np.mean(iscore_c) <= np.mean(iscore_r)
    return bool(ok), (f"coverage error better on {wins}/{len(iscore_c)} features; mean interval score "
                      f"{np.mean(iscore_c):.3f} vs rolling median {np.mean(iscore_r):.3f}")
