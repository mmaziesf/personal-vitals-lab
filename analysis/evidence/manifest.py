"""Run manifest: what produced a report (code commit, data hash, parameters, evidence and library versions,
audit version, integrity result). Every report carries one; the app report carries its short id."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent


def _sha(path: Path) -> str | None:
    p = Path(path)
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def code_commit() -> str:
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10)
        sha = out.stdout.strip()
        dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, timeout=10).stdout.strip()
        return (sha or "unknown") + ("-dirty" if dirty else "")
    except Exception:
        return "unknown"


def audit_version() -> dict:
    from .audit import AUDIT_VERSION, latest_audit_path
    p = latest_audit_path()
    return {"version": AUDIT_VERSION, "file": p.name if p else None, "sha256": _sha(p) if p else None}


def build_manifest(stage: str, data_sha256: str | None, parameters: dict, integrity: dict | None) -> dict:
    from .library import LIBRARY_SCHEMA_VERSION, last_updated
    m = {
        "stage": stage,
        "code_commit": code_commit(),
        "data_sha256": data_sha256,
        "parameters": parameters,
        "evidence_yaml_sha256": _sha(HERE / "evidence.yaml"),
        "verification_sha256": _sha(HERE / "verification.json"),
        "library": {"schema_version": LIBRARY_SCHEMA_VERSION, "last_updated": last_updated()},
        "audit": audit_version(),
        "integrity": {"status": (integrity or {}).get("status", "not_run"), "line": (integrity or {}).get("line"),
                      "version": (integrity or {}).get("version")},
    }
    m["id"] = hashlib.sha256(json.dumps(m, sort_keys=True, default=str).encode()).hexdigest()[:12]
    return m
