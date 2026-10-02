"""Build spectra cubes from parsed ion events via mass binning."""
from __future__ import annotations

import numpy as np

from tof_sims_studio.core.analysis.mass_grid import LinearMassGrid
from tof_sims_studio.core.data_model import MassCalibration


class SpectrumBuilder:
    """Converts time-stamped ion events into a binned spectra cube."""

    def __init__(
        self,
        calibration: MassCalibration,
        image_shape: tuple[int, int],
        mass_range_amu: tuple[float, float],
        n_mass_bins: int = 1000,
        grid: object | None = None,
    ):
        self.calibration = calibration
        self.image_shape = image_shape
        self.mass_range_amu = mass_range_amu
        self.n_mass_bins = n_mass_bins

        # Keep the linear mass axis and its index mapping owned by one object so
        # the displayed center of each bin cannot drift from the binning math.
        self._linear_grid = LinearMassGrid(mass_range_amu, n_mass_bins)
        self.mass_axis = self._linear_grid.mass_axis

        # An optional resolution-adaptive grid (e.g. SqrtMassGrid) replaces the
        # default linear grid as the owner of the mass axis and index mapping.
        self._grid = grid
        if grid is not None:
            self.mass_axis = grid.mass_axis
            self.n_mass_bins = grid.n_bins

        # Pre-compute tick bounds for cheap integer pre-filter (widen by 1 to avoid float edge loss)
        self._tick_lo = int(np.floor(calibration.mass_to_time_ticks(mass_range_amu[0]))) - 1
        self._tick_hi = int(np.ceil(calibration.mass_to_time_ticks(mass_range_amu[1]))) + 1

    def bin_events(
        self,
        ticks: np.ndarray,
        xs: np.ndarray,
        ys: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Filter events by mass range and compute bin indices.

        Uses tick-based pre-filter (integer comparison) to avoid expensive
        float mass conversion for out-of-range events.
        """
        h, w = self.image_shape
        empty_tick = np.array([], dtype=np.intp)
        empty_xy = np.array([], dtype=xs.dtype if xs.size else np.int64)

        # Cheap integer pre-filter eliminates 50-90% of events before float conversion.
        in_tick_range = (ticks >= self._tick_lo) & (ticks <= self._tick_hi)
        ticks = ticks[in_tick_range]
        xs = xs[in_tick_range]
        ys = ys[in_tick_range]

        if ticks.size == 0:
            return empty_tick, empty_xy, empty_xy.copy()

        # Sqrt grids bin sqrt(mass) directly: sqrt(mass) is affine in ticks, so
        # the hot path skips the square/clip/sqrt round-trip of the generic mass
        # path. Bin assignments are identical (sqrt(x*x) is exact for x >= 0).
        if hasattr(self._grid, "bin_index_from_sqrt"):
            sqrt_mass = self.calibration.time_to_sqrt_mass(ticks)
            bin_indices = self._grid.bin_index_from_sqrt(sqrt_mass)
            valid = (
                (bin_indices >= 0) & (bin_indices < self.n_mass_bins) & (sqrt_mass > 0)
            )
        else:
            # Convert only the filtered subset
            masses = self.calibration.time_to_mass(ticks)

            # Arithmetic bin index (O(N) for uniform bins, replaces np.digitize O(N log K)).
            # A resolution-adaptive grid maps masses through its own (sqrt-spaced) index.
            if self._grid is not None:
                bin_indices = self._grid.bin_index(masses)
            else:
                bin_indices = self._linear_grid.bin_index(masses)

            # Filter out-of-range events rather than clipping. Clipping would
            # silently place them into the edge bins, corrupting spectral data.
            valid = (bin_indices >= 0) & (bin_indices < self.n_mass_bins) & (masses > 0)

        # Also filter out-of-bounds pixel coordinates
        valid &= (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)

        return (
            bin_indices[valid],
            xs[valid].astype(np.int64, copy=False),
            ys[valid].astype(np.int64, copy=False),
        )

    def build(
        self,
        ticks: np.ndarray,
        xs: np.ndarray,
        ys: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Build a single-cycle spectra cube from event arrays.

        Returns:
            (mass_axis, spectra_cube) where cube shape is (1, H, W, n_bins)
        """
        h, w = self.image_shape
        n_bins = self.n_mass_bins
        cube = np.zeros((1, h, w, n_bins), dtype=np.uint32)

        if ticks.size == 0:
            return self.mass_axis, cube

        bin_indices, xs_f, ys_f = self.bin_events(ticks, xs, ys)
        if bin_indices.size == 0:
            return self.mass_axis, cube

        # ravel_multi_index + bincount (5-10x faster than np.add.at)
        flat_idx = ys_f * (w * n_bins) + xs_f * n_bins + bin_indices
        counts = np.bincount(flat_idx, minlength=h * w * n_bins)
        cube[0] = counts.reshape(h, w, n_bins).astype(np.uint32)

        return self.mass_axis, cube

    def build_multi_cycle(
        self,
        cycle_events: list[tuple[np.ndarray, np.ndarray, np.ndarray]],
    ) -> tuple[np.ndarray, np.ndarray]:
        """Build a multi-cycle spectra cube for depth profile data.

        Args:
            cycle_events: list of (ticks, xs, ys) per cycle

        Returns:
            (mass_axis, spectra_cube) where cube shape is (n_cycles, H, W, n_bins)
        """
        n_cycles = len(cycle_events)
        h, w = self.image_shape
        n_bins = self.n_mass_bins
        cube = np.zeros((n_cycles, h, w, n_bins), dtype=np.uint32)

        for cycle_idx, (ticks, xs, ys) in enumerate(cycle_events):
            if ticks.size == 0:
                continue

            bin_indices, xs_f, ys_f = self.bin_events(ticks, xs, ys)
            if bin_indices.size == 0:
                continue

            flat_idx = ys_f * (w * n_bins) + xs_f * n_bins + bin_indices
            counts = np.bincount(flat_idx, minlength=h * w * n_bins)
            cube[cycle_idx] = counts.reshape(h, w, n_bins).astype(np.uint32)

        return self.mass_axis, cube
