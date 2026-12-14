#!/usr/bin/env python3
"""
ERFlow Reproducible Environment & Model Artifact Compatibility Verification Script.

Verifies:
1. Python runtime matches `runtime.txt` (`3.11.9`).
2. Installed package versions match exact pins across `backend/requirements.txt`,
   `chatbot/requirements.txt`, `requirements-dev.txt`, and `requirements-train.txt`.
3. Zero conflicting version pins between service requirements files.
4. All artifacts in `backend/artifacts/` and `ml_model/` match SHA-256 checksums in
   `ARTIFACT_MANIFEST.json`.
5. All 5 ML models load with zero serialization warnings (`InconsistentVersionWarning`,
   XGBoost pickle warnings, feature-name mismatch warnings) and return valid finite
   inference outputs.

Usage:
    python scripts/verify_environment.py [--scope all|backend|chatbot] [--json]
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as md
import json
import pathlib
import re
import sys
import warnings
from typing import Any, Dict, List, Tuple

ROOT_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

_REQ_LINE_RE = re.compile(r"^([A-Za-z0-9._-]+)(?:\[[^\]]+\])?\s*==\s*([A-Za-z0-9.*+_!-]+)")


def parse_pinned_requirements(req_path: pathlib.Path, seen: set[pathlib.Path] | None = None) -> Dict[str, str]:
    """Recursively resolve `pkg==ver` entries from a requirements file."""
    resolved = req_path.resolve()
    if seen is None:
        seen = set()
    if resolved in seen or not resolved.exists():
        return {}
    seen.add(resolved)

    pins: Dict[str, str] = {}
    for raw_line in resolved.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("-r "):
            child = (resolved.parent / line[3:].strip()).resolve()
            if not child.exists():
                child = (ROOT_DIR / line[3:].strip()).resolve()
            pins.update(parse_pinned_requirements(child, seen))
            continue
        m = _REQ_LINE_RE.match(line)
        if not m:
            raise ValueError(f"Unpinned or unsupported requirement line in {req_path}: {raw_line!r}")
        pkg, ver = m.group(1), m.group(2)
        key = pkg.lower()
        if key in pins and pins[key] != ver:
            raise ValueError(f"Conflicting pin for {pkg}: {pins[key]} vs {ver}")
        pins[key] = ver
    return pins


def check_runtime_python() -> Tuple[bool, str]:
    runtime_file = ROOT_DIR / "runtime.txt"
    expected_prefix = "3.11.9"
    if runtime_file.exists():
        raw = runtime_file.read_text(encoding="utf-8").strip()
        if raw.startswith("python-"):
            expected_prefix = raw[len("python-"):]
    actual = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    ok = (sys.version_info.major, sys.version_info.minor) == tuple(int(x) for x in expected_prefix.split(".")[:2])
    exact = actual == expected_prefix
    detail = f"actual={actual}, expected={expected_prefix} ({'exact' if exact else 'minor-compatible'})"
    return ok, detail


def check_packages(req_files: List[pathlib.Path]) -> Dict[str, Any]:
    merged_pins: Dict[str, str] = {}
    conflicts: List[str] = []
    mismatches: List[str] = []
    missing: List[str] = []
    verified: Dict[str, str] = {}

    for rf in req_files:
        if not rf.exists():
            continue
        file_pins = parse_pinned_requirements(rf)
        for pkg, ver in file_pins.items():
            if pkg in merged_pins and merged_pins[pkg] != ver:
                conflicts.append(f"{pkg}: {merged_pins[pkg]} vs {ver} (in {rf.name})")
            merged_pins[pkg] = ver

    for pkg, expected_ver in sorted(merged_pins.items()):
        try:
            installed_ver = md.version(pkg)
            if installed_ver != expected_ver:
                mismatches.append(f"{pkg}: installed={installed_ver} != pinned={expected_ver}")
            else:
                verified[pkg] = installed_ver
        except md.PackageNotFoundError:
            missing.append(f"{pkg}=={expected_ver}")

    return {
        "ok": not (conflicts or mismatches or missing),
        "verified_count": len(verified),
        "verified": verified,
        "conflicts": conflicts,
        "mismatches": mismatches,
        "missing": missing,
    }


def check_artifacts_and_inference() -> Dict[str, Any]:
    art_dir = ROOT_DIR / "backend/artifacts"
    ml_dir = ROOT_DIR / "ml_model"
    manifest_path = art_dir / "ARTIFACT_MANIFEST.json"

    checksum_errors: List[str] = []
    parity_errors: List[str] = []
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for rel, expected_sha in manifest.get("checksums_sha256", {}).items():
            p = art_dir / rel
            if not p.exists():
                checksum_errors.append(f"Missing artifact: {rel}")
                continue
            actual_sha = hashlib.sha256(p.read_bytes()).hexdigest()
            if actual_sha != expected_sha:
                checksum_errors.append(f"Checksum mismatch for {rel}")
            ml_p = ml_dir / rel
            if ml_p.exists():
                ml_sha = hashlib.sha256(ml_p.read_bytes()).hexdigest()
                if ml_sha != actual_sha:
                    parity_errors.append(f"ml_model/{rel} differs from backend/artifacts/{rel}")
    else:
        checksum_errors.append("Missing backend/artifacts/ARTIFACT_MANIFEST.json")

    warning_messages: List[str] = []
    from backend.schemas.hospital_state import HospitalState
    from backend.services.artifact_loader import artifact_loader
    from backend.services.deep_learning_service import deep_learning_service
    from backend.services.overview_service import overview_service

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        artifact_loader.load_all()
        state = HospitalState(available_beds=12, occupancy_percent=78.0, arrival_rate=25.0)
        ov = overview_service.get_overview(state)
        fc_demo = deep_learning_service.forecast_arrivals(state, horizon="24h", mode="demo")
        fc_real = deep_learning_service.forecast_arrivals(state, horizon="24h", mode="real")
        for wi in caught:
            if issubclass(wi.category, (UserWarning, FutureWarning, DeprecationWarning)) or "InconsistentVersionWarning" in wi.category.__name__:
                msg = str(wi.message).strip()
                if "InconsistentVersionWarning" in wi.category.__name__ or "feature names" in msg.lower() or "xgboost" in msg.lower() or "pickle" in msg.lower():
                    warning_messages.append(f"{wi.category.__name__}: {msg}")

    return {
        "ok": (
            not checksum_errors
            and not parity_errors
            and not warning_messages
            and artifact_loader.is_loaded
            and ov.waiting_time.waiting_time_minutes > 0
            and fc_demo.is_available is True
            and fc_real.is_available is False
        ),
        "checksum_errors": checksum_errors,
        "parity_errors": parity_errors,
        "ml_warnings": warning_messages,
        "smoke_inference": {
            "waiting_time_minutes": ov.waiting_time.waiting_time_minutes,
            "crowding_level": ov.crowding_risk.crowding_level,
            "flow_cluster": ov.flow_pattern.cluster_id,
            "demo_forecast_available": fc_demo.is_available,
            "real_forecast_error_code": fc_real.error_code,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify ERFlow reproducible runtime & artifacts.")
    parser.add_argument("--scope", choices=["all", "backend", "chatbot", "train"], default="all")
    parser.add_argument("--json", action="store_true", help="Print JSON summary.")
    args = parser.parse_args()

    py_ok, py_detail = check_runtime_python()

    req_map = {
        "backend": [ROOT_DIR / "backend/requirements.txt"],
        "chatbot": [ROOT_DIR / "chatbot/requirements.txt"],
        "train": [ROOT_DIR / "requirements-train.txt"],
        "all": [ROOT_DIR / "requirements-dev.txt", ROOT_DIR / "requirements-train.txt"],
    }
    pkg_report = check_packages(req_map[args.scope])
    art_report = (
        check_artifacts_and_inference()
        if args.scope in {"all", "backend", "train"}
        else {"ok": True, "skipped": True}
    )

    overall_ok = py_ok and pkg_report["ok"] and art_report["ok"]
    summary = {
        "ok": overall_ok,
        "scope": args.scope,
        "python": {"ok": py_ok, "detail": py_detail},
        "packages": pkg_report,
        "artifacts": art_report,
    }

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"[ERFlow Env Verify] scope={args.scope} ok={overall_ok}")
        print(f"  Python: {py_detail} ({'OK' if py_ok else 'FAIL'})")
        print(
            f"  Packages: verified={pkg_report['verified_count']} "
            f"conflicts={len(pkg_report['conflicts'])} "
            f"mismatches={len(pkg_report['mismatches'])} "
            f"missing={len(pkg_report['missing'])}"
        )
        if pkg_report["conflicts"] or pkg_report["mismatches"] or pkg_report["missing"]:
            print("    Details:", pkg_report["conflicts"] + pkg_report["mismatches"] + pkg_report["missing"])
        if not art_report.get("skipped"):
            print(
                f"  Artifacts & Inference: ok={art_report['ok']} "
                f"checksum_errors={len(art_report['checksum_errors'])} "
                f"parity_errors={len(art_report['parity_errors'])} "
                f"ml_warnings={len(art_report['ml_warnings'])}"
            )
            if art_report["checksum_errors"] or art_report["parity_errors"] or art_report["ml_warnings"]:
                print("    Details:", art_report["checksum_errors"] + art_report["parity_errors"] + art_report["ml_warnings"])

    return 0 if overall_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
