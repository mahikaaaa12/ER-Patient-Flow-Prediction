#!/usr/bin/env python3
"""CLI utility to validate a central ERFlow model artifact manifest and verify checksums/compatibility."""

from __future__ import annotations

import argparse
import pathlib
import sys

ROOT_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.services.model_manifest import (
    ArtifactManifestError,
    load_and_validate_manifest,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate ERFlow model artifact manifest and checksums.")
    parser.add_argument(
        "--artifact-root",
        default=str(ROOT_DIR / "backend/artifacts"),
        help="Path to model artifacts directory containing ARTIFACT_MANIFEST.json",
    )
    parser.add_argument(
        "--skip-runtime-check",
        action="store_true",
        help="Validate schema and SHA-256 checksums only, skipping runtime version comparison.",
    )
    args = parser.parse_args()

    try:
        manifest = load_and_validate_manifest(
            pathlib.Path(args.artifact_root),
            check_checksums=True,
            check_runtime=not args.skip_runtime_check,
        )
        print(
            f"[Manifest OK] manifest_version={manifest.manifest_version} "
            f"models={len(manifest.models)} components={len(manifest.preprocessing_components)} "
            f"checksums={len(manifest.checksums_sha256)}"
        )
        return 0
    except ArtifactManifestError as exc:
        print(f"[Manifest FAILED] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
