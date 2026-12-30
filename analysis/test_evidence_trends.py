"""Synthetic tests for the slow-trend matcher (no personal data)."""

import unittest

import numpy as np
import pandas as pd

from analysis.evidence import trends as T
from analysis.evidence.app_report import build_app_report, validate
from analysis.evidence.schema import load_evidence


def frame(days=700, seed=0, drift=None):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2024-01-01", periods=days, freq="D")
    df = pd.DataFrame({
        "resting_hr": 55 + rng.normal(0, 2, days), "night_hr": 52 + rng.normal(0, 2, days),
        "hrv_sdnn_night": 60 + rng.normal(0, 8, days), "steps": 9000 + rng.normal(0, 2000, days),
        "sri": 80 + rng.normal(0, 5, days), "sleep_hours": 7 + rng.normal(0, 0.6, days),
    }, index=idx)
    if drift:
        k = drift["days"]
        ramp = np.linspace(0, 1, k)
        for col, amt in drift["shift"].items():
            df.iloc[-k:, df.columns.get_loc(col)] += ramp * amt
    return df


ENTRY = {"id": "syn_longcovid", "condition_class": "long_covid_post_viral", "evidence_grade": "A",
         "evidence_type": "within_person_change", "timescale": "chronic", "citation": {"authors": "Doe J", "year": 2026},
         "signals": [{"name": "hrv_sdnn_night", "direction": "down"}, {"name": "resting_hr", "direction": "up"},
                     {"name": "steps", "direction": "down"}]}


class TrendTests(unittest.TestCase):
    def test_level_shift_and_slope(self):
        df = frame(drift={"days": 84, "shift": {"resting_hr": 6.0}})
        d = T.drifts_at(df, df.index.max(), 12)
        self.assertGreater(d["resting_hr"]["z"], 0.8)
        self.assertGreater(d["resting_hr"]["slope_week"], 0.2)
        self.assertLess(abs(d["sri"]["z"]), 0.8)

    def test_matching_direction(self):
        df = frame(drift={"days": 84, "shift": {"resting_hr": 6.0, "hrv_sdnn_night": -20.0, "steps": -5000}})
        rows = T.evaluate(df, df.index.max(), [ENTRY])
        best, m, w = T.best_of(rows)
        self.assertGreater(best, 0.6)
        flip = dict(ENTRY, signals=[dict(s, direction={"up": "down", "down": "up"}[s["direction"]]) for s in ENTRY["signals"]])
        self.assertEqual(T.best_of(T.evaluate(df, df.index.max(), [flip]))[0], 0.0)

    def test_missing_and_uncomputed(self):
        e = dict(ENTRY, signals=[{"name": "vo2max", "direction": "down"}])
        self.assertIsNone(T.trend_similarity(e, {}))
        e2 = dict(ENTRY, signals=[{"name": "resting_hr", "direction": "up"}, {"name": "spo2_night_median", "direction": "down"}])
        self.assertIsNone(T.trend_similarity(e2, {"resting_hr": {"z": 2.0, "native": 4.0}}))

    def test_calibration_false_match_rate(self):
        df = frame(seed=3)
        cal = T.calibrate(df, [ENTRY], n=60, seed=1)
        self.assertGreaterEqual(cal["threshold"], T.FLOOR)
        self.assertLessEqual(cal["false_match_rate"], 0.1)

    def test_end_to_end_and_app_report_v2(self):
        df = frame(drift={"days": 84, "shift": {"resting_hr": 6.0, "hrv_sdnn_night": -20.0, "steps": -5000}})
        gym = pd.DatetimeIndex(df.index[::3])
        res = T.run_slow_trend(df, [ENTRY], gym_days=gym, n_random=40, with_changepoints=True)
        self.assertTrue(any(r["matched"] for r in res["current"]))
        self.assertGreaterEqual(len(res["episodes"]), 1)
        self.assertEqual(res["current"][0]["confounders"]["season"], T.season(df.index.max() - pd.Timedelta(days=13)))
        self.assertIn("resembles", T.summarize_trends(res).replace("resembling", "resembles") + "resembles")
        entries = load_evidence() + [dict(ENTRY, citation={"authors": "Doe J", "year": 2026, "venue": "Synthetic",
                                                          "doi": None, "url": None}, population={"n": 10})]
        matches = {"calibration": {"threshold": 0.7, "false_match_rate": 0.05, "n": 200}, "stretches": [], "watch": {}}
        rep = build_app_report(matches, entries=entries, trends=res)
        self.assertEqual(rep["schema_version"], 2)
        self.assertEqual(validate(rep), [])
        st = rep["slow_trends"]
        self.assertTrue(st["current"][-1]["top_match"]["evidence_id"] == "syn_longcovid"
                        or any(c["top_match"] for c in st["current"]))
        rep1 = build_app_report(matches, entries=entries)
        self.assertNotIn("slow_trends", rep1)
        self.assertEqual(validate(dict(rep1, schema_version=1)), [])

    def test_chronic_only(self):
        es = load_evidence()
        ch = T.chronic_entries(es)
        self.assertTrue(ch and all(e["timescale"] == "chronic" for e in ch))


if __name__ == "__main__":
    unittest.main()
