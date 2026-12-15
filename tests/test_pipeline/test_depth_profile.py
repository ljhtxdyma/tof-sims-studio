import struct
from pathlib import Path

import pytest

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.data_model import MassCalibration
from tof_sims_studio.pipeline.depth_profile import (
    summarize_depth_profile,
    write_depth_profile_artifacts,
)
from tof_sims_studio.validation import read_tofdr_depth_profile_dat


def _write_depth_raw(path: Path, cycle_masses: list[list[float]]) -> Path:
    header = "\n".join(
        [
            "Acquire Type=Phased Profile",
            "Polarity=Positive",
            f"Cycles={len(cycle_masses)}",
            "Raster Resolution=4",
            "SystemEx=nanoTOF3+",
            "Start Mass (amu)=0.0",
            "End Mass (amu)=4.0",
            "MassCalSlopeInUSecPerSqrtAMU=1.0",
            "MassCalInterceptInUSec=0.0",
            "Ion Species=Bi",
        ]
    ).encode("ascii")
    header = header + b"\x00" * (HEADER_SIZE - len(header))

    records = bytearray()
    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    for cycle_index, masses in enumerate(cycle_masses):
        for offset, mass in enumerate(masses):
            tick = int(calibration.mass_to_time_ticks(mass))
            x = (cycle_index + offset) % 4
            y = cycle_index % 4
            time_word = (0x20 << 26) | (tick & 0x03FF_FFFF)
            pixel_word = (y << 11) | x
            records.extend(struct.pack("<II", time_word, pixel_word))

    path.write_bytes(header + bytes(records))
    return path


def _write_marker_depth_raw(path: Path, cycle_masses: list[list[float]]) -> Path:
    header = "\n".join(
        [
            "AcquisitionType: Phased Profile",
            f"NoFrames: {len(cycle_masses)}",
            f"NoSputCycles: {len(cycle_masses)}",
            "FramesPerCycle: 1",
            "Acquire Type=Phased Profile",
            "Polarity=Positive",
            "Cycles=120",
            "Raster Resolution=4",
            "SystemEx=nanoTOF3+",
            "Start Mass (amu)=0.0",
            "End Mass (amu)=4.0",
            "MassCalSlopeInUSecPerSqrtAMU=1.0",
            "MassCalInterceptInUSec=0.0",
            "Ion Species=Bi",
        ]
    ).encode("ascii")
    header = header + b"\x00" * (HEADER_SIZE - len(header))

    frame_end_marker = b"Length_(s):15"
    frame_end_marker += b" " * ((8 - len(frame_end_marker) % 8) % 8)

    records = bytearray()
    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    for cycle_index, masses in enumerate(cycle_masses):
        for offset, mass in enumerate(masses):
            tick = int(calibration.mass_to_time_ticks(mass))
            x = offset % 4
            y = cycle_index % 4
            time_word = (0x20 << 26) | (tick & 0x03FF_FFFF)
            pixel_word = (y << 11) | x
            records.extend(struct.pack("<II", time_word, pixel_word))
        records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
        records.extend(frame_end_marker)

    path.write_bytes(header + bytes(records))
    return path


def _write_marker_depth_raw_with_guard(path: Path) -> Path:
    header = "\n".join(
        [
            "AcquisitionType: Phased Profile",
            "NoFrames: 2",
            "NoSputCycles: 2",
            "FramesPerCycle: 1",
            "Acquire Type=Phased Profile",
            "Polarity=Positive",
            "Cycles=2",
            "Raster Resolution=4",
            "SystemEx=nanoTOF3+",
            "Start Mass (amu)=0.0",
            "End Mass (amu)=4.0",
            "MassCalSlopeInUSecPerSqrtAMU=1.0",
            "MassCalInterceptInUSec=0.0",
            "Ion Species=Bi",
        ]
    ).encode("ascii")
    header = header + b"\x00" * (HEADER_SIZE - len(header))
    marker = b"Length_(s):15"
    marker += b" " * ((8 - len(marker) % 8) % 8)

    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    records = bytearray()
    for mass, x, y in [(1.0, 0, 0)]:
        tick = int(calibration.mass_to_time_ticks(mass))
        records.extend(struct.pack("<II", (0x20 << 26) | tick, (y << 11) | x))
    records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
    guard_tick = int(calibration.mass_to_time_ticks(2.0))
    records.extend(struct.pack("<II", (0x20 << 26) | guard_tick, (1 << 11) | 1))
    records.extend(marker)

    tick = int(calibration.mass_to_time_ticks(3.0))
    records.extend(struct.pack("<II", (0x20 << 26) | tick, (2 << 11) | 2))
    records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
    records.extend(marker)

    path.write_bytes(header + bytes(records))
    return path


