"""Data-integrity stage. Runs before any scoring; a FAIL stops the run.

Checks (aggregates only go to stdout; details stay in the output folder on the Jetson):
  1. file: sha256 of the export and a full zip CRC read (zipfile.testzip)
  2. coverage: rows, first/last day and days-with-data per HealthKit type; core types present
  3. units and ranges: expected unit per type; out-of-range values are counted and DROPPED with their
     hk_uuid listed (never clamped); too many out-of-range values or a wrong unit fails the run
  4. duplicates: same type, start, end and value from more than one source (e.g. Watch and iPhone),
     with the source and device model recorded; repeated hk_uuid fails the run
  5. time zones: night labels use America/Los_Angeles; DST transitions in range are listed, and nights
     during trips (e.g. Toronto) are checked for a label that differs from the local-time label
  6. gaps: per daily signal, gaps of 3+ missing days (count, longest, total)

Personal research only; not a medical device.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

INTEGRITY_VERSION = 1
HK = "HKQuantityTypeIdentifier"
# type -> (accepted units, low, high, scale applied before the range check)
RANGES = {
    HK + "HeartRate": ({"count/min"}, 25, 230, 1.0),
    HK + "RestingHeartRate": ({"count/min"}, 25, 150, 1.0),
    HK + "WalkingHeartRateAverage": ({"count/min"}, 25, 230, 1.0),
    HK + "HeartRateVariabilitySDNN": ({"ms"}, 1, 400, 1.0),
    HK + "RespiratoryRate": ({"count/min"}, 4, 60, 1.0),
    HK + "AppleSleepingWristTemperature": ({"degC"}, 25, 42, 1.0),
    HK + "OxygenSaturation": ({"%"}, 70, 100, None),   # None: fraction (0-1) or percent, detected
    HK + "StepCount": ({"count"}, 0, 60000, 1.0),
}
CORE_TYPES = [HK + "HeartRate", HK + "RestingHeartRate", HK + "HeartRateVariabilitySDNN", HK + "RespiratoryRate",
              HK + "AppleSleepingWristTemperature", HK + "OxygenSaturation", HK + "StepCount",
              "HKCategoryTypeIdentifierSleepAnalysis"]
MAX_OUT_OF_RANGE_SHARE = 0.02    # more than 2% out of range in a type fails the run
GAP_DAYS = 3
NIGHT_TZ = "America/Los_Angeles"
ASLEEP = {1, 3, 4, 5}


@dataclass
class Integrity:
    status: str = "pass"                       # pass | warn | fail
    failures: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    file: dict = field(default_factory=dict)
    types: dict = field(default_factory=dict)
    ranges: dict = field(default_factory=dict)
    duplicates: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)
    timezone: dict = field(default_factory=dict)
    gaps: dict = field(default_factory=dict)
    dropped_uuids: dict = field(default_factory=dict)

    def fail(self, msg: str):
        self.failures.append(msg)
        self.status = "fail"

    def warn(self, msg: str):
        self.warnings.append(msg)
        if self.status == "pass":
            self.status = "warn"

    def line(self) -> str:
        if self.status == "fail":
            return "Integrity FAIL: " + "; ".join(self.failures[:3])
        dropped = sum(v.get("dropped", 0) for v in self.ranges.values())
        dups = sum(v.get("cross_source", 0) for v in self.duplicates.values())
        word = "pass" if self.status == "pass" else "warn"
        return (f"Integrity {word}: {len(self.types)} types, {dropped} out-of-range values dropped, "
                f"{dups} cross-source duplicates, {len(self.warnings)} warnings")

    def to_dict(self, details: bool = True) -> dict:
        d = {"version": INTEGRITY_VERSION, "status": self.status, "line": self.line(), "failures": self.failures,
             "warnings": self.warnings, "file": self.file, "types": self.types, "ranges": self.ranges,
             "duplicates": self.duplicates, "sources": self.sources, "timezone": self.timezone, "gaps": self.gaps}
        if details:
            d["dropped_uuids"] = self.dropped_uuids
        return d


def sha256_file(path: Path) -> str:
    path = Path(path)
    h = hashlib.sha256()
    if path.is_dir():
        for p in sorted(path.rglob("*")):
            if p.is_file():
                h.update(str(p.relative_to(path)).encode())
                h.update(p.read_bytes())
        return h.hexdigest()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_file(path: Path, res: Integrity, expected_sha: str | None = None):
    path = Path(path)
    if not path.exists():
        res.fail("export not found")
        return
    sha = sha256_file(path)
    res.file = {"sha256": sha, "bytes": path.stat().st_size if path.is_file() else None, "zip_ok": None}
    if expected_sha and expected_sha != sha:
        res.fail("export sha256 differs from the expected hash")
    if path.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(path) as z:
                bad = z.testzip()
                res.file["zip_entries"] = len(z.namelist())
            res.file["zip_ok"] = bad is None
            if bad is not None:
                res.fail("zip CRC error in one member")
        except zipfile.BadZipFile:
            res.file["zip_ok"] = False
            res.fail("zip unreadable")


def _days(frame: pd.DataFrame) -> pd.Series:
    return frame["start"].dt.tz_convert(NIGHT_TZ).dt.tz_localize(None).dt.normalize()


def check_types(samples: dict, res: Integrity):
    for name, fr in sorted(samples.items()):
        if fr is None or fr.empty or "start" not in fr.columns:
            res.types[name] = {"rows": 0}
            continue
        ok = fr["start"].notna()
        d = _days(fr[ok])
        res.types[name] = {"rows": int(len(fr)), "bad_timestamps": int((~ok).sum()),
                           "first": str(d.min().date()) if len(d) else None,
                           "last": str(d.max().date()) if len(d) else None,
                           "days_with_data": int(d.nunique())}
        if (~ok).sum():
            res.warn(f"{name}: {int((~ok).sum())} rows with unreadable timestamps")
    for t in CORE_TYPES:
        if res.types.get(t, {}).get("rows", 0) == 0:
            res.fail(f"core type missing: {t}")


def check_ranges(samples: dict, res: Integrity) -> dict:
    """Return cleaned frames: out-of-range rows dropped (listed by hk_uuid), never clamped."""
    cleaned = dict(samples)
    for name, (units, lo, hi, scale) in RANGES.items():
        fr = samples.get(name)
        if fr is None or fr.empty or "value" not in fr.columns:
            continue
        v = pd.to_numeric(fr["value"], errors="coerce")
        unit_vals = set(fr["unit"].dropna().astype(str)) if "unit" in fr.columns else set()
        wrong_unit = sorted(unit_vals - units)
        if wrong_unit:
            res.fail(f"{name}: unexpected unit(s) {wrong_unit}")
        if scale is None:   # SpO2 may be stored as a fraction
            scale = 100.0 if v.dropna().median() <= 1.0 else 1.0
        x = v * scale
        out = (x < lo) | (x > hi)
        nonnum = v.isna() & fr["value"].notna()
        n = int(v.notna().sum())
        share = float(out.sum()) / n if n else 0.0
        res.ranges[name] = {"checked": n, "low": lo, "high": hi, "below": int((x < lo).sum()),
                            "above": int((x > hi).sum()), "non_numeric": int(nonnum.sum()),
                            "dropped": int(out.sum() + nonnum.sum()), "share": round(share, 5),
                            "scale": scale}
        if share > MAX_OUT_OF_RANGE_SHARE:
            res.fail(f"{name}: {share:.1%} values out of range [{lo}, {hi}]")
        elif out.sum() or nonnum.sum():
            res.warn(f"{name}: {int(out.sum() + nonnum.sum())} values out of range or unreadable, dropped")
        drop = out | nonnum
        if drop.any():
            if "hk_uuid" in fr.columns:
                res.dropped_uuids[name] = fr.loc[drop, "hk_uuid"].astype(str).tolist()
            cleaned[name] = fr.loc[~drop].copy()
    return cleaned


def _src(fr: pd.DataFrame) -> pd.Series:
    parts = [fr[c].fillna("").astype(str) for c in ("source_name", "device_model") if c in fr.columns]
    if not parts:
        return pd.Series("unknown", index=fr.index)
    s = parts[0]
    for p in parts[1:]:
        s = s + " | " + p
    return s.replace("", "unknown")


def check_duplicates(samples: dict, res: Integrity):
    for name, fr in samples.items():
        if fr is None or fr.empty or "start" not in fr.columns:
            continue
        src = _src(fr)
        res.sources[name] = {k: int(v) for k, v in src.value_counts().head(6).items()}
        if "hk_uuid" in fr.columns:
            rep = int(fr["hk_uuid"].dropna().duplicated().sum())
            if rep:
                res.fail(f"{name}: {rep} repeated hk_uuid rows")
        keys = [c for c in ("start", "end", "value") if c in fr.columns]
        k = fr[keys].astype(str).agg("|".join, axis=1)
        g = pd.DataFrame({"k": k, "src": src})
        nsrc = g.groupby("k")["src"].nunique()
        multi = nsrc[nsrc > 1]
        same = int(g.duplicated(["k", "src"]).sum())
        pairs = {}
        if len(multi):
            sub = g[g["k"].isin(multi.index)]
            for _, grp in sub.groupby("k"):
                key = " + ".join(sorted(set(grp["src"])))
                pairs[key] = pairs.get(key, 0) + 1
        res.duplicates[name] = {"cross_source": int(len(multi)), "same_source": same,
                                "pairs": dict(sorted(pairs.items(), key=lambda kv: -kv[1])[:4])}
        if len(multi):
            res.warn(f"{name}: {len(multi)} identical samples from more than one source")


def night_label(ts: pd.Series, tz: str) -> pd.Series:
    """Morning date of the night in tz (a night ending on morning D belongs to day D)."""
    return ts.dt.tz_convert(tz).dt.tz_localize(None).dt.normalize()


def check_timezones(samples: dict, res: Integrity, travel: pd.DataFrame | None = None):
    sl = samples.get("HKCategoryTypeIdentifierSleepAnalysis")
    info = {"night_tz": NIGHT_TZ, "dst_transitions": [], "trip_nights": 0, "trip_label_mismatches": 0,
            "trips_checked": 0}
    if sl is None or sl.empty or "end" not in sl.columns:
        res.timezone = info
        return
    v = pd.to_numeric(sl.get("value"), errors="coerce")
    asleep = sl[v.isin(ASLEEP) & sl["end"].notna()]
    if asleep.empty:
        res.timezone = info
        return
    lo, hi = asleep["end"].min(), asleep["end"].max()
    days = pd.date_range(lo.tz_convert(NIGHT_TZ).normalize(), hi.tz_convert(NIGHT_TZ).normalize(), freq="D")
    # offset at local noon: the night ending on the morning of the switch gets the transition label
    off = pd.Series([(d + pd.Timedelta(hours=12)).utcoffset().total_seconds() for d in days], index=days)
    info["dst_transitions"] = [str(d.date()) for d in off.index[off.diff().fillna(0) != 0]]
    # Each DST night must still get exactly one label (no night dropped or doubled).
    lab = night_label(asleep["end"], NIGHT_TZ)
    for d in info["dst_transitions"]:
        n = int((lab == pd.Timestamp(d)).sum())
        info.setdefault("dst_night_rows", {})[d] = n
    if travel is not None and len(travel):
        mism, nights = 0, 0
        for _, t in travel.iterrows():
            shift = float(t.get("tz_shift_h", 0) or 0)
            dest = str(t.get("destination", ""))
            tz = "America/Toronto" if "toronto" in dest.lower() or shift == 3 else None
            if tz is None:
                continue
            info["trips_checked"] += 1
            a, b = pd.Timestamp(t["departure"]).tz_localize(NIGHT_TZ), pd.Timestamp(t["return"]).tz_localize(NIGHT_TZ) + pd.Timedelta(days=1)
            m = (asleep["end"] >= a) & (asleep["end"] < b)
            if m.any():
                # Group segments into sleep periods (a new period after a 3 h gap) and label each period by
                # its final wake time, as the feature builder does; fragments inside one night are not nights.
                seg = asleep.loc[m].sort_values("start")
                new = seg["start"].diff().isna() | ((seg["start"] - seg["end"].cummax().shift()) > pd.Timedelta(hours=3))
                period_end = seg.groupby(new.cumsum())["end"].max()
                pac = night_label(period_end, NIGHT_TZ)
                loc = night_label(period_end, tz)
                nights += int(len(period_end))
                mism += int((pac.values != loc.values).sum())
        info["trip_nights"], info["trip_label_mismatches"] = nights, mism
        if mism:
            res.warn(f"{mism} trip nights get a different night label in Pacific vs local time (flagged as travel)")
    res.timezone = info


def check_gaps(daily: pd.DataFrame, res: Integrity, signals: list[str] | None = None):
    cols = signals or list(daily.columns)
    for c in cols:
        if c not in daily.columns:
            continue
        s = daily[c]
        if not s.notna().any():
            res.gaps[c] = {"observed_days": 0}
            continue
        s = s.loc[s.first_valid_index():s.last_valid_index()]
        miss = s.isna().to_numpy()
        runs, cur = [], 0
        for m in miss:
            if m:
                cur += 1
            else:
                if cur:
                    runs.append(cur)
                cur = 0
        if cur:
            runs.append(cur)
        long = [r for r in runs if r >= GAP_DAYS]
        res.gaps[c] = {"observed_days": int((~miss).sum()), "span_days": int(len(s)),
                       "gaps_3plus": len(long), "longest_gap": int(max(runs) if runs else 0),
                       "missing_days": int(miss.sum())}


def run_integrity(export_path: Path, travel_csv: Path | None = None, expected_sha: str | None = None,
                  daily_signals: list[str] | None = None, tz: str = NIGHT_TZ):
    """Returns (Integrity, cleaned Export, daily features) -- the Export has out-of-range rows dropped."""
    from .features import build_features
    from .loader import load_export

    res = Integrity()
    check_file(Path(export_path), res, expected_sha)
    if res.status == "fail":
        return res, None, None
    ex = load_export(Path(export_path))
    check_types(ex.samples, res)
    ex.samples = check_ranges(ex.samples, res)
    check_duplicates(ex.samples, res)
    travel = None
    if travel_csv and Path(travel_csv).exists():
        from .confounders import load_travel
        travel = load_travel(Path(travel_csv))
    check_timezones(ex.samples, res, travel)
    daily = build_features(ex, tz) if res.status != "fail" else None
    if daily is not None:
        check_gaps(daily, res, daily_signals)
    return res, ex, daily


class IntegrityError(RuntimeError):
    pass


def require(res: Integrity):
    if res.status == "fail":
        raise IntegrityError(res.line())


def write_integrity(res: Integrity, out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / "integrity.json"
    p.write_text(json.dumps(res.to_dict(), indent=1, default=str))
    return p
