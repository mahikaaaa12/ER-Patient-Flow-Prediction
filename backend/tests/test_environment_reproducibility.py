"""Tests verifying dependency pinning consistency, artifact manifest parity, and zero-warning ML loading."""

from __future__ import annotations

import pathlib
from scripts.verify_environment import check_packages, check_artifacts_and_inference, check_runtime_python

ROOT_DIR = pathlib.Path(__file__).resolve().parents[2]


def test_python_and_pinned_requirements_consistent():
    py_ok, py_detail = check_runtime_python()
    assert py_ok, py_detail

    report = check_packages([
        ROOT_DIR / "backend/requirements.txt",
        ROOT_DIR / "chatbot/requirements.txt",
        ROOT_DIR / "requirements-dev.txt",
        ROOT_DIR / "requirements-train.txt",
    ])
    assert report["conflicts"] == []
    assert report["mismatches"] == []
    assert report["missing"] == []
    assert report["ok"] is True


def test_artifacts_checksums_and_zero_warning_inference():
    report = check_artifacts_and_inference()
    assert report["checksum_errors"] == []
    assert report["parity_errors"] == []
    assert report["ml_warnings"] == []
    assert report["ok"] is True
