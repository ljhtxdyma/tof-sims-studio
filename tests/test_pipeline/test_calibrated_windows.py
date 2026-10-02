"""Exact source endpoints for histogram images and RAW event-level volumes."""
import struct

import numpy as np
import pytest

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.data_model import DatasetMetadata, MassCalibration, SpectrumDataset
from tof_sims_studio.pipeline.depth_profile import build_depth_ion_volume


def _dataset(axis):
    axis = np.asarray(axis, dtype=float)
    metadata = DatasetMetadata("synthetic.raw", "test", "Positive", 1.0, (1, 2),
                               (0.0, 10.0), 1, False, {})
    cube = np.arange(1, axis.size * 2 + 1, dtype=np.uint32).reshape(1, 1, 2, -1)
    return SpectrumDataset(metadata, axis, cube)


def _write_depth(path, cycles):
    header = "\n".join([
        "AcquisitionType: Phased Profile", f"NoFrames: {len(cycles)}",
        f"NoSputCycles: {len(cycles)}", "FramesPerCycle: 1",
        "Acquire Type=Phased Profile", "Polarity=Positive", f"Cycles={len(cycles)}",
        "Raster Resolution=4", "SystemEx=nanoTOF3+", "Start Mass (amu)=0.0",
        "End Mass (amu)=8.0", "MassCalSlopeInUSecPerSqrtAMU=1.0",
        "MassCalInterceptInUSec=0.0", "Ion Species=Bi",
    ]).encode("ascii")
    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    records = bytearray()
    marker = b"Length_(s):15"
    marker += b" " * ((8 - len(marker) % 8) % 8)
    for events in cycles:
        for mass, x, y in events:
            tick = int(calibration.mass_to_time_ticks(mass))
            records.extend(struct.pack("<II", (0x20 << 26) | tick, (y << 11) | x))
        records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
        records.extend(marker)
    path.write_bytes(header.ljust(HEADER_SIZE, b"\x00") + records)
    return path


def test_dense_explicit_bounds_are_inclusive_without_center_roundtrip():
    lo, hi = 0.1, 0.3
    dataset = _dataset([np.nextafter(lo, -np.inf), lo, hi, np.nextafter(hi, np.inf)])
    actual = dataset.get_ion_image(999.0, mass_bounds=(lo, hi))
    np.testing.assert_array_equal(actual, dataset.spectra_cube[0, :, :, 1:3].sum(axis=-1))


def test_dense_explicit_window_retains_documented_histogram_bin_fallback():
    dataset = _dataset([1.0, 2.0, 3.0])
    actual = dataset.get_ion_image(999.0, mass_bounds=(1.55, 1.65))
    np.testing.assert_array_equal(actual, dataset.spectra_cube[0, :, :, 1])
    np.testing.assert_array_equal(dataset.get_ion_image(2.0, tolerance=.1),
                                  dataset.get_ion_image(999.0, mass_bounds=(1.9, 2.1)))


@pytest.mark.parametrize("bounds", [(1.0, 1.0), (2.0, 1.0), (np.nan, 2.0), (1.0, np.inf)])
def test_invalid_explicit_bounds_rejected_before_reading(bounds, tmp_path):
    with pytest.raises(ValueError, match="mass_bounds"):
        _dataset([1.0, 2.0, 3.0]).get_ion_image(2.0, mass_bounds=bounds)
    with pytest.raises(ValueError, match="mass_bounds"):
        build_depth_ion_volume(tmp_path / "does-not-exist.raw", 2.0, mass_bounds=bounds)


def test_volume_explicit_bounds_include_edges_filter_pixels_and_exclude_neighbor_ions(tmp_path):
    path = _write_depth(tmp_path / "events.raw", [
        [(1.0, 0, 0), (4.0, 1, 0), (2.25, 2, 0), (.81, 3, 0),
         (4.84, 0, 1), (2.25, 9, 0)],
        [(2.25, 1, 2), (2.25, 1, 2), (4.84, 2, 3)],
    ])
    result = build_depth_ion_volume(path, 999.0, mass_bounds=(1.0, 4.0), n_mass_bins=2)
    expected = np.zeros((2, 4, 4), dtype=np.uint32)
    expected[0, 0, :3] = 1
    expected[1, 2, 1] = 2
    np.testing.assert_array_equal(result.volume, expected)
    np.testing.assert_array_equal(result.tic_by_cycle, [3, 2])
    np.testing.assert_array_equal(result.cycle_indices, [0, 1])
    assert result.mass_bounds == (1.0, 4.0)
    assert result.segmentation["status"] == "measured"
    fine = build_depth_ion_volume(path, 999.0, mass_bounds=(1.0, 4.0), n_mass_bins=5000)
    np.testing.assert_array_equal(fine.volume, result.volume)
    legacy = build_depth_ion_volume(path, 2.5, 1.5, n_mass_bins=2)
    assert int(legacy.volume.sum()) > int(result.volume.sum())
    assert legacy.mass_bounds is None


def test_volume_explicit_bounds_respect_selected_cycle_map(tmp_path):
    path = _write_depth(tmp_path / "cycles.raw", [
        [(2.25, index, 0)] * (index + 1) for index in range(4)
    ])
    progress = []
    result = build_depth_ion_volume(path, 2.25, mass_bounds=(2.2, 2.3),
                                   n_mass_bins=2, max_cycles=2, progress_cb=progress.append)
    np.testing.assert_array_equal(result.cycle_indices, [0, 3])
    np.testing.assert_array_equal(result.tic_by_cycle, [1, 4])
    assert result.volume[0, 0, 0] == 1
    assert result.volume[1, 0, 3] == 4
    assert progress[-1] == 1.0


def test_volume_explicit_bounds_return_zero_for_empty_window(tmp_path):
    path = _write_depth(tmp_path / "empty.raw", [[(2.25, 1, 1)]])
    result = build_depth_ion_volume(path, 2.25, mass_bounds=(2.3, 2.4), n_mass_bins=2)
    assert not result.volume.any()
    assert result.tic_by_cycle.tolist() == [0]


@pytest.mark.slow
def test_real_008_exact_volume_matches_per_cycle_event_window_counts(sample_raw_large):
    from tof_sims_studio.pipeline.depth_profile import summarize_depth_windows

    bounds = (26.5, 27.5)
    curves = summarize_depth_windows(sample_raw_large, [("Al", *bounds)])
    result = build_depth_ion_volume(sample_raw_large, 27.0, mass_bounds=bounds,
                                   n_mass_bins=2, max_cycles=7)
    expected = curves.counts_by_cycle["Al"][result.cycle_indices]
    assert int(expected.sum()) > 0
    np.testing.assert_array_equal(result.tic_by_cycle, expected)
    np.testing.assert_array_equal(result.volume.sum(axis=(1, 2)), expected)
