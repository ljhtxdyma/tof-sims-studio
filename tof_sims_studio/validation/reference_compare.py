"""Compare TOF-SIMS Studio outputs against TOF-DR reference exports."""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np


@dataclass(frozen=True)
class ComparisonMetric:
    name: str
    status: str
    value: float | None = None
    threshold: float | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "value": self.value,
            "threshold": self.threshold,
            "details": self.details,
        }


@dataclass(frozen=True)
class ReferenceComparisonResult:
    status: str
    metrics: list[ComparisonMetric]
    reference_root: str
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reference_root": self.reference_root,
            "metrics": [metric.to_dict() for metric in self.metrics],
            "warnings": list(self.warnings),
        }


def compare_result_package_to_reference(
    package_root: str | Path,
    reference_root: str | Path,
    *,
    spectrum_correlation_threshold: float = 0.98,
    image_correlation_threshold: float = 0.95,
) -> ReferenceComparisonResult:
    """Compare exports with matching coordinates or image dimensions.

    CSV inputs use two columns: mass/cycle coordinate, then intensity/counts.
    A header is optional. Different sampling grids are incompatible: resampling
    histogram counts needs an explicit scientific policy, not index alignment.
    ``failed`` means comparable evidence fell below the correlation threshold;
    ``incompatible`` means that threshold could not meaningfully be evaluated.
    """
    package_root = Path(package_root)
    reference_root = Path(reference_root)
    if not reference_root.exists():
        return ReferenceComparisonResult(
            status="missing_reference",
            metrics=[],
            reference_root=str(reference_root),
            warnings=["Reference export directory does not exist."],
        )

    metrics: list[ComparisonMetric] = []
    warnings: list[str] = []

    _compare_csv_pair(
        metrics,
        name="total_spectrum",
        result_path=package_root / "tables/total_spectrum.csv",
        reference_path=_first_existing_csv(reference_root / "total_spectrum"),
        threshold=spectrum_correlation_threshold,
    )
    _compare_csv_pair(
        metrics,
        name="depth_tic_by_cycle",
        result_path=package_root / "tables/depth_tic_by_cycle.csv",
        reference_path=_first_existing_csv(reference_root / "depth_profiles"),
        threshold=spectrum_correlation_threshold,
    )
    _compare_image_pair(
        metrics,
        name="tic_image",
        result_path=package_root / "figures/overview/tic.png",
        reference_path=_first_existing_image(reference_root / "tic"),
        threshold=image_correlation_threshold,
    )

    if not metrics:
        return ReferenceComparisonResult(
            status="no_comparable_exports",
            metrics=[],
            reference_root=str(reference_root),
            warnings=["Reference directory exists but no comparable exports were found."],
        )

    failed = [metric for metric in metrics if metric.status == "failed"]
    incompatible = [metric for metric in metrics if metric.status == "incompatible"]
    status = "failed" if failed else "incompatible" if incompatible else "passed"
    return ReferenceComparisonResult(
        status=status,
        metrics=metrics,
        reference_root=str(reference_root),
        warnings=warnings,
    )


def _compare_csv_pair(
    metrics: list[ComparisonMetric],
    *,
    name: str,
    result_path: Path,
    reference_path: Path | None,
    threshold: float,
) -> None:
    if reference_path is None or not result_path.exists():
        return

    coordinate = "cycle" if name == "depth_tic_by_cycle" else "mass"
    details: dict[str, Any] = {
        "reference": str(reference_path), "coordinate": coordinate,
        "alignment": "exact_coordinates", "resampled": False,
    }
    try:
        result = _read_numeric_csv(result_path, coordinate=coordinate)
        reference = _read_numeric_csv(reference_path, coordinate=coordinate)
    except (ValueError, UnicodeError, csv.Error) as exc:
        metrics.append(
            ComparisonMetric(
                name=name, status="incompatible", threshold=threshold,
                details={**details, "reason": str(exc)},
            )
        )
        return

    details.update({
        "points": int(result.shape[0]), "reference_points": int(reference.shape[0]),
        "result_coordinate_range": [float(result[0, 0]), float(result[-1, 0])],
        "reference_coordinate_range": [float(reference[0, 0]), float(reference[-1, 0])],
    })
    if not np.array_equal(result[:, 0], reference[:, 0]):
        metrics.append(ComparisonMetric(
            name=name, status="incompatible", threshold=threshold,
            details={**details, "reason": "coordinate axes differ; no resampling was performed"},
        ))
        return

    corr = _safe_correlation(result[:, 1], reference[:, 1])
    metrics.append(
        ComparisonMetric(
            name=name,
            status="passed" if corr >= threshold else "failed",
            value=float(corr),
            threshold=float(threshold),
            details=details,
        )
    )