def _write_marker_depth_raw_with_marker_residue(path: Path) -> Path:
    header = "\n".join(
        [
            "AcquisitionType: Phased Profile",
            "NoFrames: 2",
            "NoSputCycles: 2",
            "FramesPerCycle: 1",
            "Acquire Type=Phased Profile",
            "Polarity=Positive",
            "Cycles=2",
            "Raster Resolution=4",
            "SystemEx=nanoTOF3+",
            "Start Mass (amu)=0.0",
            "End Mass (amu)=4.0",
            "MassCalSlopeInUSecPerSqrtAMU=1.0",
            "MassCalInterceptInUSec=0.0",
            "Ion Species=Bi",
        ]
    ).encode("ascii")
    header = header + b"\x00" * (HEADER_SIZE - len(header))
    marker = b"Length_(s):15"
    marker += b" " * ((8 - len(marker) % 8) % 8)

    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    records = bytearray()
    tick = int(calibration.mass_to_time_ticks(1.0))
    records.extend(struct.pack("<II", (0x20 << 26) | tick, 0))
    records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
    records.extend(marker)
    records.extend(struct.pack("<II", 0x20202020, 0x20202020))
    records.extend(struct.pack("<II", 0x866C0005, 0xADAD003C))
    records.extend(struct.pack("<II", 0xADADADAD, 0x00000008))
    residue_tick = int(calibration.mass_to_time_ticks(2.0))
    records.extend(struct.pack("<II", (0x20 << 26) | residue_tick, 0x0007F8FF))
    records.extend(struct.pack("<II", 0x8DE50001, 0xADAD003C))
    records.extend(struct.pack("<II", 0xADADADAD, 0x00008000))
    tick = int(calibration.mass_to_time_ticks(3.0))
    records.extend(struct.pack("<II", (0x20 << 26) | tick, (1 << 11) | 1))
    records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
    records.extend(marker)

    path.write_bytes(header + bytes(records))
    return path


def _write_depth_raw_with_time_channel_bounds(path: Path) -> Path:
    header = "\n".join(
        [
            "Acquire Type=Phased Profile",
            "Polarity=Positive",
            "Cycles=1",
            "Raster Resolution=4",
            "SystemEx=nanoTOF3+",
            "Start Mass (amu)=0.0",
            "End Mass (amu)=4.0",
            "Time Per Channel (pSec)=1",
            "MassCalSlopeInUSecPerSqrtAMU=1.0",
            "MassCalInterceptInUSec=0.0",
            "Ion Species=Bi",
        ]
    ).encode("ascii")
    header = header + b"\x00" * (HEADER_SIZE - len(header))

    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    records = bytearray()
    for mass in (1.0, 3.0, 4.0):
        tick = int(calibration.mass_to_time_ticks(mass))
        records.extend(struct.pack("<II", (0x20 << 26) | tick, 0))

    path.write_bytes(header + bytes(records))
    return path


def test_summarize_depth_profile_builds_cycle_tic_and_spectra(tmp_path):
    raw_path = _write_depth_raw(
        tmp_path / "depth.raw",
        [
            [1.0, 2.0],
            [2.0, 2.0],
            [1.0, 3.0],
        ],
    )

    summary = summarize_depth_profile(raw_path, n_mass_bins=40, top_n_peaks=3)

    assert summary.tic_by_cycle.tolist() == [2, 2, 2]
    assert summary.spectra_by_cycle.shape == (3, 40)
    assert int(summary.spectra_by_cycle.sum()) == 6
    assert summary.segmentation["status"] == "estimated"
    assert summary.segmentation["declared_cycles"] == 3
    assert summary.segmentation["fallback_reason"] == "frame_end_markers_missing"
    assert any("estimated, not measured" in warning for warning in summary.warnings)
    assert any("divided uniformly" in warning for warning in summary.warnings)
    assert sorted(summary.representative_cycle_images) == [0, 1, 2]
    assert all(image.shape == (4, 4) for image in summary.representative_cycle_images.values())


