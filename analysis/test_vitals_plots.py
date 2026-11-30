import tempfile
import unittest
from pathlib import Path

import pandas as pd

from vitals_plots import load_daily, plot_export, rolling_baseline


class VitalsPlotTests(unittest.TestCase):
    def test_baseline_of_a_constant_series_is_that_constant(self):
        index = pd.date_range("2024-01-01", periods=40, freq="D", tz="UTC")
        daily = pd.Series(60.0, index=index)
        baseline = rolling_baseline(daily)
        self.assertTrue(pd.isna(baseline.iloc[5]))
        self.assertEqual(baseline.iloc[6], 60.0)
        self.assertEqual(baseline.iloc[-1], 60.0)

    def test_plot_reads_export_csvs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            samples = root / "samples"
            samples.mkdir()
            stamps = pd.date_range("2024-03-01", periods=21, freq="D", tz="UTC")
            for identifier, values in (
                ("HKQuantityTypeIdentifierRestingHeartRate", 55),
                ("HKQuantityTypeIdentifierHeartRateVariabilitySDNN", 42),
                ("HKQuantityTypeIdentifierOxygenSaturation", 97),
                ("HKQuantityTypeIdentifierRespiratoryRate", 14),
            ):
                frame = pd.DataFrame(
                    {
                        "start": [stamp.strftime("%Y-%m-%dT%H:%M:%S.000Z") for stamp in stamps],
                        "value": [values] * len(stamps),
                    }
                )
                frame.to_csv(samples / f"{identifier}.csv", index=False)
            output = root / "daily.png"
            plot_export(root, output, "UTC")
            self.assertGreater(output.stat().st_size, 1000)
            resting = load_daily(samples / "HKQuantityTypeIdentifierRestingHeartRate.csv", "UTC")
            self.assertEqual(len(resting), 21)
            self.assertEqual(float(resting.iloc[0]), 55.0)


if __name__ == "__main__":
    unittest.main()
