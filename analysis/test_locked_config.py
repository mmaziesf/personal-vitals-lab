"""The locked alerter configuration (ML Ideas R&D sign-off, 2026-12-30)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analysis.anomaly import locked_config as lc  # noqa: E402
from analysis.anomaly import pipeline_v4, pipeline_v5  # noqa: E402
from analysis.evidence import app_report  # noqa: E402


class LockedConfig(unittest.TestCase):
    def test_locked_values(self):
        s = lc.LOCKED_SHAPE
        self.assertEqual((s.candidate, s.entry_pct, s.exit_sd, s.max_len), ("kofn_k2", 91.0, 0.5, 10))
        self.assertEqual((s.win_days, s.fast_pct, s.fast_ch_pct), (0, 0.0, 0.0))
        self.assertEqual(lc.BASELINE_WINDOW, 30)
        self.assertEqual(lc.WATCH_PCT, 70.0)
        self.assertTrue(lc.WATCH_INTERNAL_ONLY)
        self.assertEqual(lc.IFOREST_ROLE, "severity_tag")
        self.assertEqual(lc.PUSH_ALERT_TIERS, ("alert",))
        for c in ("dipping", "hrv_mesor", "sri", "ra", "steps"):
            self.assertIn(c, lc.TREND_ONLY_CHANNELS)

    def test_pipelines_use_locked_defaults(self):
        self.assertIs(pipeline_v4.OP, lc.LOCKED_SHAPE)
        self.assertIs(pipeline_v5.BASE, lc.LOCKED_SHAPE)
        self.assertEqual(pipeline_v4.BASELINE_WINDOW, 30)
        self.assertEqual(pipeline_v5.BASELINE_WINDOW, 30)
        for name, cs in pipeline_v4.CHANNEL_SETS.items():
            if name != "base":
                self.assertTrue(set(cs) <= set(lc.TREND_ONLY_CHANNELS) | {"midsleep"}, name)

    def test_trend_only_channels_not_in_base_alerter(self):
        from analysis.anomaly.scoring import SCORED
        self.assertFalse(set(SCORED) & set(lc.TREND_ONLY_CHANNELS))

    def test_app_report_carries_limits(self):
        self.assertIn("not a diagnosis", app_report.DISCLAIMER.lower())
        for line in lc.KNOWN_LIMITS:
            self.assertIn(line, app_report.DISCLAIMER + " " + " ".join(app_report.KNOWN_LIMITS))


if __name__ == "__main__":
    unittest.main()
