"""Synthetic tests for the data-integrity stage (no personal data)."""

import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analysis.anomaly import integrity as I  # noqa: E402

HK = "HKQuantityTypeIdentifier"


def frame(rows):
    df = pd.DataFrame(rows, columns=["hk_uuid", "start", "end", "value", "unit", "source_name", "device_model"])
    df["start"] = pd.to_datetime(df["start"], utc=True)
    df["end"] = pd.to_datetime(df["end"], utc=True)
    return df


def hr_rows(n=100, bad=0, unit="count/min"):
    t0 = pd.Timestamp("2026-01-01T08:00Z")
    rows = [(f"u{i}", t0 + pd.Timedelta(minutes=i), t0 + pd.Timedelta(minutes=i), 60 + i % 10, unit, "Watch", "Watch7,1")
            for i in range(n)]
    for k in range(bad):
        rows[k] = (rows[k][0], rows[k][1], rows[k][2], 300, unit, "Watch", "Watch7,1")
    return rows


class FileChecks(unittest.TestCase):
    def test_sha_and_zip(self):
        with tempfile.TemporaryDirectory() as d:
            z = Path(d) / "x.zip"
            with zipfile.ZipFile(z, "w") as f:
                f.writestr("samples/a.csv", "hk_uuid,start\n1,2026-01-01\n" * 200)
            r = I.Integrity()
            I.check_file(z, r)
            self.assertTrue(r.file["zip_ok"])
            self.assertEqual(len(r.file["sha256"]), 64)
            r2 = I.Integrity()
            I.check_file(z, r2, expected_sha="0" * 64)
            self.assertEqual(r2.status, "fail")
            raw = bytearray(z.read_bytes())
            i = raw.find(b"hk_uuid")
            raw[i:i + 4] = b"XXXX"          # corrupt a member: CRC must fail
            z.write_bytes(bytes(raw))
            r3 = I.Integrity()
            I.check_file(z, r3)
            self.assertEqual(r3.status, "fail")

    def test_failed_integrity_stops_run(self):
        with tempfile.TemporaryDirectory() as d:
            z = Path(d) / "bad.zip"
            z.write_bytes(b"not a zip")
            res, ex, daily = I.run_integrity(z)
            self.assertEqual(res.status, "fail")
            self.assertIsNone(ex)
            with self.assertRaises(I.IntegrityError):
                I.require(res)
            from analysis.anomaly.__main__ import main
            self.assertEqual(main(["integrity", "--export", str(z), "--out-root", d]), 3)


