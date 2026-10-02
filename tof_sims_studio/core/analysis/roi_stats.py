"""Region-of-interest statistics for ion images.

Computes quantitative statistics (mean, sum, std, median, area, min, max)
over a rectangular or polygonal region of a 2-D ion image. This is the
quantitative complement to the visual ion-image tools — the core operation
for comparing signal strength between regions, samples, or conditions.

Pure numpy; no Qt, no napari.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class ROIStats:
    """Statistics over a region of interest in an ion image."""

    mean: float
    median: float
    std: float
    minimum: float
    maximum: float
    sum: float
    pixel_count: int
    area_fraction: float
    """Fraction of the full image covered by the ROI (0–1)."""

    def to_dict(self) -> dict[str, object]:
        return {
            "mean": self.mean,
            "median": self.median,
            "std": self.std,
            "min": self.minimum,
            "max": self.maximum,
            "sum": self.sum,
            "pixels": self.pixel_count,
            "area_fraction": self.area_fraction,
        }


def stats_for_rect(
    image: np.ndarray,
    row0: int,
    col0: int,
    row1: int,
    col1: int,
) -> ROIStats:
    """Compute ROI statistics for a rectangular region.

    The rectangle is inclusive on all edges. Coordinates are clamped to the
    image bounds; an empty region returns all-zero stats.
    """
    image = np.asarray(image)
    if image.ndim != 2:
        raise ValueError(f"image must be 2-D, got shape {image.shape}")
    h, w = image.shape
    r0 = max(0, min(int(row0), int(row1)))
    r1 = min(h - 1, max(int(row0), int(row1)))
    c0 = max(0, min(int(col0), int(col1)))
    c1 = min(w - 1, max(int(col0), int(col1)))
    region = image[r0 : r1 + 1, c0 : c1 + 1]
    return _stats_from_region(region, h * w)


def stats_for_mask(image: np.ndarray, mask: np.ndarray) -> ROIStats:
    """Compute ROI statistics for a boolean-masked region (polygon/Freeform).

    ``mask`` must be the same shape as ``image``; True pixels are included.
    """
    image = np.asarray(image)
    mask = np.asarray(mask, dtype=bool)
    if image.shape != mask.shape:
        raise ValueError(
            f"mask shape {mask.shape} does not match image shape {image.shape}"
        )
    region = image[mask]
    return _stats_from_region(region, image.size)


def _stats_from_region(region: np.ndarray, total_pixels: int) -> ROIStats:
    if region.size == 0:
        return ROIStats(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0.0)
    region = region.astype(np.float64)
    return ROIStats(
        mean=float(np.mean(region)),
        median=float(np.median(region)),
        std=float(np.std(region)),
        minimum=float(np.min(region)),
        maximum=float(np.max(region)),
        sum=float(np.sum(region)),
        pixel_count=int(region.size),
        area_fraction=float(region.size / total_pixels) if total_pixels > 0 else 0.0,
    )
