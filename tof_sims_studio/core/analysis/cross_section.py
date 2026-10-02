"""XZ cross-section extraction from a depth-profile ion-image volume.

A ToF-SIMS depth profile is a 3-D cube ``intensity[cycle(Z), y, x]``. An **XZ
cross-section** is a slice through the middle Y region, giving
``image[cycle, x]`` (depth x lateral) — the standard 2-D view for visualizing
layer structure in thin-film / device cross-sections.

This module is a pure post-processing step over a volume produced by
:func:`tof_sims_studio.pipeline.depth_profile.build_depth_ion_volume`; it does
no RAW parsing itself. The rendering recipe (skip surface cycle, truncate
substrate, smooth, percentile-normalize) follows the cross-section method
spec validated against PHI reference depth profiles.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import gaussian_filter


@dataclass(frozen=True)
class CrossSection:
    """A rendered XZ cross-section slice for one ion.

    ``image`` is the display-ready float array in ``[0, 1]`` (normalized);
    ``raw`` is the integer counts before normalization for provenance.
    """

    ion_label: str
    mass: float
    image: np.ndarray  # float64 [display_cycles, x_pixels], range [0, 1]
    raw: np.ndarray    # int64   [display_cycles, x_pixels], pre-normalization
    n_cycles_total: int
    cycle_start: int   # first cycle index shown (1 = skip surface cycle 0)
    cycle_end: int     # last cycle index shown (exclusive)
    y_band: tuple[int, int]
    pixel_size_um: float
    percentile: float

    @property
    def shape(self) -> tuple[int, int]:
        return self.image.shape  # type: ignore[return-value]


def extract_xz_cross_section(
    volume: np.ndarray,
    *,
    y_band: tuple[int, int] | None = None,
    cycle_start: int = 1,
    cycle_end: int | None = None,
    image_width: int | None = None,
) -> np.ndarray:
    """Extract a raw (un-normalized) XZ cross-section ``image[cycle, x]``.

    Parameters
    ----------
    volume
        ``(n_cycles, height, width)`` integer count cube from
        ``build_depth_ion_volume``.
    y_band
        ``(y_lo, y_hi)`` inclusive pixel rows to keep (the middle band). If
        ``None``, defaults to the central 25 % of rows (the standard
        cross-section band).
    cycle_start
        First cycle to include (default 1 = skip surface cycle 0, which is a
        static pre-sputter-equilibrium frame).
    cycle_end
        Last cycle index to include (exclusive). If ``None``, uses all
        remaining cycles.
    image_width
        Number of X pixels expected. If the volume width differs, the result
        is sliced/padded to this width. ``None`` keeps the volume's own width.

    Returns
    -------
    np.ndarray
        ``int64`` array of shape ``(display_cycles, x_pixels)`` — counts in
        the Y band summed over Y, for each displayed cycle and X column.
    """
    if volume.ndim != 3:
        raise ValueError(f"volume must be 3-D (cycle, y, x), got shape {volume.shape}")
    n_cycles, height, width = volume.shape

    if y_band is None:
        band_height = max(height // 4, 1)
        y_lo = max((height - band_height) // 2, 0)
        y_hi = min(y_lo + band_height - 1, height - 1)
    else:
        y_lo, y_hi = y_band
        y_lo = max(int(y_lo), 0)
        y_hi = min(int(y_hi), height - 1)
    if y_hi < y_lo:
        y_lo, y_hi = 0, height - 1

    start = max(int(cycle_start), 0)
    end = n_cycles if cycle_end is None else min(int(cycle_end), n_cycles)
    if end <= start:
        start, end = 0, n_cycles

    # Sum the Y band: volume[cycles, y_lo:y_hi+1, :].sum(axis=1).
    slab = volume[start:end, y_lo : y_hi + 1, :]
    image = slab.sum(axis=1).astype(np.int64)

    if image_width is not None and image.shape[1] != image_width:
        if image.shape[1] > image_width:
            image = image[:, :image_width]
        else:
            padded = np.zeros((image.shape[0], image_width), dtype=np.int64)
            padded[:, : image.shape[1]] = image
            image = padded
    return image


def render_cross_section(
    raw: np.ndarray,
    *,
    sigma: float = 0.8,
    percentile: float = 99.6,
) -> np.ndarray:
    """Render a raw cross-section to a display-ready float image in [0, 1].

    Smooths lightly (Gaussian), normalizes to a high percentile (robust to
    hot pixels), and clips to [0, 1]. Pure numpy/scipy; no Qt.
    """
    if raw.size == 0:
        return np.zeros_like(raw, dtype=np.float64)
    smoothed = gaussian_filter(raw.astype(np.float64), sigma)
    floor = max(float(np.percentile(smoothed, percentile)), 1.0)
    return np.clip(smoothed / floor, 0.0, 1.0)


def build_cross_section(
    volume: np.ndarray,
    *,
    ion_label: str = "",
    mass: float = 0.0,
    pixel_size_um: float = 0.0,
    y_band: tuple[int, int] | None = None,
    cycle_start: int = 1,
    cycle_end: int | None = None,
    image_width: int | None = None,
    sigma: float = 0.8,
    percentile: float = 99.6,
) -> CrossSection:
    """Full pipeline: extract XZ slice from a volume + render for display.

    Convenience wrapper combining :func:`extract_xz_cross_section` and
    :func:`render_cross_section` into a :class:`CrossSection`.
    """
    n_cycles_total = int(volume.shape[0]) if volume.ndim == 3 else 0
    height = int(volume.shape[1]) if volume.ndim == 3 else 0

    if y_band is None:
        band_height = max(height // 4, 1)
        y_lo = max((height - band_height) // 2, 0)
        y_hi = min(y_lo + band_height - 1, height - 1)
    else:
        y_lo, y_hi = y_band

    raw = extract_xz_cross_section(
        volume,
        y_band=y_band,
        cycle_start=cycle_start,
        cycle_end=cycle_end,
        image_width=image_width,
    )
    image = render_cross_section(raw, sigma=sigma, percentile=percentile)

    start = max(int(cycle_start), 0)
    end = n_cycles_total if cycle_end is None else min(int(cycle_end), n_cycles_total)

    return CrossSection(
        ion_label=ion_label,
        mass=mass,
        image=image,
        raw=raw,
        n_cycles_total=n_cycles_total,
        cycle_start=start,
        cycle_end=end,
        y_band=(y_lo, y_hi),
        pixel_size_um=pixel_size_um,
        percentile=percentile,
    )
