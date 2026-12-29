"""Tests for v5 lead-time options on SYNTHETIC data only."""

from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analysis.anomaly import v2detectors  # noqa: E402
from analysis.anomaly.pipeline_v5 import BASE  # noqa: E402
from analysis.anomaly.scoring import build_frame  # noqa: E402
from analysis.anomaly.shaping import real_run, thresholds  # noqa: E402
from analysis.test_anomaly_v2 import make_daily  # noqa: E402

COLS = ["resting_hr", "night_hr", "hrv_sdnn_night", "rmssd_night"]
BUMP = [15, 15, -25, -25]


class LeadOptions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._s, cls._t = v2detectors.IFOREST_SEEDS, v2detectors.IFOREST_TREES
        v2detectors.IFOREST_SEEDS, v2detectors.IFOREST_TREES = 1, 10
        d = make_daily(260, missing=0.0)
        d.loc[d.index[150], COLS] += BUMP            # isolated single very abnormal night
        d.loc[d.index[200], COLS] += BUMP            # two abnormal nights split by a 5-night gap
        d.loc[d.index[201:206]] = np.nan
        d.loc[d.index[206], COLS] += BUMP
        cls.f = build_frame(d, d.index[0])
        cls.sc, cls.cc = v2detectors.full_scores(cls.f, seeds=range(1), n_estimators=10)

    @classmethod
    def tearDownClass(cls):
        v2detectors.IFOREST_SEEDS, v2detectors.IFOREST_TREES = cls._s, cls._t

    def run_(self, sh):
        return real_run(self.f, sh, thresholds(self.f, self.sc, self.cc, sh))

    def test_fast_path_enters_on_one_night(self):
        base, fast = self.run_(BASE), self.run_(replace(BASE, fast_pct=98.0, fast_ch_pct=99.0))
        self.assertNotIn(150, base["entries"])
        self.assertIn(150, fast["entries"])
        self.assertIn(150, fast["fast_entries"])

    def test_observed_window_ignores_stale_night(self):
        base, w5 = self.run_(BASE), self.run_(replace(BASE, win_days=5))
        self.assertIn(206, base["entries"])
        self.assertNotIn(206, w5["entries"])

    def test_watch_tier_is_internal(self):
        base, w = self.run_(BASE), self.run_(replace(BASE, watch_pct=80.0))
        self.assertTrue(np.array_equal(base["alert"], w["alert"]))
        self.assertGreater(len(w["watch_entries"]), 0)
        self.assertFalse((w["watch"] & w["alert"]).any())

    def test_defaults_unchanged(self):
        self.assertEqual(BASE.key, "kofn_k2|p91|x0.5|L10")


if __name__ == "__main__":
    unittest.main()
