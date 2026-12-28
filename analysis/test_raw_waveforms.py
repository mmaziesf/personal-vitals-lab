import tempfile
import unittest
from pathlib import Path

import pandas as pd

from raw_waveforms import load_samples, load_sessions, summarize


class RawWaveformTests(unittest.TestCase):
    def test_summarize_counts_sessions_and_channels(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            raw = root / "raw"
            raw.mkdir()
            pd.DataFrame(
                {
                    "session_id": ["s1"],
                    "started_at": ["2026-04-02T08:00:00.000Z"],
                    "sample_count": [3],
                    "chunk_count": [1],
                }
            ).to_csv(raw / "sessions.csv", index=False)
            pd.DataFrame(
                {
                    "chunk_id": ["c1"],
                    "session_id": ["s1"],
                    "channel": ["accelerometer"],
                    "sample_count": [3],
                }
            ).to_csv(raw / "chunks.csv", index=False)
            pd.DataFrame(
                {
                    "session_id": ["s1", "s1", "s1"],
                    "chunk_id": ["c1", "c1", "c1"],
                    "channel": ["accelerometer", "accelerometer", "heartRate"],
                    "timestamp": [
                        "2026-04-02T08:00:00.000Z",
                        "2026-04-02T08:00:00.010Z",
                        "2026-04-02T08:00:01.000Z",
                    ],
                    "t_seconds": [0.0, 0.01, 1.0],
                    "v0": [0.0, 0.2, 72.0],
                    "v1": [0.0, 0.1, None],
                    "v2": [1.0, 0.9, None],
                }
            ).to_csv(raw / "samples.csv", index=False)

            summary = summarize(root)
            self.assertEqual(summary["session_count"], 1)
            self.assertEqual(summary["chunk_count"], 1)
            self.assertEqual(summary["sample_count"], 3)
            self.assertEqual(summary["channels"]["accelerometer"]["samples"], 2)
            self.assertEqual(summary["channels"]["heartRate"]["samples"], 1)
            self.assertAlmostEqual(summary["channels"]["accelerometer"]["v0_mean"], 0.1)
            self.assertEqual(len(load_sessions(root)), 1)
            self.assertEqual(len(load_samples(root)), 3)

    def test_missing_raw_files_are_empty(self):
        with tempfile.TemporaryDirectory() as temporary:
            summary = summarize(Path(temporary))
            self.assertEqual(summary["session_count"], 0)
            self.assertEqual(summary["sample_count"], 0)
            self.assertEqual(summary["channels"], {})


if __name__ == "__main__":
    unittest.main()
