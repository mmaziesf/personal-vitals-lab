"""Tests for the v2 anomaly pipeline on SYNTHETIC data only."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analysis.anomaly import v2detectors  # noqa: E402
from analysis.anomaly.bocpd import bocpd, changepoints  # noqa: E402
from analysis.anomaly.injection import detectable, inject, mde, plan, run_injections, sd_table, summarize  # noqa: E402
from analysis.anomaly.labels import loeo_budget  # noqa: E402
from analysis.anomaly.scoring import (build_frame, ceiling_check, floored_scale, one_sided_excess,  # noqa: E402
                                      tail_p, window_index)
from analysis.anomaly.stability import fixed_score_stability, jaccard  # noqa: E402
from analysis.anomaly.v2detectors import alert_flags, alert_rate, calibrate, full_scores  # noqa: E402

HAS_CHRONOS = importlib.util.find_spec("torch") is not None and importlib.util.find_spec("chronos") is not None


def make_daily(n: int = 300, seed: int = 3, missing: float = 0.5) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2025-05-01", periods=n, freq="D")
    worn = rng.random(n) > missing
    rhr = np.round(55 + rng.normal(0, 1.5, n))
    d = pd.DataFrame(index=idx)
    d["resting_hr"] = rhr
    d["night_hr"] = rhr + 3 + rng.normal(0, 1.0, n)
    d["hrv_sdnn_night"] = 50 + rng.normal(0, 6, n)
    d["rmssd_night"] = 40 + rng.normal(0, 5, n)
    d["resp_rate_night"] = 14 + rng.normal(0, 0.5, n)
    d["wrist_temp"] = rng.normal(0, 0.2, n)
    d["spo2_night_median"] = np.round(96 + rng.normal(0, 0.8, n))
    d["sleep_efficiency"] = np.minimum(1.0, 0.98 + rng.normal(0, 0.03, n))
    d["sleep_hours"] = 7 + rng.normal(0, 0.5, n)
    d["steps"] = np.maximum(0, 8000 + rng.normal(0, 2000, n))
    for c in ("night_hr", "hrv_sdnn_night", "rmssd_night", "resp_rate_night", "wrist_temp",
              "spo2_night_median", "sleep_efficiency", "sleep_hours"):
        d.loc[~worn, c] = np.nan
    d.loc[rng.random(n) < 0.2, "resting_hr"] = np.nan
    return d


class FastForest:
    def setUp(self):
        self._s, self._t = v2detectors.IFOREST_SEEDS, v2detectors.IFOREST_TREES
        v2detectors.IFOREST_SEEDS, v2detectors.IFOREST_TREES = 2, 25

    def tearDown(self):
        v2detectors.IFOREST_SEEDS, v2detectors.IFOREST_TREES = self._s, self._t


class PercentileTests(unittest.TestCase):
    def test_tail_p_direction_and_midrank(self):
        w = np.arange(1.0, 11.0)[None, :]
        u, p_up = tail_p(np.array([10.0]), w, 1)
        _, p_dn = tail_p(np.array([10.0]), w, -1)
        self.assertAlmostEqual(u[0], (9 + 0.5 + 0.5) / 11)
        self.assertAlmostEqual(p_up[0], 1.0 / 11)
        self.assertGreater(p_dn[0], 0.9)
        _, p_hi = tail_p(np.array([11.0]), w, 1)
        self.assertAlmostEqual(p_hi[0], 0.5 / 11)

    def test_ceiling_ties_never_extreme(self):
        w = np.array([[1.0] * 20 + [0.9] * 10])
        _, p = tail_p(np.array([1.0]), w, -1)
        self.assertGreater(p[0], 0.5)
        self.assertTrue(np.isfinite(p[0]))

    def test_missing_value_gives_nan(self):
        u, p = tail_p(np.array([np.nan]), np.ones((1, 5)), 1)
        self.assertTrue(np.isnan(u[0]) and np.isnan(p[0]))


class CeilingTests(unittest.TestCase):
    def test_ceiling_check(self):
        c = ceiling_check([1.0] * 40 + list(np.linspace(0.8, 0.99, 60)))
        self.assertTrue(c["ceiling"])
        self.assertTrue(c["at_max"])
        self.assertFalse(ceiling_check(np.linspace(0, 1, 100))["ceiling"])

    def test_scale_floor_when_mad_zero(self):
        med, scale = floored_scale(np.ones((1, 30)), res=0.01, longrun_sd=0.2)
        self.assertEqual(med[0], 1.0)
        self.assertAlmostEqual(scale[0], 0.05)

    def test_one_sided_excess(self):
        out = one_sided_excess(np.array([1.0, 0.9, np.nan]), 1.0, -1)
        np.testing.assert_allclose(out[:2], [0.0, 0.1])
        self.assertTrue(np.isnan(out[2]))

    def test_sleep_drop_uses_ceiling(self):
        d = make_daily()
        d.loc[d["sleep_efficiency"].notna().to_numpy() & (np.arange(len(d)) % 2 == 0), "sleep_efficiency"] = 1.0
        f = build_frame(d, d.index[0])
        self.assertTrue(f.ceilings["sleep_efficiency"]["ceiling"])
        self.assertEqual(f.transforms["sleep_efficiency"], 1.0)
        self.assertGreaterEqual(np.nanmin(f.scored["sleep_drop"]), 0.0)


class WindowTests(unittest.TestCase):
    def test_observed_night_window(self):
        obs = np.array([1, 0, 0, 1, 1, 0, 1, 0, 1, 1, 0, 1], dtype=bool)
        idx, valid = window_index(obs, window=3, exclude_recent=1, min_obs=2)
        # Night 11: observed before = 0,3,4,6,8,9; skip the latest (9) -> last 3 = 4,6,8
        self.assertEqual(sorted(idx[11][idx[11] >= 0].tolist()), [4, 6, 8])
        self.assertFalse(valid[3])
        self.assertTrue(valid[11])

    def test_scored_requires_three_core_signals(self):
        d = make_daily()
        f = build_frame(d, d.index[0])
        worn = d["night_hr"].notna().to_numpy()
        self.assertTrue(np.all(f.scored_mask[worn]))
        self.assertFalse(np.any(f.scored_mask[~worn]))


class DetectorTests(FastForest, unittest.TestCase):
    def test_budget_is_respected(self):
        d = make_daily(360)
        f = build_frame(d, d.index[0])
        scores, _ = full_scores(f)
        for name in ("robust_pct", "iforest_pct", "ensemble", "cusum_drift"):
            thr = calibrate(scores[name], f.scored_mask, 2.0)
            self.assertLessEqual(alert_rate(scores[name], thr, f.scored_mask), 2.0 + 1e-9, name)

    def test_insufficient_nights_have_no_score(self):
        d = make_daily()
        f = build_frame(d, d.index[0])
        scores, _ = full_scores(f)
        self.assertTrue(np.all(np.isnan(scores["robust_pct"][~f.scored_mask])))


class InjectionTests(FastForest, unittest.TestCase):
    def test_inject_only_observed_nights(self):
        d = make_daily()
        f = build_frame(d, d.index[0])
        sd = sd_table(f, ["resting_hr", "night_hr"])
        inj = plan(f, 1, seed=1)[0]
        base = inject(f, inj, {"night_hr": 1.0}, 2.0, sd)
        before, after = f.base["night_hr"], base["night_hr"]
        np.testing.assert_array_equal(np.isnan(before), np.isnan(after))
        changed = np.flatnonzero(np.nan_to_num(after - before) != 0)
        s, r, p, c = inj
        self.assertTrue(np.all((changed >= s) & (changed < s + r + p + c)))
        self.assertTrue(np.all(np.nan_to_num(after - before) >= 0))

    def test_gap_injection_is_undetectable(self):
        d = make_daily()
        d.loc[d.index[150:170], ["night_hr", "hrv_sdnn_night", "rmssd_night", "resp_rate_night", "wrist_temp",
                                 "resting_hr"]] = np.nan
        f = build_frame(d, d.index[0])
        self.assertFalse(detectable(f, (152, 2, 3, 3), {"night_hr": 1.0}))

    def test_bigger_bumps_hit_more(self):
        d = make_daily(320, missing=0.3)
        f = build_frame(d, d.index[0])
        scores, cache = full_scores(f)
        thr = {k: calibrate(s, f.scored_mask, 2.0) for k, s in scores.items()}
        flags = {k: alert_flags(scores[k], thr[k], f.scored_mask) for k in scores}
        out = run_injections(f, cache, thr, flags, n_inj=30, ks=(0.5, 4.0), variants=["multi"], jobs=1)
        summ = summarize(out, ["robust_pct", "ensemble"])
        lo = next(r for r in summ if r["k"] == 0.5 and r["detector"] == "robust_pct")
        hi = next(r for r in summ if r["k"] == 4.0 and r["detector"] == "robust_pct")
        self.assertGreater(hi["hit_rate"], lo["hit_rate"])
        self.assertGreater(hi["hit_rate"], 0.5)
        self.assertIn(mde(summ, "robust_pct"), (0.5, 4.0, None))
        strict = summarize(out, ["robust_pct@onset"])
        for r in strict:
            loose = next(x for x in summ if x["k"] == r["k"] and x["detector"] == "robust_pct")
            self.assertLessEqual(r["hits"], loose["hits"])


class StabilityBocpdLabelTests(unittest.TestCase):
    def test_jaccard(self):
        self.assertEqual(jaccard({1, 2}, {2, 3}, {1, 2, 3}), 1 / 3)
        self.assertTrue(np.isnan(jaccard(set(), set(), {1})))

    def test_fixed_score_stability_identical(self):
        days = pd.date_range("2025-01-01", periods=300)
        s = np.random.default_rng(0).random(300)
        st = fixed_score_stability(s, days, np.ones(300, dtype=bool))
        self.assertGreater(st["jaccard_overall"], 0.5)

    def test_bocpd_finds_shift(self):
        rng = np.random.default_rng(1)
        X = np.vstack([rng.normal(0, 1, (150, 3)), rng.normal(2.5, 1, (150, 3))])
        X[rng.random(X.shape) < 0.2] = np.nan
        cps = changepoints(bocpd(X))
        self.assertTrue(any(abs(c - 150) <= 15 for c in cps), cps)

    def test_labels_hook(self):
        score = np.zeros(400)
        starts = [50, 110, 170, 230, 290, 350]
        for s0 in starts:
            score[s0 - 2: s0 + 1] = 5.0
        mask = np.ones(400, dtype=bool)
        self.assertEqual(loeo_budget(score, mask, starts[:3])["status"], "not_tuned")
        res = loeo_budget(score, mask, starts)
        self.assertEqual(res["status"], "tuned")
        self.assertEqual(res["held_out_hit_rate"], 1.0)


@unittest.skipUnless(HAS_CHRONOS, "torch/chronos not installed")
class ChronosTests(unittest.TestCase):
    def test_chronos_quantiles_shape(self):
        from analysis.anomaly.chronos_scorer import ChronosForecaster

        fc = ChronosForecaster("tiny")
        ctx = np.random.default_rng(0).normal(55, 2, (4, 30))
        ctx[0, :10] = np.nan
        q10, q50, q90 = fc.quantiles(ctx)
        self.assertTrue(np.all(q10 <= q90))


class PipelineV2Tests(FastForest, unittest.TestCase):
    def test_end_to_end_synthetic(self):
        from analysis.anomaly.pipeline_v2 import run_v2
        from analysis.anomaly.synthetic import write_export

        with tempfile.TemporaryDirectory() as tmp:
            info = write_export(Path(tmp) / "export", seed=7, zipped=True)
            res = run_v2(info["zip"], Path(tmp) / "out", n_inj=6, jobs=1, chronos_sizes=[], stability=False,
                         ks=(2.0,), variants=["multi"])
            self.assertTrue((Path(tmp) / "out" / "summary_v2.md").exists())
            self.assertIn(res["winner"], res["detectors"])
            self.assertEqual(oct((Path(tmp) / "out").stat().st_mode & 0o777), "0o700")


if __name__ == "__main__":
    unittest.main()
