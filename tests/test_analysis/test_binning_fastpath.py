"""Equivalence tests for the sqrt-grid binning fast path.

The production streaming path bins events on SqrtMassGrid. The fast path
converts ticks straight to sqrt(mass) and bins that directly, skipping the
square/clip/sqrt round-trip. sqrt(x*x) is exact for x >= 0 in IEEE-754
round-to-nearest, so bin assignments must match the generic mass path
exactly -- these tests pin that contract.
"""
import numpy as np

from tof_sims_studio.core.analysis.mass_grid import LinearMassGrid, SqrtMassGrid
from tof_sims_studio.core.data_model import MassCalibration
from tof_sims_studio.core.spectrum_builder import SpectrumBuilder
from tof_sims_studio.pipeline.depth_profile import _filter_tofdr_display_channels


def _calibration() -> MassCalibration:
    return MassCalibration(
        slope_usec_per_sqrt_amu=2.0,
        intercept_usec=0.5,
        time_per_channel_psec=128.0,
    )


def test_bin_index_from_sqrt_matches_mass_roundtrip_for_nonnegative():
    grid = SqrtMassGrid((0.5, 500.0), target_bin_width_da=0.05)
    rng = np.random.default_rng(42)
    sqrt_values = rng.uniform(0.0, np.sqrt(500.0) + 2.0, size=50_000)

    fast = grid.bin_index_from_sqrt(sqrt_values)
    legacy = grid.bin_index(sqrt_values**2)

    assert np.array_equal(fast, legacy)


def test_bin_index_from_sqrt_keeps_negatives_below_bin_zero():
    grid = SqrtMassGrid((0.0, 100.0), target_bin_width_da=0.1)
    sqrt_values = np.array([-3.0, -1e-9, 0.0, 1e-9, 1.0])

    bins = grid.bin_index_from_sqrt(sqrt_values)

    # Clearly negative values land below bin 0; a value within one bin width
    # of zero truncates to bin 0 (astype semantics), so downstream filters
    # must combine bin >= 0 with sqrt_mass > 0 -- exactly what bin_events does.
    assert bins[0] < 0
    assert bins[1] <= 0
    assert bins[2] == 0
    assert bins[3] == 0
    assert bins[4] > 0
    accepted = (bins >= 0) & (sqrt_values > 0)
    assert accepted.tolist() == [False, False, False, True, True]


def test_time_to_sqrt_mass_matches_time_to_mass():
    calibration = _calibration()
    ticks = np.arange(0, 200_000, 37, dtype=np.int64)

    sqrt_mass = calibration.time_to_sqrt_mass(ticks)
    masses = calibration.time_to_mass(ticks)

    assert np.array_equal(np.maximum(sqrt_mass, 0.0) ** 2, masses)


def test_bin_events_sqrt_fastpath_matches_generic_mass_path():
    calibration = _calibration()
    grid = SqrtMassGrid((0.5, 400.0), target_bin_width_da=0.05)
    builder = SpectrumBuilder(
        calibration=calibration,
        image_shape=(4, 5),
        mass_range_amu=(0.5, 400.0),
        grid=grid,
    )
    rng = np.random.default_rng(7)
    ticks = rng.integers(0, 250_000, size=20_000, dtype=np.int64)
    xs = rng.integers(-2, 7, size=ticks.size, dtype=np.int64)
    ys = rng.integers(-2, 6, size=ticks.size, dtype=np.int64)

    fast_bins, fast_xs, fast_ys = builder.bin_events(ticks, xs, ys)

    # Generic mass path (pre-fast-path behaviour) computed independently.
    in_tick_range = (ticks >= builder._tick_lo) & (ticks <= builder._tick_hi)
    t_f, x_f, y_f = ticks[in_tick_range], xs[in_tick_range], ys[in_tick_range]
    masses = calibration.time_to_mass(t_f)
    legacy_bins = grid.bin_index(masses)
    valid = (legacy_bins >= 0) & (legacy_bins < builder.n_mass_bins) & (masses > 0)
    valid &= (x_f >= 0) & (x_f < 5) & (y_f >= 0) & (y_f < 4)

    assert np.array_equal(fast_bins, legacy_bins[valid])
    assert np.array_equal(fast_xs, x_f[valid])
    assert np.array_equal(fast_ys, y_f[valid])


def test_bin_events_linear_grid_still_uses_mass_path():
    calibration = _calibration()
    builder = SpectrumBuilder(
        calibration=calibration,
        image_shape=(2, 2),
        mass_range_amu=(1.0, 100.0),
        n_mass_bins=50,
    )
    ticks = np.array([1_000, 10_000, 50_000], dtype=np.int64)
    xs = np.array([0, 1, 0], dtype=np.int64)
    ys = np.array([0, 1, 1], dtype=np.int64)

    bins, _, _ = builder.bin_events(ticks, xs, ys)

    masses = calibration.time_to_mass(ticks)
    expected = LinearMassGrid((1.0, 100.0), 50).bin_index(masses)
    keep = (expected >= 0) & (expected < 50) & (masses > 0)
    assert np.array_equal(bins, expected[keep])


def test_linear_bin_index_maps_upper_endpoint_to_last_bin():
    grid = LinearMassGrid((1.0, 100.0), 50)
    bins = grid.bin_index(np.array([1.0, 100.0, 99.4, 0.5, 100.6]))
    assert bins.tolist() == [0, 49, 49, -1, 50]


def test_display_channel_filter_matches_uint64_reference():
    ticks = np.array([0, 127, 128, 255, 256, 1_000_000, -128], dtype=np.int64)
    xs = np.arange(ticks.size, dtype=np.int64)
    ys = np.arange(ticks.size, dtype=np.int64) + 10
    bounds = (2, 5000, 128)

    out_t, out_x, out_y = _filter_tofdr_display_channels(ticks, xs, ys, bounds)

    reference_channels = (ticks.astype(np.uint64) // np.uint64(128)).astype(np.int64)
    keep = (reference_channels >= 2) & (reference_channels <= 5000)
    assert np.array_equal(out_t, ticks[keep])
    assert np.array_equal(out_x, xs[keep])
    assert np.array_equal(out_y, ys[keep])


def test_display_channel_filter_passthrough_without_bounds():
    ticks = np.array([1, 2, 3], dtype=np.int64)
    xs = np.array([4, 5, 6], dtype=np.int64)
    ys = np.array([7, 8, 9], dtype=np.int64)
    out = _filter_tofdr_display_channels(ticks, xs, ys, None)
    assert all(np.array_equal(a, b) for a, b in zip(out, (ticks, xs, ys)))
