"""Tests for analysis.anomaly on SYNTHETIC data only."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analysis.anomaly.features import build_features, fill_short_gaps  # noqa: E402
from analysis.anomaly.loader import load_export  # noqa: E402
from analysis.anomaly.pipeline import run  # noqa: E402
from analysis.anomaly.synthetic import write_export  # noqa: E402

def _torch_usable() -> bool:
    """torch installed AND able to share arrays with this numpy (a JetPack torch built for numpy 1.x fails here)."""
    if importlib.util.find_spec("torch") is None:
        return False
    try:
        import numpy as _np
        import torch as _torch

        _torch.from_numpy(_np.zeros(2, dtype=_np.float32))
        return True
    except Exception:
        return False


HAS_TORCH = _torch_usable()


class FeatureTests(unittest.TestCase):
    def test_short_gaps_filled_long_gaps_not(self):
        s = pd.Series([1.0, np.nan, np.nan, 2.0, np.nan, np.nan, np.nan, np.nan, 3.0])
        out = fill_short_gaps(s, max_gap=3)
        self.assertEqual(out.iloc[1], 1.0)
        self.assertTrue(np.isnan(out.iloc[4]))
        self.assertTrue(np.isnan(out.iloc[7]))
        self.assertEqual(out.iloc[8], 3.0)

    def test_features_have_masks_and_worn_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            info = write_export(Path(tmp), zipped=True)
            daily = build_features(load_export(info["zip"]), "America/Los_Angeles")
        self.assertEqual(len(daily), 365)
        for col in ("resting_hr", "night_hr", "hrv_sdnn_night", "rmssd_night", "wrist_temp", "sleep_hours"):
            self.assertIn(f"miss_{col}", daily.columns)
            self.assertGreater(daily[col].notna().sum(), 50, col)
        self.assertIn("watch_worn", daily.columns)
        self.assertIn(int((daily["watch_worn"] == 0).sum()), (5, 6))
        # Night of Jan 1 evening belongs to Jan 2: resting HR and night HR both present.
        self.assertTrue(daily["night_hr"].iloc[2:10].notna().all())


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.info = write_export(root / "export", seed=7, zipped=True)
        cls.episodes = root / "episodes.csv"
        cls.episodes.write_text("start_date,end_date,type,note\n2025-02-10,2025-02-12,travel,remembered trip\n")
        cls.out = root / "report"
        cls.result = run(cls.info["zip"], cls.out, episodes=cls.episodes, n_perm=200)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_outputs_written(self):
        for name in ("daily_scores.csv", "detector_metrics.csv", "event_alignment.csv", "summary.md",
                     "timeline.png", "zscore_heatmap.png", "events_used.csv"):
            self.assertTrue((self.out / name).exists(), name)
        events = pd.read_csv(self.out / "events_used.csv")
        self.assertIn("episodes_csv", set(events["source"]))
        self.assertEqual(int((events["category"] == "confounder").sum()), 4)  # 3 alcohol + 1 travel
        text = (self.out / "summary.md").read_text().lower()
        self.assertIn("not a medical device", text)
        self.assertNotIn("diagnos", text)

    def test_ensemble_detects_episodes_early_with_few_false_alerts(self):
        m = self.result["detectors"]["ensemble_baseline_and_iforest"]
        self.assertEqual(m["events"], 3)
        self.assertGreaterEqual(m["hits"], 2)
        leads = [l for l in m["lead_days"] if l is not None]
        self.assertGreaterEqual(sum(1 for l in leads if l >= 1), 2)
        self.assertLessEqual(m["false_alerts_per_month"], 2.0)

    def test_baseline_detectors_flag_most_episodes(self):
        for name in ("robust_baseline", "nightsignal", "isolation_forest"):
            m = self.result["detectors"][name]
            self.assertGreaterEqual(m["hits"], 2, name)
            self.assertLessEqual(m["false_alerts_per_month"], 2.0, name)

    @unittest.skipUnless(HAS_TORCH, "torch not installed")
    def test_autoencoder_runs_when_torch_present(self):
        self.assertIn("autoencoder", self.result["detectors"])
        self.assertGreaterEqual(self.result["detectors"]["autoencoder"]["hits"], 2)

    def test_without_torch_autoencoder_is_skipped(self):
        if HAS_TORCH:
            self.skipTest("torch installed")
        self.assertIn("autoencoder", self.result["skipped"])


if __name__ == "__main__":
    unittest.main()
