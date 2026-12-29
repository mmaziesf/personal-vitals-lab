"""Read a Personal Vitals Lab export (zip or directory).

Schemas come from Sources/VitalsCore/Exporter.swift and VitalsDatabase.swift:
- samples/<HKIdentifier>.csv: hk_uuid,type_identifier,start,end,value,value_text,unit,... (UTC)
- series/heartbeat_series.csv: hk_uuid,start,end,...
- series/heartbeat_beats.csv: series_hk_uuid,time_since_start,preceded_by_gap,rr_interval_seconds
- series/ecg_records.csv, series/ecg_voltages.csv
- user_events.csv: client_uuid,kind,title,notes,severity,started_at,ended_at,...
- daily_features.csv: day,feature_name,value,unit,computed_at
- raw/sessions.csv, raw/chunks.csv, raw/samples.csv
- manifest.json
"""

from __future__ import annotations

import json
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd


def resolve_export(path: Path) -> Path:
    """Return a directory holding the export; unzip into a temp dir if needed.

    Reuses analysis.vitals_plots.resolve_input when importable.
    """
    path = Path(path)
    try:
        from analysis.vitals_plots import resolve_input  # type: ignore
    except Exception:
        try:
            from vitals_plots import resolve_input  # type: ignore
        except Exception:
            resolve_input = None
    if resolve_input is not None:
        root = Path(resolve_input(path))
    elif path.suffix.lower() == ".zip":
        root = Path(tempfile.mkdtemp(prefix="vitals-export-"))
        with zipfile.ZipFile(path) as archive:
            archive.extractall(root)
    else:
        root = path
    # The zip may wrap everything in one PersonalVitalsExport-* folder.
    if not (root / "samples").exists() and not (root / "manifest.json").exists():
        for child in sorted(p for p in root.iterdir() if p.is_dir()):
            if (child / "samples").exists() or (child / "manifest.json").exists():
                return child
    return root


def _find(root: Path, relative: str) -> Path | None:
    direct = root / relative
    if direct.exists():
        return direct
    name = Path(relative).name
    parent = Path(relative).parent.name
    matches = sorted(root.rglob(name))
    if parent:
        matches = [m for m in matches if m.parent.name == parent] or matches
    return matches[0] if matches else None


def _read(path: Path | None) -> pd.DataFrame:
    if path is None:
        return pd.DataFrame()
    try:
        return pd.read_csv(path)
    except pd.errors.EmptyDataError:
        return pd.DataFrame()


@dataclass
class Export:
    root: Path
    samples: dict[str, pd.DataFrame] = field(default_factory=dict)
    heartbeat_series: pd.DataFrame = field(default_factory=pd.DataFrame)
    heartbeat_beats: pd.DataFrame = field(default_factory=pd.DataFrame)
    ecg_records: pd.DataFrame = field(default_factory=pd.DataFrame)
    events: pd.DataFrame = field(default_factory=pd.DataFrame)
    daily_features: pd.DataFrame = field(default_factory=pd.DataFrame)
    manifest: dict = field(default_factory=dict)

    def sample(self, identifier: str) -> pd.DataFrame:
        return self.samples.get(identifier, pd.DataFrame())


def load_export(path: Path) -> Export:
    root = resolve_export(Path(path))
    export = Export(root=root)
    sample_dirs = [p for p in [root / "samples"] if p.is_dir()] or [
        p for p in root.rglob("samples") if p.is_dir()
    ]
    for directory in sample_dirs:
        for csv in sorted(directory.glob("*.csv")):
            frame = _read(csv)
            if not frame.empty and "start" in frame.columns:
                frame["start"] = pd.to_datetime(frame["start"], utc=True, errors="coerce")
                if "end" in frame.columns:
                    frame["end"] = pd.to_datetime(frame["end"], utc=True, errors="coerce")
            export.samples[csv.stem] = frame
    export.heartbeat_series = _read(_find(root, "series/heartbeat_series.csv"))
    export.heartbeat_beats = _read(_find(root, "series/heartbeat_beats.csv"))
    export.ecg_records = _read(_find(root, "series/ecg_records.csv"))
    export.events = _read(_find(root, "user_events.csv"))
    export.daily_features = _read(_find(root, "daily_features.csv"))
    manifest_path = _find(root, "manifest.json")
    if manifest_path is not None:
        try:
            export.manifest = json.loads(manifest_path.read_text())
        except Exception:
            export.manifest = {}
    return export
