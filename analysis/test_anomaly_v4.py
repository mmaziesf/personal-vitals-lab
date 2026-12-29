"""Tests for v4 rhythm channels and injections on SYNTHETIC data only."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analysis.anomaly import v2detectors  # noqa: E402
from analysis.anomaly.pipeline_v4 import (LIT, OP, inject_abs, plan_slow, recovery_days,  # noqa: E402
                                          trailing_mean)
from analysis.anomaly.rhythm import cosinor, dipping_from, rest_activity, sleep_regularity  # noqa: E402
from analysis.anomaly.scoring import build_frame, derive  # noqa: E402
from analysis.anomaly.shaping import real_run, thresholds  # noqa: E402
from analysis.test_anomaly_v2 import make_daily  # noqa: E402

TZ = "America/Los_Angeles"


def windows(n=20, shift_every=0, shift_h=3.0):
    rows = []
    for i in range(n):
        night = pd.Timestamp("2026-01-02") + pd.Timedelta(days=i)
        off = shift_h if (shift_every and i % shift_every == 0) else 0.0
        s = (night - pd.Timedelta(hours=1) + pd.Timedelta(hours=off)).tz_localize(TZ)
        rows.append({"start": s, "end": s + pd.Timedelta(hours=8), "night": night, "stage": "asleep"})
    return pd.DataFrame(rows)


def with_extras(n=260):
    d = make_daily(n, missing=0.1)
    rng = np.random.default_rng(3)
    d["day_hr"] = 72 + rng.normal(0, 1.5, n)
    d["hrv_mesor"] = 45 + rng.normal(0, 2, n)
    d["m10"] = 500 + rng.normal(0, 30, n)
    d["l5"] = 10 + rng.normal(0, 2, n).clip(-8, 8)
    d["ra"] = (d["m10"] - d["l5"]) / (d["m10"] + d["l5"])
    return d


class Rhythm(unittest.TestCase):
    def test_cosinor_recovers_known_rhythm(self):
        h = np.arange(0, 24, 0.5)
        m, a, ph = cosinor(h, 50 + 10 * np.cos(2 * np.pi * (h - 15) / 24))
        self.assertAlmostEqual(m, 50, places=6)
        self.assertAlmostEqual(a, 10, places=6)
        self.assertAlmostEqual(ph, 15, places=6)

    def test_sri_identical_days_is_100_and_irregular_is_lower(self):
        idx = pd.date_range("2026-01-02", periods=20, freq="D")
        r = sleep_regularity(windows(), idx)
        self.assertTrue(np.allclose(r["sri"].dropna(), 100))
        self.assertTrue(np.allclose(r["sleep_onset_sd"].dropna(), 0))
        self.assertTrue(np.allclose(r["midsleep_shift"].dropna(), 0))
        irr = sleep_regularity(windows(shift_every=2), idx)
        self.assertLess(irr["sri"].dropna().median(), 90)
        self.assertGreater(irr["sleep_onset_sd"].dropna().median(), 1)

    def test_rest_activity_profiles(self):
        idx = pd.date_range("2026-01-01", periods=14, freq="D")
        prof = np.where((np.arange(24) >= 9) & (np.arange(24) < 19), 500.0, 0.0)
        H = pd.DataFrame(np.tile(prof, (14, 1)), index=idx)
        ra = rest_activity(H).dropna()
        self.assertTrue(np.allclose(ra["ra"], 1.0))
        self.assertTrue(np.allclose(ra["is_"], 1.0))
        rng = np.random.default_rng(0)
        Hn = pd.DataFrame(rng.uniform(0, 500, (14, 24)), index=idx)
        rn = rest_activity(Hn).dropna()
        self.assertLess(rn["is_"].median(), 0.5)
        self.assertGreater(rn["iv"].median(), ra["iv"].median())
        self.assertLess(rn["ra"].median(), 0.9)


class Injection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._s, cls._t = v2detectors.IFOREST_SEEDS, v2detectors.IFOREST_TREES
        v2detectors.IFOREST_SEEDS, v2detectors.IFOREST_TREES = 1, 10
        cls.d = with_extras()
        cls.frame = build_frame(cls.d, cls.d.index[0], extra=["dipping", "ra", "hrv_mesor", "steps"],
                                carry=["day_hr", "m10", "l5"])

    @classmethod
    def tearDownClass(cls):
        v2detectors.IFOREST_SEEDS, v2detectors.IFOREST_TREES = cls._s, cls._t

    def test_dipping_direction_under_night_hr_rise(self):
        self.assertAlmostEqual(dipping_from([70.0], [60.0])[0], 10 / 70)
        inj = (150, 2, 3, 3)
        before = derive(self.frame.base, self.frame.transforms)["dipping"]
        after = derive(inject_abs(self.frame, inj, LIT["lit_hr"]), self.frame.transforms)["dipping"]
        seg = slice(151, 156)
        ok = np.isfinite(before[seg]) & np.isfinite(after[seg])
        self.assertTrue(ok.any())
        self.assertTrue(np.all(after[seg][ok] < before[seg][ok]))
        same = derive(inject_abs(self.frame, inj, LIT["lit_hr_day"]), self.frame.transforms)["dipping"]
        self.assertLess(np.nanmax(np.abs(same[seg] - before[seg])), np.nanmax(np.abs(after[seg] - before[seg])))

    def test_steps_and_trailing_channels(self):
        inj = (150, 1, 3, 3)
        b = inject_abs(self.frame, inj, LIT["lit_steps2000"])
        st = self.frame.base["steps"]
        ok = np.isfinite(st[150:157])
        self.assertTrue(np.all(b["steps"][150:157][ok] <= st[150:157][ok]))
        self.assertTrue(np.all(b["steps"][np.isfinite(b["steps"])] >= 0))
        self.assertLess(np.nanmean(b["ra"][151:160]), np.nanmean(self.frame.base["ra"][151:160]))
        h = inject_abs(self.frame, inj, LIT["lit_hrv"])
        dm = h["hrv_mesor"] - self.frame.base["hrv_mesor"]
        self.assertGreater(np.nanmin(dm[150:165]), -4.0 - 1e-9)
        self.assertLess(np.nanmin(dm[150:165]), -1.0)
        self.assertTrue(np.allclose(trailing_mean(np.array([0, 0, 5.0, 5.0, 0]), 2), [0, 0, 2.5, 5, 2.5]))

    def test_extra_channels_run_and_recovery(self):
        sc, cc = v2detectors.full_scores(self.frame, seeds=range(1), n_estimators=10)
        thr = thresholds(self.frame, sc, cc, OP)
        out = real_run(self.frame, OP, thr)
        self.assertEqual(out["P"].shape[1], len(self.frame.channels))
        self.assertIn("dipping", self.frame.channels)
        r = recovery_days(self.frame, out, 100, 105)
        self.assertTrue(r is None or 1 <= r <= 60)

    def test_plan_slow_ramps(self):
        p = plan_slow(self.frame, 30, seed=1)
        self.assertTrue(p)
        self.assertTrue(all(14 <= r <= 49 and pl == 7 and c == 0 for _, r, pl, c in p))


if __name__ == "__main__":
    unittest.main()
