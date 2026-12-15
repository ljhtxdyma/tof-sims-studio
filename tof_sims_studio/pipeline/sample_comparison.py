"""Cross-sample depth-profile comparison for negative-ion depth RAW files.

Built for the perovskite aging series (M1/CD1/T1/T2/T3/M2/CD2) but generic:
every sample is self-calibrated with the validated cross-section method and
integrated with the same tracked-ion windows over the full image for all
cycles. The payload publishes raw counts, per-ion fractions (denominator: the
sample-ion total across all cycles), per-sample calibration evidence and
warnings. Curves are aligned by raw cycle index only (no stretching or
shifting), and only negative-polarity data are accepted by the calibration
path. All science stays in the pipeline; the HTTP layer only orchestrates.
"""
from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Mapping, Sequence

from tof_sims_studio.core.cancellation import CancelCheck, ProgressCallback, raise_if_cancelled
from tof_sims_studio.pipeline.cross_section import (
    TRACKED_ION_BY_LABEL,
    TrackedIon,
    build_depth_ion_profiles,
)

MAX_SAMPLES = 16
MAX_IONS = 10
DEFAULT_IONS = ("PO2", "I", "InO")


def resolve_tracked_ions(labels: Sequence[str]) -> list[TrackedIon]:
    """Validate a selection of tracked ion labels (order preserved)."""
    cleaned = [str(label) for label in labels]
    if not 1 <= len(cleaned) <= MAX_IONS:
        raise ValueError(f"select between 1 and {MAX_IONS} tracked ions")
    if len(set(cleaned)) != len(cleaned):
        raise ValueError("tracked ion labels must be unique")
    unknown = [label for label in cleaned if label not in TRACKED_ION_BY_LABEL]
    if unknown:
        raise ValueError(f"unknown tracked ion(s): {', '.join(unknown)}")
    return [TRACKED_ION_BY_LABEL[label] for label in cleaned]


def _validated_sample_paths(raw_paths: Sequence[str | Path]) -> list[Path]:
    if not 2 <= len(raw_paths) <= MAX_SAMPLES:
        raise ValueError(f"select between 2 and {MAX_SAMPLES} samples")
    paths: list[Path] = []
    seen: set[Path] = set()
    for raw in raw_paths:
        text = str(raw).strip()
        path = Path(text)
        if not text or path.suffix.lower() != ".raw":
            raise ValueError(f"not a .raw file: {raw}")
        if not path.is_file():
            raise ValueError(f"file not found: {path}")
        resolved = path.resolve()
        if resolved in seen:
            raise ValueError(f"duplicate sample path: {path}")
        seen.add(resolved)
        paths.append(resolved)
    return paths


def compare_depth_samples(
    raw_paths: Sequence[str | Path],
    ion_labels: Sequence[str],
    *,
    should_cancel: CancelCheck | None = None,
    progress_cb: ProgressCallback | None = None,
) -> dict[str, object]:
    """Compare full-image per-cycle depth profiles across 2..16 RAW samples."""
    paths = _validated_sample_paths(raw_paths)
    ions = resolve_tracked_ions(ion_labels)
    labels = [ion.label for ion in ions]
    samples: list[dict[str, object]] = []
    warnings: list[str] = []

    for index, path in enumerate(paths):
        raise_if_cancelled(should_cancel)
        base = index / len(paths)
        span = 1 / len(paths)

        def sample_progress(fraction: float, _base=base, _span=span) -> None:
            if progress_cb is not None:
                clamped = min(max(float(fraction), 0.0), 1.0)
                progress_cb(_base + _span * clamped)

        calibration, counts, ion_events = build_depth_ion_profiles(
            path, ions, should_cancel=should_cancel, progress_cb=sample_progress,
        )
        series = {label: [int(value) for value in counts[label].tolist()] for label in labels}
        totals = {label: int(counts[label].sum()) for label in labels}
        fractions = {
            label: (
                [float(value) / totals[label] for value in series[label]]
                if totals[label] else [0.0] * len(series[label])
            )
            for label in labels
        }
        for label in labels:
            if totals[label] == 0:
                warnings.append(f"{path.name}: tracked ion {label} has zero counts in its window")
        if calibration.n_fit_peaks < 5:
            warnings.append(
                f"{path.name}: self-calibration used only {calibration.n_fit_peaks} reference peak(s)"
            )
        samples.append({
            "name": path.name,
            "path": str(path),
            "polarity": "Negative",
            "n_cycles": int(calibration.n_cycles),
            "pixel_size_um": float(calibration.pixel_size_um),
            "sputter_interval_s": float(calibration.sputter_interval_s),
            "calibration": {
                "model": "sqrt(mass) = slope * tick + intercept",
                "slope": float(calibration.slope),
                "intercept": float(calibration.intercept),
                "n_fit_peaks": int(calibration.n_fit_peaks),
                "rms_residual_ppm": float(calibration.rms_residual_ppm),
            },
            "series": series,
            "fractions": fractions,
            "totals": totals,
            "ion_events_by_cycle": [int(value) for value in ion_events.tolist()],
        })

    cycle_counts = sorted({int(sample["n_cycles"]) for sample in samples})
    if len(cycle_counts) > 1:
        warnings.append(
            "Samples have different cycle counts "
            f"({', '.join(str(value) for value in cycle_counts)}); "
            "curves are aligned by raw cycle index only."
        )

    return {
        "status": "completed",
        "method": {
            "polarity": "negative only",
            "calibration": (
                "per-sample sqrt-mass self-calibration from validated negative-ion "
                "reference peaks (cross-section method)"
            ),
            "integration": (
                "full image, all cycles, inclusive tick window; status-33 overflow "
                "wrap applied"
            ),
            "normalization": (
                "fraction = per-cycle counts / that sample-ion total over all cycles"
            ),
            "alignment": "raw cycle index (no stretching or shifting)",
        },
        "ions": [
            {
                "label": ion.label,
                "mass": float(ion.mass),
                "dlo": float(ion.dlo),
                "dhi": float(ion.dhi),
                "source_status": int(ion.source_status),
            }
            for ion in ions
        ],
        "samples": samples,
        "warnings": warnings,
    }


def comparison_csv(payload: Mapping[str, object]) -> str:
    """Tidy long-format CSV for a comparison payload (full precision counts)."""
    ions = payload.get("ions") or []
    samples = payload.get("samples") or []
    ion_masses = {str(ion["label"]): ion["mass"] for ion in ions}
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow([
        "sample", "path", "polarity", "n_cycles", "ion", "mass", "cycle",
        "counts", "fraction",
    ])
    for sample in samples:
        for ion in ions:
            label = str(ion["label"])
            series = sample["series"][label]
            fractions = sample["fractions"][label]
            for cycle, (count, fraction) in enumerate(zip(series, fractions)):
                writer.writerow([
                    sample["name"], sample["path"], sample["polarity"],
                    sample["n_cycles"], label, ion_masses[label], cycle,
                    count, f"{float(fraction):.12g}",
                ])
    return out.getvalue()
