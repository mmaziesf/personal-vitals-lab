"""Synthetic Personal Vitals Lab export generator (no real health data).

A year of plausible daily signals with injected "illness" episodes: resting HR +5-8 bpm,
HRV down, wrist temperature up, respiratory rate up, for 3-7 days, starting 1-3 days
before a logged event. Also adds gaps, a not-worn stretch and confounder events.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

TZ = "America/Los_Angeles"


def _utc(ts: pd.Timestamp) -> str:
    return ts.tz_localize(TZ, nonexistent="shift_forward", ambiguous=True).tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")


def generate(days: int = 365, seed: int = 7, start: str = "2025-01-01", episodes: int = 3) -> dict:
    rng = np.random.default_rng(seed)
    dates = pd.date_range(start, periods=days, freq="D")
    t = np.arange(days)
    weekly = np.sin(2 * np.pi * t / 7)
    base = {
        "rhr": 58 + 1.0 * weekly + rng.normal(0, 1.2, days),
        "night_hr": 55 + 1.0 * weekly + rng.normal(0, 1.3, days),
        "hrv": 55 - 2.0 * weekly + rng.normal(0, 5, days),
        "resp": 14.5 + rng.normal(0, 0.4, days),
        "temp": 35.8 + rng.normal(0, 0.12, days),
        "spo2": np.clip(97 + rng.normal(0, 0.6, days), 90, 100),
        "steps": np.clip(8000 + 1500 * weekly + rng.normal(0, 1500, days), 500, None),
        "sleep": np.clip(7.3 + rng.normal(0, 0.6, days), 3, 10),
    }
    # Episodes placed after a 90-day burn-in, spaced apart.
    candidates = np.linspace(110, days - 25, episodes).astype(int)
    truth = []
    events = []
    for k, c in enumerate(candidates):
        onset_before = int(rng.integers(1, 4))
        length = int(rng.integers(3, 8))
        event_day = int(c)
        s = event_day - onset_before
        e = min(days, s + length)
        amp = rng.uniform(5, 8)
        shape = np.zeros(days)
        shape[s:e] = np.linspace(1.0, 0.6, e - s)
        base["rhr"] += amp * shape
        base["night_hr"] += (amp + 1) * shape
        base["hrv"] -= rng.uniform(10, 16) * shape
        base["temp"] += rng.uniform(0.3, 0.6) * shape
        base["resp"] += rng.uniform(1.0, 2.0) * shape
        base["spo2"] -= 0.5 * shape
        base["steps"] *= 1 - 0.25 * shape
        truth.append({"signal_start": dates[s], "event": dates[event_day], "signal_end": dates[e - 1]})
        events.append((dates[event_day], "illness", "felt sick" if k % 2 else "cold symptoms"))
    # Confounders: alcohol nights raise next-day RHR a bit.
    conf_days = [int(x) for x in rng.choice(np.arange(70, days - 5), size=4, replace=False)]
    for d in conf_days:
        if any(abs(d - (tr["event"] - dates[0]).days) < 10 for tr in truth):
            continue
        base["rhr"][d + 1] += 3.0
        base["night_hr"][d + 1] += 3.5
        events.append((dates[d], "note", "alcohol evening"))
    not_worn = set(range(200, 206)) if days > 220 else set()
    return {"dates": dates, "signals": base, "truth": truth, "events": events, "not_worn": not_worn, "rng": rng}


def write_export(folder: Path, days: int = 365, seed: int = 7, zipped: bool = False) -> dict:
    g = generate(days=days, seed=seed)
    rng = g["rng"]
    folder = Path(folder)
    root = folder / "PersonalVitalsExport-synthetic"
    for sub in ("samples", "series", "raw"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    dates, sig = g["dates"], g["signals"]
    rows: dict[str, list] = {}

    def add(ident, start, end, value, text=""):
        rows.setdefault(ident, []).append((start, end, value, text))

    sleep_rows = []
    series_rows, beat_rows = [], []
    for i, d in enumerate(dates):
        if i in g["not_worn"]:
            continue
        add("HKQuantityTypeIdentifierRestingHeartRate", d + pd.Timedelta(hours=9), d + pd.Timedelta(hours=9), round(sig["rhr"][i], 1))
        bed = d - pd.Timedelta(hours=1) + pd.Timedelta(minutes=int(rng.integers(-30, 30)))  # 23:00 previous day
        wake = bed + pd.Timedelta(hours=float(sig["sleep"][i]) + 0.4)
        sleep_rows.append((bed, wake, 0, "inBed"))
        sleep_rows.append((bed + pd.Timedelta(minutes=15), wake - pd.Timedelta(minutes=5), 3, "asleepCore"))
        for h in range(8):
            ts = bed + pd.Timedelta(minutes=30 + 50 * h)
            add("HKQuantityTypeIdentifierHeartRate", ts, ts, round(sig["night_hr"][i] + rng.normal(0, 2), 1))
            if h % 2 == 0:
                add("HKQuantityTypeIdentifierHeartRateVariabilitySDNN", ts, ts, round(max(5, sig["hrv"][i] + rng.normal(0, 4)), 1))
                add("HKQuantityTypeIdentifierRespiratoryRate", ts, ts, round(sig["resp"][i] + rng.normal(0, 0.3), 2))
                add("HKQuantityTypeIdentifierOxygenSaturation", ts, ts, round(float(np.clip(sig["spo2"][i] + rng.normal(0, 0.5), 85, 100)), 1))
        for h in (10, 13, 16, 19):
            ts = d + pd.Timedelta(hours=h)
            add("HKQuantityTypeIdentifierHeartRate", ts, ts, round(sig["rhr"][i] + 20 + rng.normal(0, 5), 1))
        add("HKQuantityTypeIdentifierAppleSleepingWristTemperature", wake, wake, round(sig["temp"][i], 3))
        for h in range(8, 22, 2):
            ts = d + pd.Timedelta(hours=h)
            add("HKQuantityTypeIdentifierStepCount", ts, ts + pd.Timedelta(hours=2), int(sig["steps"][i] / 7))
        if i % 3 == 0:  # heartbeat series on some nights
            uuid = f"HB-{i}"
            ts = bed + pd.Timedelta(hours=2)
            series_rows.append((uuid, ts, ts + pd.Timedelta(minutes=1)))
            rr_mean = 60.0 / sig["night_hr"][i]
            sd = max(0.01, sig["hrv"][i] / 1000.0 * 0.8)
            tt = 0.0
            for b in range(40):
                rr = float(np.clip(rng.normal(rr_mean, sd), 0.35, 1.8))
                tt += rr
                beat_rows.append((uuid, round(tt, 3), "false", round(rr, 4)))

    header = "hk_uuid,type_identifier,start,end,value,value_text,unit,source_name,source_bundle_id,device_name,device_manufacturer,device_model,device_hardware_version,device_software_version,metadata_json"
    for ident, items in rows.items():
        lines = [header]
        for n, (s, e, v, text) in enumerate(items):
            lines.append(f"{ident}-{n},{ident},{_utc(s)},{_utc(e)},{v},{text},,Synthetic,,Watch,,,,,")
        (root / "samples" / f"{ident}.csv").write_text("\n".join(lines) + "\n")
    lines = [header]
    for n, (s, e, v, text) in enumerate(sleep_rows):
        lines.append(f"sleep-{n},HKCategoryTypeIdentifierSleepAnalysis,{_utc(s)},{_utc(e)},{v},{text},,Synthetic,,Watch,,,,,")
    (root / "samples" / "HKCategoryTypeIdentifierSleepAnalysis.csv").write_text("\n".join(lines) + "\n")

    lines = ["hk_uuid,start,end,source_name,source_bundle_id,device_name,device_manufacturer,device_model,device_hardware_version,device_software_version,metadata_json"]
    lines += [f"{u},{_utc(s)},{_utc(e)},Synthetic,,,,,,," for u, s, e in series_rows]
    (root / "series" / "heartbeat_series.csv").write_text("\n".join(lines) + "\n")
    lines = ["series_hk_uuid,time_since_start,preceded_by_gap,rr_interval_seconds"]
    lines += [f"{u},{t},{gap},{rr}" for u, t, gap, rr in beat_rows]
    (root / "series" / "heartbeat_beats.csv").write_text("\n".join(lines) + "\n")

    lines = ["client_uuid,kind,title,notes,severity,started_at,ended_at,created_at,updated_at"]
    for n, (d, kind, title) in enumerate(sorted(g["events"], key=lambda x: x[0])):
        ts = _utc(d + pd.Timedelta(hours=18))
        lines.append(f"ev-{n},{kind},{title},,2,{ts},,{ts},{ts}")
    (root / "user_events.csv").write_text("\n".join(lines) + "\n")
    (root / "daily_features.csv").write_text("day,feature_name,value,unit,computed_at\n")
    (root / "manifest.json").write_text(json.dumps({"app": "PersonalVitalsLab", "timestampTimeZone": "UTC", "files": []}))

    result = {"root": root, "truth": g["truth"], "events": g["events"]}
    if zipped:
        zip_path = folder / "synthetic_export.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            for p in root.rglob("*"):
                if p.is_file():
                    zf.write(p, p.relative_to(folder))
        result["zip"] = zip_path
    return result
