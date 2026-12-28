"""Summarize raw watch waveform sessions from a Personal Vitals Lab export.

This is personal research. It is not a medical device.
"""

from __future__ import annotations

import argparse
import json
import tempfile
import zipfile
from pathlib import Path

import pandas as pd


def resolve_input(path: Path) -> Path:
    if path.suffix.lower() == ".zip":
        destination = Path(tempfile.mkdtemp(prefix="vitals-raw-"))
        with zipfile.ZipFile(path) as archive:
            archive.extractall(destination)
        return destination
    return path


def find_raw_file(root: Path, name: str) -> Path | None:
    direct = root / "raw" / name
    if direct.exists():
        return direct
    matches = sorted(root.rglob(name))
    for match in matches:
        if match.parent.name == "raw":
            return match
    return matches[0] if matches else None


def load_sessions(root: Path) -> pd.DataFrame:
    path = find_raw_file(root, "sessions.csv")
    if path is None:
        return pd.DataFrame()
    return pd.read_csv(path)


def load_chunks(root: Path) -> pd.DataFrame:
    path = find_raw_file(root, "chunks.csv")
    if path is None:
        return pd.DataFrame()
    return pd.read_csv(path)


def load_samples(root: Path) -> pd.DataFrame:
    path = find_raw_file(root, "samples.csv")
    if path is None:
        return pd.DataFrame()
    frame = pd.read_csv(path)
    if not frame.empty and "timestamp" in frame.columns:
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
    return frame


def summarize(root: Path) -> dict:
    sessions = load_sessions(root)
    chunks = load_chunks(root)
    samples = load_samples(root)
    channels: dict[str, dict] = {}
    if not samples.empty and "channel" in samples.columns:
        for channel, group in samples.groupby("channel"):
            numeric = group["v0"].dropna() if "v0" in group.columns else pd.Series(dtype="float64")
            duration = None
            if "t_seconds" in group.columns and not group.empty:
                duration = float(group["t_seconds"].max() - group["t_seconds"].min())
            channels[str(channel)] = {
                "samples": int(len(group)),
                "sessions": int(group["session_id"].nunique()) if "session_id" in group.columns else 0,
                "duration_seconds": duration,
                "v0_mean": None if numeric.empty else float(numeric.mean()),
                "v0_std": None if numeric.empty else float(numeric.std(ddof=0)),
            }
    return {
        "session_count": int(len(sessions)),
        "chunk_count": int(len(chunks)),
        "sample_count": int(len(samples)),
        "channels": channels,
        "note": "Personal research summary. Not a medical device.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize raw waveform sessions from a Personal Vitals Lab export.")
    parser.add_argument("export", type=Path, help="Export directory or zip from the iPhone app")
    parser.add_argument("--json", action="store_true", help="Print the summary as JSON")
    args = parser.parse_args()
    summary = summarize(resolve_input(args.export))
    if args.json:
        print(json.dumps(summary, indent=2, sort_keys=True))
        return
    print(f"sessions: {summary['session_count']}")
    print(f"chunks: {summary['chunk_count']}")
    print(f"samples: {summary['sample_count']}")
    for channel, stats in sorted(summary["channels"].items()):
        print(f"{channel}: {stats['samples']} samples")
    print(summary["note"])


if __name__ == "__main__":
    main()