def test_summarize_depth_profile_warns_when_unmarked_cycles_have_unequal_lengths(
    tmp_path,
):
    raw_path = _write_depth_raw(
        tmp_path / "unequal_unmarked_depth.raw",
        [
            [1.0],
            [1.0, 2.0, 2.0],
            [3.0, 3.0],
        ],
    )

    summary = summarize_depth_profile(raw_path, n_mass_bins=40, top_n_peaks=3)

    assert summary.segmentation["status"] == "estimated"
    assert summary.segmentation["strategy"] == "header_cycles_record_windows_v1"
    assert any(
        "Per-cycle curves and volumes may not reflect the true acquisition boundaries"
        in warning
        for warning in summary.warnings
    )


def test_summarize_depth_profile_warns_when_marker_count_mismatches_header(tmp_path):
    raw_path = _write_marker_depth_raw(
        tmp_path / "marker_count_mismatch.raw",
        [[1.0, 2.0]],
    )
    raw_bytes = raw_path.read_bytes()
    raw_path.write_bytes(
        raw_bytes.replace(b"NoFrames: 1", b"NoFrames: 3").replace(
            b"NoSputCycles: 1", b"NoSputCycles: 3"
        )
    )

    summary = summarize_depth_profile(raw_path, n_mass_bins=40, top_n_peaks=3)

    assert summary.segmentation["status"] == "estimated"
    assert summary.segmentation["fallback_reason"] == "frame_end_marker_count_mismatch"
    assert summary.segmentation["frame_end_marker_count"] == 1
    assert any("do not match 3 declared cycles" in warning for warning in summary.warnings)


def test_summarize_depth_profile_uses_phi_frame_end_markers(tmp_path):
    raw_path = _write_marker_depth_raw(
        tmp_path / "marker_depth.raw",
        [
            [1.0],
            [1.0, 2.0, 3.0],
            [2.0, 3.0],
        ],
    )

    summary = summarize_depth_profile(raw_path, n_mass_bins=40, top_n_peaks=3)

    assert summary.tic_by_cycle.tolist() == [1, 3, 2]
    assert summary.spectra_by_cycle.shape == (3, 40)
    assert summary.segmentation["status"] == "measured"
    assert summary.segmentation["strategy"] == "phi_length_marker_frame_boundaries_v1"
    assert summary.segmentation["declared_cycles"] == 3
    assert summary.segmentation["frame_end_marker_count"] == 3
    assert len(summary.cycle_forensics) == 3
    assert summary.cycle_forensics[0]["total_ion_count"] == 1


def test_summarize_depth_profile_promotes_frame_guard_to_next_cycle(tmp_path):
    raw_path = _write_marker_depth_raw_with_guard(tmp_path / "guard_depth.raw")

    summary = summarize_depth_profile(raw_path, n_mass_bins=40, top_n_peaks=3)

    assert summary.tic_by_cycle.tolist() == [1, 2]
    assert int(summary.spectra_by_cycle.sum()) == 3


def test_summarize_depth_profile_excludes_marker_residue_ion_like_records(tmp_path):
    raw_path = _write_marker_depth_raw_with_marker_residue(tmp_path / "marker_residue.raw")

    summary = summarize_depth_profile(raw_path, n_mass_bins=40, top_n_peaks=3)

    assert summary.tic_by_cycle.tolist() == [1, 1]
    assert int(summary.spectra_by_cycle.sum()) == 2


def test_summarize_depth_profile_uses_tofdr_open_mass_channel_bounds(tmp_path):
    raw_path = _write_depth_raw_with_time_channel_bounds(tmp_path / "channel_bounds.raw")

    summary = summarize_depth_profile(raw_path, n_mass_bins=40, top_n_peaks=3)

    assert summary.tic_by_cycle.tolist() == [2]


def test_real_008_depth_tic_matches_tofdr_dat_export(sample_raw_large):
    dat_path = sample_raw_large.with_name(f"{sample_raw_large.stem}~pb1.dat")
    if not dat_path.exists():
        import pytest

        pytest.skip("TOF-DR DAT reference export not found")

    summary = summarize_depth_profile(sample_raw_large, n_mass_bins=500, top_n_peaks=10)
    reference = read_tofdr_depth_profile_dat(dat_path).curve_values()["Total_Ion"]

    assert tuple(int(value) for value in summary.tic_by_cycle) == reference


