"""Tests for confounders.py on SYNTHETIC data only."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analysis.anomaly.confounders import (  # noqa: E402
    event_aligned, exposure_window, flag_rate, stretch_events, travel_covariates,
)


def synth(n=400, seed=0, bump=0.0):
    rng = np.random.default_rng(seed)
    days = pd.date_range("2025-01-01", periods=n, freq="D")
    events = days[20::9][:30]
    y = rng.normal(60, 3, n)
    pos = {d: i for i, d in enumerate(days)}
    for e in events:
        j = pos[e] + 1
        if j < n:
            y[j] += bump
    df = pd.DataFrame({"night_hr": y, "scored": True}, index=days)
    return df, pd.DatetimeIndex(events)


class Confounders(unittest.TestCase):
    def test_stretch_counts(self):
        ev = pd.DatetimeIndex(["2025-03-01", "2025-03-04", "2025-03-06", "2025-03-12"])
        rows = stretch_events([("2025-03-04", "2025-03-08")], ev)
        self.assertEqual(rows[0]["inside"], 2)
        self.assertEqual(rows[0]["before_3d"], 1)
        self.assertEqual(rows[0]["inside_offsets"], [0, 2])
        self.assertEqual(rows[0]["before_offsets"], [-3])

    def test_null_effect_small(self):
        df, ev = synth(bump=0.0)
        res = event_aligned(df, ev, pd.Timestamp("2024-01-01"), signals=["night_hr"], lags=[1], n_perm=200, n_boot=200)
        r = res[0]
        self.assertLess(abs(r["diff"]), 1.5)
        self.assertGreater(r["p_perm"], 0.05)

    def test_planted_effect_detected(self):
        df, ev = synth(bump=6.0)
        res = event_aligned(df, ev, pd.Timestamp("2024-01-01"), signals=["night_hr"], lags=[1, -2], n_perm=200, n_boot=200)
        by = {r["lag"]: r for r in res}
        self.assertGreater(by[1]["diff"], 3.0)
        self.assertLess(by[1]["p_perm"], 0.05)
        self.assertLess(by[1]["ci_lo"], by[1]["diff"])
        self.assertGreater(by[1]["ci_hi"], by[1]["diff"])
        self.assertLess(abs(by[-2]["diff"]), 2.0)

    def test_exposure_and_flag_rate(self):
        days = pd.date_range("2025-01-01", periods=60, freq="D")
        ev = pd.DatetimeIndex(["2025-01-10"])
        ex = exposure_window(days, ev, 0, 2)
        self.assertEqual(int(ex.sum()), 3)
        alert = np.zeros(60, int)
        alert[9:12] = 1
        r = flag_rate(days, alert, np.ones(60, bool), ex)
        self.assertEqual(r["flag_rate_exposed"], 1.0)
        self.assertEqual(r["flag_rate_other"], 0.0)
        self.assertGreater(r["diff"], 0.9)

    def test_travel_covariates(self):
        days = pd.date_range("2025-04-01", periods=40, freq="D")
        t = pd.DataFrame({"departure": pd.to_datetime(["2025-04-10"]), "return": pd.to_datetime(["2025-04-15"]),
                          "destination": ["Toronto (Canada)"], "tz_shift_h": [3]})
        c = travel_covariates(t, days)
        self.assertTrue(c.loc["2025-04-09", "travel_pm1"])
        self.assertTrue(c.loc["2025-04-16", "travel_pm1"])
        self.assertFalse(c.loc["2025-04-08", "travel_pm1"])
        self.assertEqual(int(c["away"].sum()), 4)
        self.assertTrue(c.loc["2025-04-12", "toronto"])
        self.assertEqual(c.loc["2025-04-12", "tz_shift_h"], 3)
        t2 = t.assign(destination=["Vancouver (Canada)"], tz_shift_h=[0])
        self.assertEqual(int(travel_covariates(t2, days)["toronto"].sum()), 0)


if __name__ == "__main__":
    unittest.main()
