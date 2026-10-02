#!/usr/bin/env python
"""Export RAW spectra with the validated negative-ion cross-section method.

The public calibration entry point reads and validates each RAW's actual
polarity. Positive or unknown polarity is rejected; a small fitting residual is
not independent validation. Use --raw for explicit inputs (repeatable); without
it, use the historical sample list. Each run writes a new output directory and
manifest under .validation/asc_exports, or a new explicit --output-dir.
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from scripts.export_all_asc import _run_exports  # noqa: E402

SELECTED = [
    "Examples/data/20240814/TEST_002_Pos_#SiO2.raw",
    "Examples/data/20240814/TEST_003_Neg_#SiO2.raw",
    "Examples/data/20240814/TEST_005_Pos_#Cu.raw",
    "Examples/data/20240814/TEST_009_Neg_#PET.raw",
    "Examples/data/20241212/001_Pos_Sample_Xu-A-1.raw",
    "Examples/data/20250226/001_TOF_Neg_Sample_#1-1.raw",
    "Examples/data/20250910/001_TOF_Pos_jihaofan.raw",
    "Examples/data/20260429/001_Pos_5_#5.raw",
]


def _export_calibrated(raw_path: Path, asc_path: Path) -> dict:
    from tof_sims_studio.pipeline.cross_section import calibrate_cross_section_raw
    from tof_sims_studio.validation.tofdr_asc_writer import write_tofdr_asc

    calibration = calibrate_cross_section_raw(raw_path)
    rms = calibration.rms_residual_ppm
    if not math.isfinite(rms) or rms >= 2000:
        raise ValueError(f"Cross-section fit residual outside export limit: {rms} ppm")
    export = write_tofdr_asc(raw_path, asc_path, calibration_override=(
        calibration.slope, calibration.intercept))
    return {"polarity": "Negative", "calibration_source": "cross_section_negative_method",
            "rms_ppm": rms, "fit_peaks": calibration.n_fit_peaks,
            "quality": "FIT_ACCEPTED" if rms < 500 else "FIT_MARGINAL",
            "channels": export.channel_rows, "counts": export.total_counts}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", action="append", type=Path, help="Explicit RAW input; repeatable")
    parser.add_argument("--output-dir", type=Path, help="New output directory; must not exist")
    args = parser.parse_args(argv)
    raws = args.raw if args.raw is not None else [REPO_ROOT / path for path in SELECTED]
    return _run_exports(raws, args.output_dir, "cross_section", _export_calibrated)


if __name__ == "__main__":
    raise SystemExit(main())
