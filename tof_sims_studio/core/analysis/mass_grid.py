"""Resolution-adaptive mass grids for high-resolution spectrum binning.

A TOF flight time is linear in ``sqrt(mass)`` (the sqrt calibration model), so a
grid spaced uniformly in ``sqrt(mass)`` samples every peak with a constant number
of bins per *time*-FWHM -- the physically correct choice for separating isobaric
peaks (e.g. CH/13C ~4.5 mDa, CH2/N ~12.6 mDa). A plain linear grid is kept for
backward compatibility with the existing spectrum builder.
"""
from __future__ import annotations

import numpy as np


class LinearMassGrid:
    """Uniform mass bins represented by their center masses.

    Bins cover the closed acquisition range: the lower endpoint belongs to the
    first bin and the exact upper endpoint belongs to the last bin. Values
    outside that range retain out-of-range indices so callers can reject them.
    """

    def __init__(self, mass_range: tuple[float, float], n_bins: int):
        lo, hi = float(mass_range[0]), float(mass_range[1])
        if not (lo < hi):
            raise ValueError(
                f"LinearMassGrid requires lo < hi mass range, got ({lo}, {hi})"
            )
        self.mass_range = (lo, hi)
        self.n_bins = int(n_bins)
        self._offset = lo
        self._width = (hi - lo) / self.n_bins
        self.mass_axis = lo + (np.arange(self.n_bins) + 0.5) * self._width

    def bin_index(self, masses: np.ndarray) -> np.ndarray:
        values = np.asarray(masses, dtype=np.float64)
        indices = np.floor((values - self._offset) / self._width).astype(np.intp)
        return np.where(
            values == self.mass_range[1], np.intp(self.n_bins - 1), indices
        )


class SqrtMassGrid:
    """Grid spaced uniformly in ``sqrt(mass)``.

    The mass bin width ``dm = 2 * sqrt(m) * ds`` is largest at the high-mass edge,
    so bounding it there (``ds = target_bin_width_da / (2 * sqrt(high))``) keeps
    the whole range at or below ``target_bin_width_da`` -- and much finer at low
    mass, where the dense isobaric structure lives.

    That bound holds only while the required bin count fits under ``max_bins``.
    A wide mass range or a finer target can ask for more bins than the cap allows
    (roughly, ``2 * high * (1 - sqrt(low / high)) / target_bin_width_da`` bins), in
    which case the grid is coarsened to fit and the achieved width exceeds the
    target. Check :attr:`resolution_capped` and :attr:`max_bin_width_da` rather
    than assuming the target was met.
    """

    def __init__(
        self,
        mass_range: tuple[float, float],
        *,
        target_bin_width_da: float = 0.001,
        max_bins: int = 2_000_000,
        min_bins: int = 2_000,
    ):
        lo, hi = float(mass_range[0]), float(mass_range[1])
        if not (lo < hi):
            raise ValueError(
                f"SqrtMassGrid requires lo < hi mass range, got ({lo}, {hi})"
            )
        self.mass_range = (lo, hi)
        s_lo = float(np.sqrt(max(lo, 0.0)))
        s_hi = float(np.sqrt(hi))
        ds = target_bin_width_da / (2.0 * s_hi) if s_hi > 0 else target_bin_width_da
        n = int(np.ceil((s_hi - s_lo) / ds)) if ds > 0 else min_bins
        self.n_bins = int(min(max(n, min_bins), max_bins))
        self._s_lo = s_lo
        self._s_width = (s_hi - s_lo) / self.n_bins
        s_centers = s_lo + (np.arange(self.n_bins) + 0.5) * self._s_width
        self.mass_axis = s_centers ** 2

        self.target_bin_width_da = float(target_bin_width_da)
        #: Widest mass bin on this grid, at the high-mass edge.
        self.max_bin_width_da = 2.0 * s_hi * self._s_width
        #: True when ``max_bins`` forced a grid coarser than the requested target,
        #: so peaks may be unresolvable at a width the caller did not ask for.
        self.resolution_capped = bool(n > max_bins)

    def bin_index(self, masses: np.ndarray) -> np.ndarray:
        s = np.sqrt(np.clip(np.asarray(masses, dtype=np.float64), 0.0, None))
        return ((s - self._s_lo) / self._s_width).astype(np.intp)

    def bin_index_from_sqrt(self, sqrt_masses: np.ndarray) -> np.ndarray:
        """Bin sqrt(mass) values directly, skipping the mass round-trip.

        Equivalent to ``bin_index(sqrt_masses ** 2)``: ``sqrt(x*x)`` is exact
        for non-negative x in IEEE-754 round-to-nearest, so bin assignments
        are identical, but the square/clip/sqrt array passes are skipped.
        Negative inputs map below bin 0 so callers can reject them with the
        usual ``bin >= 0`` filter.
        """
        s = np.asarray(sqrt_masses, dtype=np.float64)
        return ((s - self._s_lo) / self._s_width).astype(np.intp)
