"""Render an existing result package's ion volumes with the report renderer.

Usage:
    python scripts/render_volume_offscreen.py <raw> <package_root> [--offscreen]

Requires tables/peaks.csv and qc/peak_annotation.json from that RAW's result
package. Input paths and SHA256 must agree with QC and, when present, the
package's manifest.json/provenance.json; unverifiable old packages fail.
Published calibration is required, including an explicit not_applied
status for an uncalibrated axis. Selected windows use exact RAW event bounds.
PNG/GIF artifacts and their integration evidence are written into the package.

The native Qt platform is the default. --offscreen requests the offscreen
platform, which may lack OpenGL support; no rendered output is a failure.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))


def _verify_source(raw_path: Path, package_root: Path) -> dict:
    """Require consistent package input paths and SHA256 before any write."""
    qc = json.loads((package_root / "qc/peak_annotation.json").read_text(encoding="utf-8"))
    source = qc.get("source")
    if not isinstance(source, str) or not source:
        raise ValueError("Package annotation lacks verifiable source evidence")
    expected_hashes = []
    if "source_sha256" in qc:
        expected_hashes.append(qc["source_sha256"])
    provenance_path = package_root / "provenance.json"
    if provenance_path.exists():
        provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
        expected_hashes.append(provenance.get("input_file_hash"))
    if not expected_hashes or any(
        not isinstance(value, str) or len(value) != 64
        or any(char not in "0123456789abcdefABCDEF" for char in value)
        for value in expected_hashes
    ):
        raise ValueError("Package lacks a valid input SHA256; regenerate the report")
    hashes = {value.lower() for value in expected_hashes}
    if len(hashes) != 1:
        raise ValueError("Package input SHA256 evidence is inconsistent")

    # Automatic reports use a spectrum-method name for QC source and publish
    # the RAW path in manifest.json. Calibrated reports publish the path in QC.
    method_sources = {"raw_event_high_resolution_total_spectrum", "pipeline_binned_total_spectrum"}
    paths = [] if source in method_sources else [source]
    manifest_path = package_root / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        inputs = manifest.get("input_files")
        if not isinstance(inputs, list) or len(inputs) != 1 or not isinstance(inputs[0], str):
            raise ValueError("Package must identify exactly one RAW input")
        paths.extend(inputs)
    if not paths or any(not path or Path(path).resolve() != raw_path.resolve() for path in paths):
        raise ValueError("Requested RAW does not match package source path evidence")
    hasher = hashlib.sha256()
    with raw_path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    actual_hash = hasher.hexdigest()
    if actual_hash not in hashes:
        raise ValueError("Requested RAW does not match package input SHA256")
    return {"source": str(raw_path.resolve()), "source_sha256": actual_hash,
            "method": "package_path_and_sha256"}


def render_volumes(
    raw_path: Path,
    package_root: Path,
    *,
    peaks: list[dict],
    max_volumes: int = 4,
    max_cycles: int = 80,
    frames: int = 36,
) -> list[dict]:
    """Use the product renderer with the package's validated published fit.

    Read calibration before importing the graphical renderer so missing or
    malformed evidence cannot silently become an identity transform, even when
    the local graphical environment is unavailable.
    """
    from tof_sims_studio.pipeline.report_volume import load_report_calibration

    calibration = load_report_calibration(package_root)
    source_validation = _verify_source(raw_path, package_root)

    from tof_sims_studio.reporting.volume_render import render_napari_volume_artifacts

    records = render_napari_volume_artifacts(
        raw_path, package_root, peaks=peaks, max_volumes=max_volumes,
        max_cycles=max_cycles, turntable_frames=frames, calibration=calibration,
    )
    return [{**record, "source_validation": source_validation} for record in records]


def _read_peaks(path: Path) -> list[dict]:
    """Preserve explicit windows and calibration markers in exported tables."""
    peaks = []
    numeric = ("mass", "intensity", "lo_mass", "hi_mass",
               "uncalibrated_mass", "calibrated_mass")
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if not row.get("mass"):
                continue
            peak = {key: value for key, value in row.items() if value not in (None, "")}
            for key in numeric:
                if key in peak:
                    peak[key] = float(peak[key])
            peak.setdefault("intensity", 0.0)
            peak["best_ion_label"] = peak.get("best_ion_label") or peak.get("ion_label", "")
            peak["best_formula"] = peak.get("best_formula") or peak.get("formula", "")
            peaks.append(peak)
    return peaks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    parser.add_argument("package_root", type=Path)
    parser.add_argument("--offscreen", action="store_true")
    args = parser.parse_args(argv)
    if args.offscreen:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"

    try:
        peaks = _read_peaks(args.package_root / "tables" / "peaks.csv")
        records = render_volumes(args.raw, args.package_root, peaks=peaks)
        out = args.package_root / "tables" / "ion_volumes_napari.json"
        out.write_text(json.dumps(records, indent=2, ensure_ascii=False, allow_nan=False),
                       encoding="utf-8")
    except Exception as exc:
        print(f"Volume rendering failed: {exc}", file=sys.stderr)
        return 1
    rendered = sum(record.get("status") == "rendered" for record in records)
    print(f"{rendered} napari 3D renders -> {out}")
    return 0 if rendered and not any(record.get("status") == "failed" for record in records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
