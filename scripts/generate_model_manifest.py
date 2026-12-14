#!/usr/bin/env python3
"""
Training/Deployment utility to generate or update `ARTIFACT_MANIFEST.json` cleanly
after training or re-exporting model artifacts.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

ROOT_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.services.model_manifest import generate_central_manifest


def _parse_kv(items: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        if "=" in item:
            k, v = item.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate canonical ARTIFACT_MANIFEST.json for ERFlow artifacts.")
    parser.add_argument("--artifact-root", default=str(ROOT_DIR / "backend/artifacts"))
    parser.add_argument("--mirror-root", default=str(ROOT_DIR / "ml_model"))
    parser.add_argument("--set-version", action="append", help="Override model version as model_id=version")
    parser.add_argument("--set-trained-at", action="append", help="Override trained_at as model_id=timestamp")
    parser.add_argument("--set-status", action="append", help="Override validation_status as model_id=status")
    args = parser.parse_args()

    art_root = pathlib.Path(args.artifact_root)
    manifest = generate_central_manifest(
        art_root,
        model_version_overrides=_parse_kv(args.set_version),
        trained_at_overrides=_parse_kv(args.set_trained_at),
        validation_status_overrides=_parse_kv(args.set_status),
    )
    rendered = manifest.model_dump_json(indent=2) + "\n"
    (art_root / "ARTIFACT_MANIFEST.json").write_text(rendered, encoding="utf-8")

    if args.mirror_root:
        mirror = pathlib.Path(args.mirror_root)
        if mirror.exists():
            (mirror / "ARTIFACT_MANIFEST.json").write_text(rendered, encoding="utf-8")

    print(
        f"Generated ARTIFACT_MANIFEST.json (manifest_version={manifest.manifest_version}, "
        f"models={len(manifest.models)}, components={len(manifest.preprocessing_components)})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
