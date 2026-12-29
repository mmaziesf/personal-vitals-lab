"""Tests for v3 alert shaping on SYNTHETIC data only."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analysis.anomaly import v2detectors  # noqa: E402
from analysis.anomaly.scoring import build_frame, derive  # noqa: E402
from analysis.anomaly.shaping import (Shape, episodes, grid, local_run, meets_constraints, real_run,  # noqa: E402
                                      refit_bank, thresholds)
from analysis.test_anomaly_v2 import make_daily  # noqa: E402
from analysis.anomaly.v2detectors import full_scores  # noqa: E402


class Fast(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._s, cls._t = v2detectors.IFOREST_SEEDS, v2detectors.IFOREST_TREES
        v2detectors.IFOREST_SEEDS, v2detectors.IFOREST_TREES = 2, 20
        d = make_daily(320, missing=0.2)
        # A sustained 3-week shift and a short 4-night bump.
        d.loc[d.index[200:222], ["resting_hr", "night_hr"]] += 8
        d.loc[d.index[200:222], ["hrv_sdnn_night", "rmssd_night"]] -= 15
        d.loc[d.index[120:124], ["resting_hr", "night_hr", "wrist_temp"]] += [6, 6, 0.6]
        cls.frame = build_frame(d, d.index[0])
        cls.scores, cls.cache = full_scores(cls.frame)

    @classmethod
    def tearDownClass(cls):
        v2detectors.IFOREST_SEEDS, v2detectors.IFOREST_TREES = cls._s, cls._t

    def run_shape(self, sh):
        thr = thresholds(self.frame, self.scores, self.cache, sh)
        return thr, real_run(self.frame, sh, thr, self.cache["bank"])


class ShapingTests(Fast):
    def test_grid_size(self):
        self.assertEqual(len(grid()), 60)

    def test_max_length_and_reset(self):
        sh = Shape("kofn_k2", 85.0, 1.0, 10)
        _, out = self.run_shape(sh)
        for a, b in episodes(out["flag"], 0):
            self.assertLessEqual(int(out["flag"][a: b + 1].sum()), 10)
        self.assertGreaterEqual(out["n_resets"], 1)
        self.assertTrue(any(195 <= r <= 225 for r in out["resets"]), out["resets"])

    def test_entry_needs_two_of_three(self):
        sh = Shape("robust_pct", 90.0, 0.5, 14)
        thr, out = self.run_shape(sh)
        for t in out["entries"]:
            prev = [x for x in range(max(0, t - 5), t) if self.frame.scored_mask[x]][-2:]
            above = [out["score"][x] > thr["hi"] for x in prev]
            self.assertGreater(out["score"][t], thr["hi"])
            self.assertTrue(any(above))

    def test_baseline_frozen_during_alert(self):
        sh = Shape("kofn_k2", 85.0, 1.0, 14)
        _, out = self.run_shape(sh)
        self.assertTrue(np.all(out["froze"] <= out["flag"]))
        self.assertTrue(out["froze"].any())

    def test_local_run_reproduces_real(self):
        for sh in (Shape("kofn_k2", 88.0, 0.5, 10), Shape("two_tier", 88.0, 1.0, 14)):
            thr, out = self.run_shape(sh)
            for s in (60, 118, 205, 250):
                loc = local_run(self.frame, sh, thr, out, self.frame.scored, s, s + 9, self.cache["bank"])
                np.testing.assert_array_equal(loc["flag"][s: s + 10], out["flag"][s: s + 10])
                np.testing.assert_array_equal(loc["tier"][s: s + 10], out["tier"][s: s + 10])
                self.assertEqual([e for e in out["alert_entries"] if s <= e <= s + 9], loc["alert_entries"])

    def test_two_tier_alert_inside_watch(self):
        _, out = self.run_shape(Shape("two_tier", 85.0, 1.0, 14))
        self.assertTrue(np.all(out["tier"] <= out["flag"]))

    def test_merge_and_constraints(self):
        a = np.zeros(30, dtype=bool)
        a[[2, 3, 6, 7, 15]] = True
        self.assertEqual(episodes(a, 3), [(2, 7), (15, 15)])
        self.assertTrue(meets_constraints({"starts_per_30": 2.0, "flag_share": 0.1}))
        self.assertFalse(meets_constraints({"starts_per_30": 2.1, "flag_share": 0.05}))

    def test_refit_only_touches_later_blocks(self):
        bank = self.cache["bank"]
        s = int(bank.block_start[3]) - 2
        nb = refit_bank(bank, self.frame, derive(self.frame.base, self.frame.transforms), s, s + 8)
        self.assertIs(nb.blocks[2], bank.blocks[2])
        self.assertIsNot(nb.blocks[3], bank.blocks[3])


class PipelineV3Tests(Fast):
    def test_end_to_end_synthetic(self):
        from analysis.anomaly.pipeline_v3 import run_v3
        from analysis.anomaly.synthetic import write_export

        with tempfile.TemporaryDirectory() as tmp:
            info = write_export(Path(tmp) / "export", seed=7, zipped=True)
            shapes = [Shape("kofn_k2", 94.0, 1.0, 10), Shape("two_tier", 94.0, 1.0, 14)]
            res = run_v3(info["zip"], Path(tmp) / "out", n_inj=4, jobs=1, ks=(1.5,), shapes=shapes,
                         stability=False, refit_check=2)
            self.assertTrue((Path(tmp) / "out" / "summary_v3.md").exists())
            self.assertIn(res["winner"], [s.key for s in shapes])
            self.assertIn("max_abs_diff", res["refit_check"])


if __name__ == "__main__":
    unittest.main()
