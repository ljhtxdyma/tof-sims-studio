"""Validate the peak-detection + lock-mass calibration pipeline over a RAW corpus.

Draws a stratified sample from a directory tree of PHI ``.raw`` files (default
``Examples/data``), runs the fast calibration path (sqrt-grid total spectrum ->
detect_peaks -> lock-mass fit) on each, and reports the calibration success rate,
the RMS-residual distribution, and the files that did not calibrate.

Some samples (pure metals/alloys with no standard lock-mass anchors, merged
"Concatenated" files) are genuinely un-calibratable; the pipeline correctly
flags those ``not_applied`` and falls back to the header. They are expected to
appear in the failure list -- they are not regressions.
Any parse error, unknown polarity or sample without an applied calibration
returns a nonzero exit status; inspect the reported reason before interpreting
that status as a scientific regression.

Usage:
    python scripts/validate_corpus.py --root Examples/data --n 150 --snr 3.0
"""
from __future__ import annotations

import argparse
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tof_sims_studio.core.data_model import (  # noqa: E402
    phi_header_states_polarity, polarity_from_phi_fields,
)
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader  # noqa: E402
from tof_sims_studio.pipeline import peak_annotation as PA  # noqa: E402


def validate(root: Path, n: int, snr: float) -> int:
    if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
        raise ValueError("Sample count must be a positive integer")
    raws = sorted(p for p in root.rglob("*.raw"))
    if not raws:
        print(f"no .raw files under {root}")
        return 1
    step = max(1, len(raws) // n)
    sample = raws[::step][:n]
    print(f"validating {len(sample)} of {len(raws)} .raw files under {root}\n")

    stats: Counter[str] = Counter()
    applied_rms: list[float] = []
    failures: list[tuple[str, str, object]] = []
    t0 = time.time()
    for i, path in enumerate(sample):
        rel = path.relative_to(root).as_posix()
        try:
            fields = PhiRawReader().read_header(path)
            if not phi_header_states_polarity(fields):
                raise ValueError("RAW header does not declare a known ion polarity")
            polarity = polarity_from_phi_fields(fields)
            summary = PA.build_total_spectrum_summary(str(path), use_sqrt_grid=True)
            # Public in-memory entry point, with header-confirmed polarity.
            # Formula enumeration is unnecessary for this calibration audit.
            annotation = PA.annotate_spectrum_summary(
                summary, polarity=polarity, snr=snr, annotate_top_n=0)
            cal = annotation.calibration
            status = cal.get("status")
            stats[status] += 1
            if status == "applied":
                applied_rms.append(float(cal.get("rms_residual_ppm")))
            else:
                failures.append((rel, cal.get("reason", ""), cal.get("rms_residual_ppm")))
        except Exception as exc:  # noqa: BLE001 - corpus may hold non-PHI/merged files
            stats["parse_error"] += 1
            failures.append((rel, f"EXC:{exc}", None))
        if (i + 1) % 30 == 0:
            print(f"...{i + 1}/{len(sample)}  {time.time() - t0:.0f}s", flush=True)

    print("\n=== SUMMARY ===", dict(stats), f"  ({time.time() - t0:.0f}s)")
    if applied_rms:
        p90 = (
            statistics.quantiles(applied_rms, n=10)[8]
            if len(applied_rms) >= 10
            else max(applied_rms)
        )
        print(
            f"applied: {len(applied_rms)}/{len(sample)} = "
            f"{100 * len(applied_rms) / len(sample):.0f}%  "
            f"RMS median={statistics.median(applied_rms):.1f} "
            f"p90={p90:.1f} max={max(applied_rms):.1f} ppm"
        )
    if failures:
        print(f"\n=== {len(failures)} not-applied / errors (expected: un-calibratable samples) ===")
        for rel, reason, rms in failures:
            print(f"  {rel:50s} {str(reason):28s} {rms}")
    return 1 if failures else 0


def _positive_count(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive integer") from exc
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default="Examples/data", type=Path)
    parser.add_argument("--n", default=150, type=_positive_count, help="max files to sample")
    parser.add_argument("--snr", default=3.0, type=float)
    args = parser.parse_args(argv)
    if not args.root.exists():
        print(f"root not found: {args.root}")
        return 1
    return validate(args.root, args.n, args.snr)


if __name__ == "__main__":
    raise SystemExit(main())