def test_build_depth_ion_volume_returns_per_cycle_images(tmp_path):
    from tof_sims_studio.pipeline.depth_profile import (
        DepthIonVolume,
        build_depth_ion_volume,
    )

    raw_path = _write_depth_raw(
        tmp_path / "depth.raw",
        [
            [1.0, 2.0],
            [2.0, 2.0],
            [1.0, 3.0],
        ],
    )

    volume = build_depth_ion_volume(
        raw_path, mass=2.0, tolerance=0.3, n_mass_bins=40, max_cycles=10
    )

    assert isinstance(volume, DepthIonVolume)
    assert volume.volume.ndim == 3
    assert volume.volume.shape[0] == volume.cycle_indices.size
    assert int(volume.volume.sum()) > 0
    assert volume.segmentation["status"] == "estimated"
    assert volume.segmentation["fallback_reason"] == "frame_end_markers_missing"
    assert any("estimated, not measured" in warning for warning in volume.warnings)


def test_depth_ion_volume_propagates_the_summary_segmentation_contract(tmp_path):
    from tof_sims_studio.pipeline.depth_profile import build_depth_ion_volume

    raw_path = _write_marker_depth_raw(
        tmp_path / "marker_depth.raw",
        [
            [1.0],
            [1.0, 2.0, 3.0],
            [2.0, 3.0],
        ],
    )

    summary = summarize_depth_profile(raw_path, n_mass_bins=40, top_n_peaks=3)
    volume = build_depth_ion_volume(
        raw_path, mass=2.0, tolerance=0.3, n_mass_bins=40, max_cycles=10
    )

    assert volume.segmentation == summary.segmentation
    assert volume.warnings == summary.warnings
    assert volume.segmentation["status"] == "measured"
    assert volume.warnings == []


def test_write_depth_profile_artifacts_creates_report_files(tmp_path):
    raw_path = _write_depth_raw(
        tmp_path / "depth.raw",
        [
            [1.0, 2.0],
            [2.0, 2.0],
            [1.0, 3.0],
        ],
    )
    summary = summarize_depth_profile(raw_path, n_mass_bins=40, top_n_peaks=2)

    artifacts = write_depth_profile_artifacts(tmp_path / "package", summary)

    assert (tmp_path / "package" / "figures/depth/tic_by_cycle.png").exists()
    assert (tmp_path / "package" / "tables/depth_tic_by_cycle.csv").exists()
    assert (tmp_path / "package" / "tables/depth_cycle_forensics.csv").exists()
    assert (tmp_path / "package" / "tables/depth_cycle_forensics.json").exists()
    assert (tmp_path / "package" / "tables/depth_peak_curves.csv").exists()
    assert artifacts["depth_tic"] == "figures/depth/tic_by_cycle.png"
    assert artifacts["depth_cycle_forensics_csv"] == "tables/depth_cycle_forensics.csv"
    assert artifacts["depth_representative_images"]


def test_write_depth_profile_artifacts_defaults_depth_curves_to_log_y(
    tmp_path, monkeypatch
):
    raw_path = _write_depth_raw(
        tmp_path / "depth.raw",
        [
            [1.0, 2.0],
            [2.0, 2.0],
            [1.0, 3.0],
        ],
    )
    summary = summarize_depth_profile(raw_path, n_mass_bins=40, top_n_peaks=2)
    calls = []

    def fake_write_line_figure(x, y, output_path, **kwargs):
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake")
        calls.append(kwargs)
        return path

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.depth_profile.write_line_figure",
        fake_write_line_figure,
    )

    write_depth_profile_artifacts(tmp_path / "package", summary)

    assert calls
    assert all(call["yscale"] == "log" for call in calls)


