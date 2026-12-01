"""Plot daily resting heart rate, HRV, SpO2, and respiratory rate from a Phase 1 export.

Timestamps in the CSV are UTC. Pass --timezone to bucket days in local time.
The 28-day baseline is a trailing mean of the daily means, shown after 7 days.
This is personal research, not a medical device.
"""

from __future__ import annotations

import argparse
import tempfile
import zipfile
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

SERIES = (
    ("HKQuantityTypeIdentifierRestingHeartRate", "Resting heart rate", "count/min"),
    ("HKQuantityTypeIdentifierHeartRateVariabilitySDNN", "HRV SDNN", "ms"),
    ("HKQuantityTypeIdentifierOxygenSaturation", "Oxygen saturation", "%"),
    ("HKQuantityTypeIdentifierRespiratoryRate", "Respiratory rate", "count/min"),
)


def find_csv(root: Path, identifier: str) -> Path | None:
    matches = sorted(root.rglob(f"{identifier}.csv"))
    return matches[0] if matches else None


def load_daily(path: Path, timezone: str) -> pd.Series:
    frame = pd.read_csv(path)
    if frame.empty or "start" not in frame.columns or "value" not in frame.columns:
        return pd.Series(dtype="float64")
    frame = frame.dropna(subset=["value"]).copy()
    if frame.empty:
        return pd.Series(dtype="float64")
    stamps = pd.to_datetime(frame["start"], utc=True).dt.tz_convert(timezone)
    daily = frame.groupby(stamps.dt.floor("D"))["value"].mean().sort_index()
    daily.index = pd.DatetimeIndex(daily.index)
    return daily


def rolling_baseline(daily: pd.Series, window_days: int = 28, min_periods: int = 7) -> pd.Series:
    if daily.empty:
        return daily.copy()
    return daily.rolling(f"{window_days}D", min_periods=min_periods).mean()


def plot_export(root: Path, output: Path, timezone: str = "UTC") -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    figure, axes = plt.subplots(2, 2, figsize=(11, 7), constrained_layout=True)
    for axis, (identifier, title, unit) in zip(axes.ravel(), SERIES):
        axis.set_title(title)
        axis.set_ylabel(unit)
        path = find_csv(root, identifier)
        if path is None:
            axis.text(0.5, 0.5, "No file in this export", ha="center", va="center", transform=axis.transAxes)
            axis.set_xticks([])
            continue
        daily = load_daily(path, timezone)
        if daily.empty:
            axis.text(0.5, 0.5, "No numeric samples", ha="center", va="center", transform=axis.transAxes)
            continue
        baseline = rolling_baseline(daily)
        axis.plot(daily.index, daily.to_numpy(), marker="o", linestyle="none", markersize=3, label="Daily mean")
        axis.plot(baseline.index, baseline.to_numpy(), linewidth=2, label="28-day baseline")
        axis.legend(fontsize=8)
        axis.grid(True, alpha=0.3)
    figure.suptitle("Personal research — not a medical device")
    figure.savefig(output, dpi=120)
    plt.close(figure)
    return output


def resolve_input(path: Path) -> Path:
    if path.suffix.lower() == ".zip":
        destination = Path(tempfile.mkdtemp(prefix="vitals-export-"))
        with zipfile.ZipFile(path) as archive:
            archive.extractall(destination)
        return destination
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="Plot daily vitals from a Personal Vitals Lab export.")
    parser.add_argument("export", type=Path, help="Export directory or zip from the iPhone app")
    parser.add_argument("--output", type=Path, default=Path("analysis/output/daily_vitals.png"))
    parser.add_argument("--timezone", default="UTC", help="IANA timezone used to assign samples to a calendar day")
    args = parser.parse_args()
    root = resolve_input(args.export)
    written = plot_export(root, args.output, args.timezone)
    print(written)


if __name__ == "__main__":
    main()