def _compare_image_pair(
    metrics: list[ComparisonMetric],
    *,
    name: str,
    result_path: Path,
    reference_path: Path | None,
    threshold: float,
) -> None:
    if reference_path is None or not result_path.exists():
        return

    from PIL import Image

    with Image.open(result_path) as image:
        result = np.asarray(image.convert("L"), dtype=np.float64)
    with Image.open(reference_path) as image:
        reference = np.asarray(image.convert("L"), dtype=np.float64)
    details = {"reference": str(reference_path), "pixels": int(result.size),
               "result_shape": list(result.shape), "reference_shape": list(reference.shape),
               "resampled": False}
    if result.shape != reference.shape:
        metrics.append(ComparisonMetric(
            name=name, status="incompatible", threshold=threshold,
            details={**details, "reason": "image dimensions differ; no resampling was performed"},
        ))
        return
    corr = _safe_correlation(result.ravel(), reference.ravel())
    metrics.append(
        ComparisonMetric(
            name=name,
            status="passed" if corr >= threshold else "failed",
            value=float(corr),
            threshold=float(threshold),
            details=details,
        )
    )


def _read_numeric_csv(path: Path, *, coordinate: str) -> np.ndarray:
    """Read the declared coordinate/count columns without dropping corrupt rows."""
    rows: list[list[float]] = []
    coordinate_headers = ({"cycle", "cycle_index"} if coordinate == "cycle"
                          else {"mass", "m/z", "mz", "m_z"})
    value_headers = {"intensity", "counts", "count", "total_ion_count", "tic"}
    first_row = True
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        for row in reader:
            if not row or all(not cell.strip() for cell in row):
                continue
            if len(row) != 2:
                raise ValueError("CSV requires exactly two coordinate and intensity columns")
            if first_row and row[0].strip().lower() in coordinate_headers:
                if row[1].strip().lower() not in value_headers:
                    raise ValueError("CSV intensity column is not recognized")
                first_row = False
                continue
            first_row = False
            try:
                rows.append([float(cell) for cell in row])
            except ValueError as exc:
                raise ValueError("CSV contains an unsupported header or nonnumeric data row") from exc
    values = np.asarray(rows, dtype=np.float64)
    if len(rows) < 2:
        raise ValueError("CSV requires at least two coordinate/intensity samples")
    if not np.isfinite(values).all():
        raise ValueError("CSV coordinates and intensities must be finite")
    axis = values[:, 0]
    if np.any(axis < 0) or np.any(np.diff(axis) <= 0):
        raise ValueError("CSV coordinates must be nonnegative and strictly increasing")
    if coordinate == "cycle" and np.any(axis != np.floor(axis)):
        raise ValueError("CSV cycle coordinates must be integers")
    return values


def _safe_correlation(a: np.ndarray, b: np.ndarray) -> float:
    if a.size == 0 or b.size == 0:
        return 0.0
    if np.all(a == a[0]) or np.all(b == b[0]):
        return 1.0 if np.allclose(a, b) else 0.0
    return float(np.corrcoef(a, b)[0, 1])


def _first_existing_csv(directory: Path) -> Path | None:
    if not directory.exists():
        return None
    for pattern in ("*.csv", "*.txt"):
        matches = sorted(directory.glob(pattern))
        if matches:
            return matches[0]
    return None


def _first_existing_image(directory: Path) -> Path | None:
    if not directory.exists():
        return None
    for pattern in ("*.png", "*.tif", "*.tiff", "*.jpg", "*.jpeg"):
        matches = sorted(directory.glob(pattern))
        if matches:
            return matches[0]
    return None