class TestSummarizeDepthWindows:
    def test_frame_guard_with_display_channel_filter_preserves_event_alignment(self, tmp_path):
        from tof_sims_studio.pipeline.depth_profile import summarize_depth_windows

        raw_path = _write_marker_depth_raw_with_guard(tmp_path / "guard_channels.raw")
        content = raw_path.read_bytes()
        header = content[:HEADER_SIZE].rstrip(b"\x00") + b"\nTime Per Channel (pSec)=1\n"
        raw_path.write_bytes(header.ljust(HEADER_SIZE, b"\x00") + content[HEADER_SIZE:])

        result = summarize_depth_windows(raw_path, [
            ("one", 0.9, 1.1), ("guard", 1.9, 2.1), ("three", 2.9, 3.1),
        ])
        assert result.tic_by_cycle.tolist() == [1, 2]
        assert result.counts_by_cycle["one"].tolist() == [1, 0]
        assert result.counts_by_cycle["guard"].tolist() == [0, 1]
        assert result.counts_by_cycle["three"].tolist() == [0, 1]

    @pytest.mark.slow
    def test_real_008_window_pass_tic_matches_tofdr(self, sample_raw_large):
        from tof_sims_studio.pipeline.depth_profile import summarize_depth_windows

        dat_path = sample_raw_large.with_name(f"{sample_raw_large.stem}~pb1.dat")
        if not dat_path.exists():
            pytest.skip("TOF-DR DAT reference export not found")
        result = summarize_depth_windows(sample_raw_large, [
            ("Ga", 68.5, 69.5), ("Al", 26.5, 27.5),
        ])
        reference = read_tofdr_depth_profile_dat(dat_path).curve_values()["Total_Ion"]
        assert tuple(int(value) for value in result.tic_by_cycle) == reference
        assert result.counts_by_cycle["Ga"].sum() > 0
        assert result.counts_by_cycle["Al"].sum() > 0

    @pytest.mark.slow
    def test_real_008_mass_window_depth_columns_match_tofdr_exactly(self, sample_raw_large):
        """Vendor depth columns 69/27 are exact channel-range sums.

        TOF-DR's ``~pb1.txt`` columns are named by nominal mass but each equals
        the sum of ASC channels: 69 -> 190846..191015, 27 -> 126470..126681.
        The ASC displayed mass for a channel is the header calibration mass at
        ``channel * TimePerChannel``. RAW event ticks are picoseconds, so the
        exact inclusive mass window for a channel range is
        ``[mass(lo_ch * tpc), mass((hi_ch + 1) * tpc - 1)]``.
        """
        from tof_sims_studio.core.data_model import DatasetMetadata
        from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
        from tof_sims_studio.pipeline.depth_profile import summarize_depth_windows

        txt_path = sample_raw_large.with_name(f"{sample_raw_large.stem}~pb1.txt")
        if not txt_path.exists():
            pytest.skip("TOF-DR depth-profile TXT export not found")
        fields = PhiRawReader().read_header(sample_raw_large)
        calibration = DatasetMetadata.from_phi_raw(fields).calibration
        assert calibration is not None
        tpc = int(float(fields["Time Per Channel (pSec)"]))
        channel_ranges = {"69": (190846, 191015), "27": (126470, 126681)}
        windows = [
            (
                label,
                float(calibration.time_to_mass(low_channel * tpc)),
                float(calibration.time_to_mass((high_channel + 1) * tpc - 1)),
            )
            for label, (low_channel, high_channel) in channel_ranges.items()
        ]
        lines = txt_path.read_text(encoding="utf-8").splitlines()
        header = lines[0].split()
        rows = [
            {name: int(float(value)) for name, value in zip(header, line.split())}
            for line in lines[1:]
            if line.strip()
        ]
        result = summarize_depth_windows(sample_raw_large, windows)
        assert len(rows) == len(result.tic_by_cycle) == 410
        for label, _, _ in windows:
            expected = [row[label] for row in rows]
            assert result.counts_by_cycle[label].astype(int).tolist() == expected

    def test_event_level_window_counts_across_cycles(self, tmp_path):
        from tof_sims_studio.pipeline.depth_profile import summarize_depth_windows

        raw_path = _write_marker_depth_raw(
            tmp_path / "win_depth.raw",
            [
                [1.0, 2.0, 2.0],
                [1.0, 2.0],
                [1.0, 3.0, 3.0],
            ],
        )

        result = summarize_depth_windows(
            raw_path,
            [("one", 0.9, 1.1), ("two", 1.9, 2.1), ("all", 0.0, 4.0)],
        )

        assert result.counts_by_cycle["one"].tolist() == [1, 1, 1]
        assert result.counts_by_cycle["two"].tolist() == [2, 1, 0]
        assert result.counts_by_cycle["all"].tolist() == [3, 2, 3]
        assert result.tic_by_cycle.tolist() == [3, 2, 3]
        assert result.sputter_interval_s == 0.0

    def test_rejects_empty_and_inverted_windows(self, tmp_path):
        import pytest as _pytest

        from tof_sims_studio.pipeline.depth_profile import summarize_depth_windows

        raw_path = _write_marker_depth_raw(tmp_path / "w.raw", [[1.0]])
        with _pytest.raises(ValueError, match="at least one window"):
            summarize_depth_windows(raw_path, [])
        with _pytest.raises(ValueError, match="hi <= lo"):
            summarize_depth_windows(raw_path, [("bad", 2.0, 1.0)])
