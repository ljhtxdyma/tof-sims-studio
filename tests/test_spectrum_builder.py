import struct

import numpy as np
import pytest

from tof_sims_studio.core.data_model import MassCalibration, SpectrumDataset
from tof_sims_studio.core.event_parser import parse_events_numpy
from tof_sims_studio.core.spectrum_builder import SpectrumBuilder


def _make_ion(time_tick: int, x: int, y: int) -> bytes:
    time_word = (0x20 << 26) | (time_tick & 0x03FFFFFF)
    pixel_word = (y << 11) | (x & 0xFF)
    return struct.pack("<II", time_word, pixel_word)


class TestSpectrumBuilder:
    @pytest.fixture
    def calibration(self):
        return MassCalibration.from_phi(
            slope_usec_per_sqrt_amu=2.6432,
            intercept_usec=2.4308825,
            time_per_channel_psec=1.0,
        )

    def test_build_from_small_data(self, calibration):
        """Build spectra cube from a small synthetic dataset."""
        data = b""
        for y in range(4):
            for x in range(4):
                data += _make_ion(time_tick=10_000_000, x=x, y=y)

        builder = SpectrumBuilder(
            calibration=calibration,
            image_shape=(4, 4),
            mass_range_amu=(2.0, 150.0),
            n_mass_bins=1000,
        )

        ticks, xs, ys = parse_events_numpy(data)
        mass_axis, spectra_cube = builder.build(ticks, xs, ys)

        assert mass_axis.shape == (1000,)
        assert spectra_cube.shape == (1, 4, 4, 1000)
        assert spectra_cube.sum() == 16

    def test_mass_axis_range(self, calibration):
        builder = SpectrumBuilder(
            calibration=calibration,
            image_shape=(4, 4),
            mass_range_amu=(2.0, 50.0),
            n_mass_bins=500,
        )
        # Realistic ticks: 10M psec (~8 amu), 15M psec (~23 amu), 25M psec (~73 amu)
        ticks = np.array([10_000_000, 15_000_000, 25_000_000], dtype=np.int64)
        xs = np.array([0, 1, 2], dtype=np.int64)
        ys = np.array([0, 0, 0], dtype=np.int64)

        mass_axis, cube = builder.build(ticks, xs, ys)

        assert mass_axis[0] >= 2.0
        assert mass_axis[-1] <= 50.0
        assert cube.shape == (1, 4, 4, 500)

    def test_linear_axis_uses_bin_centers_and_includes_both_endpoints(self):
        calibration = MassCalibration.from_phi(
            slope_usec_per_sqrt_amu=1.0,
            intercept_usec=0.0,
            time_per_channel_psec=1_000_000.0,
        )
        builder = SpectrumBuilder(
            calibration=calibration,
            image_shape=(1, 2),
            mass_range_amu=(1.0, 121.0),
            n_mass_bins=12,
        )

        np.testing.assert_allclose(builder.mass_axis, np.arange(6.0, 121.0, 10.0))
        indices, _, _ = builder.bin_events(
            np.array([1, 11], dtype=np.int64),
            np.array([0, 1], dtype=np.int64),
            np.array([0, 0], dtype=np.int64),
        )
        np.testing.assert_array_equal(indices, np.array([0, 11]))

    def test_narrow_ion_window_finds_event_in_matching_linear_bin(self):
        calibration = MassCalibration.from_phi(
            slope_usec_per_sqrt_amu=1.0,
            intercept_usec=0.0,
            time_per_channel_psec=1_000_000.0,
        )
        builder = SpectrumBuilder(
            calibration=calibration,
            image_shape=(1, 1),
            mass_range_amu=(0.0, 100.0),
            n_mass_bins=10,
        )
        mass_axis, cube = builder.build(
            np.array([5], dtype=np.int64),
            np.array([0], dtype=np.int64),
            np.array([0], dtype=np.int64),
        )
        dataset = SpectrumDataset(
            metadata=object(),  # type: ignore[arg-type]
            mass_axis=mass_axis,
            spectra_cube=cube,
        )

        assert dataset.get_ion_image(25.0, tolerance=0.01)[0, 0] == 1

    def test_multi_cycle_build(self, calibration):
        """Build spectra cube with multiple cycles (depth profile)."""
        builder = SpectrumBuilder(
            calibration=calibration,
            image_shape=(2, 2),
            mass_range_amu=(2.0, 50.0),
            n_mass_bins=100,
        )

        ticks_c0 = np.array([10_000_000] * 4, dtype=np.int64)
        xs_c0 = np.array([0, 1, 0, 1], dtype=np.int64)
        ys_c0 = np.array([0, 0, 1, 1], dtype=np.int64)

        ticks_c1 = np.array([15_000_000] * 4, dtype=np.int64)
        xs_c1 = np.array([0, 1, 0, 1], dtype=np.int64)
        ys_c1 = np.array([0, 0, 1, 1], dtype=np.int64)

        mass_axis, cube = builder.build_multi_cycle(
            [(ticks_c0, xs_c0, ys_c0), (ticks_c1, xs_c1, ys_c1)]
        )

        assert cube.shape == (2, 2, 2, 100)
        assert cube[0].sum() == 4
        assert cube[1].sum() == 4

    def test_empty_events(self, calibration):
        builder = SpectrumBuilder(
            calibration=calibration,
            image_shape=(4, 4),
            mass_range_amu=(2.0, 50.0),
            n_mass_bins=100,
        )
        ticks = np.array([], dtype=np.int64)
        xs = np.array([], dtype=np.int64)
        ys = np.array([], dtype=np.int64)

        mass_axis, cube = builder.build(ticks, xs, ys)
        assert cube.sum() == 0
