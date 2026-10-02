"""Tests for 3D TOF-SIMS volume data sources."""

from __future__ import annotations

import numpy as np
import pytest

from tof_sims_studio.core.volume import (
    H5VolumeDataSource,
    NPZVolumeDataSource,
    open_volume_data_source,
    preprocess_volume_for_display,
)


def _write_npz_peak(path, label: str, mass: float, data: np.ndarray) -> None:
    np.savez(
        path,
        data=data,
        peak_index=np.array(3),
        peak_label=np.array(label),
        peak_mass=np.array(mass),
        ion_mode=np.array("Positive"),
        source_file=np.array("synthetic.raw"),
        extracted_shape=np.array(data.shape),
    )


def test_npz_volume_source_lists_peaks_without_loading_data(tmp_path):
    volume = np.arange(4 * 5 * 6, dtype=np.float32).reshape(4, 5, 6)
    _write_npz_peak(tmp_path / "peak_ga.npz", "Ga+", 68.925, volume)

    source = NPZVolumeDataSource(tmp_path)

    assert source.cached_peak_count == 0
    assert [peak.label for peak in source.peaks] == ["Ga+"]
    assert source.peaks[0].shape == (4, 5, 6)
    assert source.skipped_files == []


def test_npz_volume_source_records_unreadable_peak_files(tmp_path):
    volume = np.arange(4 * 5 * 6, dtype=np.float32).reshape(4, 5, 6)
    _write_npz_peak(tmp_path / "peak_ga.npz", "Ga+", 68.925, volume)
    bad_path = tmp_path / "peak_bad.npz"
    bad_path.write_text("not an npz archive", encoding="utf-8")

    source = NPZVolumeDataSource(tmp_path)

    assert [peak.label for peak in source.peaks] == ["Ga+"]
    assert source.skipped_files == [bad_path]


def test_npz_volume_source_loads_volume_and_depth_profile(tmp_path):
    volume = np.arange(4 * 5 * 6, dtype=np.float32).reshape(4, 5, 6)
    _write_npz_peak(tmp_path / "peak_ga.npz", "Ga+", 68.925, volume)

    source = open_volume_data_source(tmp_path)

    np.testing.assert_array_equal(source.get_volume("Ga+"), volume)
    np.testing.assert_array_equal(source.depth_profile("Ga+"), volume.sum(axis=(1, 2)))
    assert source.cached_peak_count == 1


def test_h5_volume_source_reads_peak_table_and_slices_volume(tmp_path):
    h5py = pytest.importorskip("h5py")
    path = tmp_path / "tof_sims_cube.h5"
    all_volume = np.full((4, 6, 8), 10.0, dtype=np.float32)
    ga_volume = np.arange(4 * 6 * 8, dtype=np.float32).reshape(4, 6, 8)

    with h5py.File(path, "w") as h5:
        group = h5.create_group("PeakData")
        group.create_dataset("PeakData", data=np.stack([all_volume, ga_volume], axis=-1))
        table_dtype = np.dtype([("label", "S32"), ("mass", "f8")])
        group.create_dataset(
            "PeakTable",
            data=np.array([(b"All", 0.0), (b"Ga+", 68.925)], dtype=table_dtype),
        )
        h5.attrs["IonMode"] = "Positive"

    source = H5VolumeDataSource(path)

    assert [peak.label for peak in source.peaks] == ["All", "Ga+"]
    np.testing.assert_array_equal(source.get_volume("Ga+"), ga_volume)
    np.testing.assert_array_equal(
        source.get_volume("Ga+", crop_fraction=0.5),
        ga_volume[:, 1:4, 2:6],
    )
    np.testing.assert_allclose(
        source.normalized_depth_profile("Ga+", normalizer="All"),
        ga_volume.sum(axis=(1, 2)) / all_volume.sum(axis=(1, 2)),
    )


def test_preprocess_volume_downsamples_and_sets_contrast_limits():
    volume = np.arange(4 * 6 * 6, dtype=np.float32).reshape(4, 6, 6)

    display = preprocess_volume_for_display(
        volume,
        downsample=2,
        log_scale=True,
        percentile_range=(0.0, 100.0),
    )

    assert display.data.shape == (2, 3, 3)
    assert np.isfinite(display.data).all()
    assert display.contrast_limits[0] <= display.contrast_limits[1]
    assert display.contrast_limits[0] == pytest.approx(float(display.data.min()))
    assert display.contrast_limits[1] == pytest.approx(float(display.data.max()))