class SampleChecks(unittest.TestCase):
    def test_types_and_core_missing(self):
        r = I.Integrity()
        I.check_types({HK + "HeartRate": frame(hr_rows())}, r)
        self.assertEqual(r.types[HK + "HeartRate"]["rows"], 100)
        self.assertEqual(r.types[HK + "HeartRate"]["days_with_data"], 1)
        self.assertEqual(r.status, "fail")          # other core types missing
        self.assertTrue(any("StepCount" in f for f in r.failures))

    def test_out_of_range_dropped_not_clamped(self):
        r = I.Integrity()
        fr = frame(hr_rows(200, bad=2))
        out = I.check_ranges({HK + "HeartRate": fr}, r)
        rng = r.ranges[HK + "HeartRate"]
        self.assertEqual((rng["above"], rng["dropped"]), (2, 2))
        self.assertEqual(len(out[HK + "HeartRate"]), 198)
        self.assertFalse((out[HK + "HeartRate"]["value"] == 230).any())     # nothing clamped to the bound
        self.assertEqual(sorted(r.dropped_uuids[HK + "HeartRate"]), ["u0", "u1"])
        self.assertEqual(r.status, "warn")

    def test_too_many_out_of_range_or_wrong_unit_fails(self):
        r = I.Integrity()
        I.check_ranges({HK + "HeartRate": frame(hr_rows(100, bad=10))}, r)
        self.assertEqual(r.status, "fail")
        r2 = I.Integrity()
        I.check_ranges({HK + "HeartRate": frame(hr_rows(100, unit="Hz"))}, r2)
        self.assertEqual(r2.status, "fail")

    def test_spo2_fraction(self):
        t0 = pd.Timestamp("2026-01-01T08:00Z")
        rows = [(f"s{i}", t0, t0, v, "%", "Watch", "Watch7,1") for i, v in enumerate([0.97, 0.95, 0.5, 0.99])]
        r = I.Integrity()
        I.check_ranges({HK + "OxygenSaturation": frame(rows)}, r)
        x = r.ranges[HK + "OxygenSaturation"]
        self.assertEqual((x["scale"], x["below"]), (100.0, 1))

    def test_duplicates_across_sources(self):
        t0 = pd.Timestamp("2026-01-01T08:00Z")
        rows = [("a", t0, t0, 60, "count/min", "Watch", "Watch7,1"), ("b", t0, t0, 60, "count/min", "iPhone", "iPhone16,1"),
                ("c", t0 + pd.Timedelta(minutes=1), t0, 61, "count/min", "Watch", "Watch7,1")]
        r = I.Integrity()
        I.check_duplicates({HK + "HeartRate": frame(rows)}, r)
        d = r.duplicates[HK + "HeartRate"]
        self.assertEqual(d["cross_source"], 1)
        self.assertIn("Watch | Watch7,1 + iPhone | iPhone16,1", list(d["pairs"])[0].replace("iPhone | iPhone16,1 + Watch | Watch7,1", "Watch | Watch7,1 + iPhone | iPhone16,1"))
        self.assertEqual(r.sources[HK + "HeartRate"]["Watch | Watch7,1"], 2)
        r2 = I.Integrity()
        I.check_duplicates({HK + "HeartRate": frame(rows + [rows[0]])}, r2)
        self.assertEqual(r2.status, "fail")       # repeated hk_uuid


class TimeChecks(unittest.TestCase):
    def sleep(self, ends):
        rows = [(f"z{i}", pd.Timestamp(e) - pd.Timedelta(hours=7), pd.Timestamp(e), 3, None, "Watch", "Watch7,1")
                for i, e in enumerate(ends)]
        return frame(rows)

    def test_dst_listed_and_toronto_labels(self):
        ends = [f"2026-03-{d:02d}T14:00Z" for d in range(1, 20)]          # 06:00/07:00 Pacific mornings
        ends += ["2026-06-11T10:00Z", "2026-06-12T05:30Z"]                  # Toronto: 06:00 local; 01:30 local nap
        tr = pd.DataFrame({"departure": pd.to_datetime(["2026-06-10"]), "return": pd.to_datetime(["2026-06-13"]),
                           "destination": ["Toronto"], "tz_shift_h": [3]})
        r = I.Integrity()
        I.check_timezones({"HKCategoryTypeIdentifierSleepAnalysis": self.sleep(ends)}, r, tr)
        tz = r.timezone
        self.assertIn("2026-03-08", tz["dst_transitions"])
        self.assertEqual(tz["dst_night_rows"]["2026-03-08"], 1)          # the DST night keeps one label
        self.assertEqual(tz["trips_checked"], 1)
        self.assertEqual(tz["trip_label_mismatches"], 1)                  # 01:30 Toronto = 22:30 Pacific, day before
        self.assertEqual(r.status, "warn")

    def test_gaps(self):
        idx = pd.date_range("2026-01-01", periods=30, freq="D")
        s = pd.Series(1.0, index=idx)
        s.iloc[10:14] = np.nan
        s.iloc[20] = np.nan
        r = I.Integrity()
        I.check_gaps(pd.DataFrame({"resting_hr": s}), r)
        g = r.gaps["resting_hr"]
        self.assertEqual((g["gaps_3plus"], g["longest_gap"], g["missing_days"]), (1, 4, 5))

    def test_line(self):
        r = I.Integrity()
        self.assertTrue(r.line().startswith("Integrity pass"))
        r.fail("x")
        self.assertTrue(r.line().startswith("Integrity FAIL"))


if __name__ == "__main__":
    unittest.main()
