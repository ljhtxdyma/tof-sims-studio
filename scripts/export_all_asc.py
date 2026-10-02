#!/usr/bin/env python
"""Export PHI RAW spectra using each file's stored header calibration.

Header coefficients and any recorded anchor residuals are input evidence, not
independent accuracy validation. Missing anchor evidence stays UNKNOWN. Outputs
and a run manifest go to a new directory; existing exports are never replaced.
Use --raw for an explicit input, repeat it for several inputs. Without --raw,
scan Examples/data for RAW files between 5 and 200 MB.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import math
from pathlib import Path
import re
import sys
import uuid

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

MIN_SIZE_MB = 5
MAX_SIZE_MB = 200


def _estimate_rms_ppm(fields: dict) -> float | None:
    """Return residuals recorded in at least two valid header anchors, if any."""
    anchors = re.findall(r"\(([^,()]+),\s*([^,()]+),\s*([^,()]+)\)", fields.get("Calibration", ""))
    errors = []
    for observed, _species, exact in anchors:
        try:
            observed_mass, exact_mass = float(observed), float(exact)
        except ValueError:
            continue
        if (not math.isfinite(observed_mass) or not math.isfinite(exact_mass)
                or observed_mass < 0 or exact_mass <= 0):
            continue
        errors.append((observed_mass - exact_mass) / exact_mass * 1e6)
    if len(errors) < 2:
        return None
    rms = math.sqrt(sum(error * error for error in errors) / len(errors))
    return rms if math.isfinite(rms) else None


def _create_output_dir(output_dir: Path | None, prefix: str) -> Path:
    if output_dir is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        output_dir = REPO_ROOT / ".validation" / "asc_exports" / f"{prefix}_{stamp}_{uuid.uuid4().hex[:8]}"
    output_dir = output_dir.resolve()
    # Refuse even an existing empty directory: every manifest describes one run.
    output_dir.mkdir(parents=True, exist_ok=False)
    return output_dir


def _run_exports(raws: list[Path], output_dir: Path | None, prefix: str, exporter) -> int:
    if not raws:
        print("No RAW inputs selected", file=sys.stderr)
        return 1
    try:
        target = _create_output_dir(output_dir, prefix)
    except OSError as exc:
        print(f"Cannot create new output directory: {exc}", file=sys.stderr)
        return 1
    records = []
    for index, raw_path in enumerate(raws, start=1):
        raw_path = raw_path.resolve()
        # The ordinal preserves both files when acquisitions share a basename.
        asc_path = target / f"{index:04d}-{raw_path.stem}~pb1.asc"
        record = {"file": str(raw_path), "output": str(asc_path), "result": "FAIL"}
        try:
            record.update(exporter(raw_path, asc_path))
            record["result"] = "EXPORTED"
        except Exception as exc:
            record["error"] = str(exc)
        records.append(record)
        print(f"{record['result']}: {raw_path.name} -> {asc_path.name}" +
              (f" ({record['error']})" if "error" in record else ""), flush=True)
    manifest_path = target / "quality_manifest.csv"
    fieldnames = sorted(set().union(*(record.keys() for record in records)))
    with manifest_path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)
    failed = sum(record["result"] == "FAIL" for record in records)
    print(f"{len(records) - failed} exported / {failed} failed; manifest: {manifest_path}")
    return 1 if failed else 0


def _export_header(raw_path: Path, asc_path: Path) -> dict:
    from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
    from tof_sims_studio.core.data_model import DatasetMetadata
    from tof_sims_studio.validation.tofdr_asc_writer import write_tofdr_asc

    fields = PhiRawReader().read_header(raw_path)
    metadata = DatasetMetadata.from_phi_raw(fields)
    if metadata.calibration is None:
        raise ValueError("RAW header has no usable mass calibration")
    rms = _estimate_rms_ppm(fields)
    export = write_tofdr_asc(raw_path, asc_path)
    return {"polarity": metadata.polarity or "Unknown", "calibration_source": "raw_header",
            "rms_ppm": rms, "quality": "UNKNOWN" if rms is None else "HEADER_ANCHORS_AVAILABLE",
            "channels": export.channel_rows, "counts": export.total_counts}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", action="append", type=Path, help="Explicit RAW input; repeatable")
    parser.add_argument("--output-dir", type=Path, help="New output directory; must not exist")
    args = parser.parse_args(argv)
    raws = args.raw if args.raw is not None else sorted(
        p for p in (REPO_ROOT / "Examples" / "data").rglob("*.raw")
        if MIN_SIZE_MB * 1e6 <= p.stat().st_size <= MAX_SIZE_MB * 1e6)
    return _run_exports(raws, args.output_dir, "header", _export_header)


if __name__ == "__main__":
    raise SystemExit(main())
