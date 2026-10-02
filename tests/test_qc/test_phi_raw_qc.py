"""Tests for PHI RAW quick QC."""
from __future__ import annotations

import struct
import pytest

from pathlib import Path

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.qc import run_phi_raw_qc
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader


KNOWN_RAW_HEADER_KEYS = (
    "AcquisitionType",
    "NoFrames",
    "NoSputCycles",
    "FramesPerCycle",
    "Acquire Type",
    "Polarity",
    "Cycles",
    "Raster Resolution",
    "SystemEx",
    "MassCalSlopeInUSecPerSqrtAMU",
    "MassCalInterceptInUSec",
    "Ion Species",
    "Start Mass (amu)",
    "End Mass (amu)",
)


def _assert_raw_header_subset_matches(sample_raw_path, summary_metadata):
    header = PhiRawReader().read_header(sample_raw_path)
    raw_header = summary_metadata["raw_header"]
    shared_keys = [k for k in KNOWN_RAW_HEADER_KEYS if k in header]
    assert len(shared_keys) >= 7
    for key in shared_keys:
        assert key in raw_header
        assert raw_header[key] == header[key]


def test_phi_raw_qc_reads_small_sample(sample_raw_small):
    summary = run_phi_raw_qc(sample_raw_small, sample_records=20_000)

    assert summary.file_path.endswith("009_TOF_Pos_Sample_led-Sapphire.raw")
    assert summary.file_size_bytes > 10_000_000
    assert summary.header_ok is True
    assert summary.metadata["header_trusted"] is True
    assert summary.metadata["metadata_defaulted"] is False
    assert summary.record_alignment_ok is True
    assert summary.metadata["image_shape"] == [256, 256]
    assert summary.metadata["polarity"] == "Positive"
    assert summary.data_type == "spectrum"
    _assert_raw_header_subset_matches(sample_raw_small, summary.metadata)
    assert summary.sampled_records > 0
    assert 0.0 <= summary.valid_event_fraction <= 1.0


def test_phi_raw_qc_identifies_depth_profile(sample_raw_large):
    summary = run_phi_raw_qc(sample_raw_large, sample_records=20_000)

    assert summary.data_type == "depth_profile"
    assert summary.metadata["metadata_defaulted"] is False
    assert summary.metadata["header_trusted"] is True
    assert summary.metadata["n_cycles"] == 410
    assert summary.metadata["image_shape"] == [256, 256]
    assert summary.metadata["raw_header"]["NoSputCycles"] == "410"
    _assert_raw_header_subset_matches(sample_raw_large, summary.metadata)


def test_phi_raw_qc_to_dict_is_json_ready(sample_raw_small):
    summary = run_phi_raw_qc(sample_raw_small, sample_records=1_000)
    original_metadata = dict(summary.metadata)
    original_warnings = list(summary.warnings)
    original_image_shape = list(summary.metadata["image_shape"])
    original_mass_range = list(summary.metadata["mass_range_amu"])
    data = summary.to_dict()

    assert data["checks"]["header_ok"] is True
    assert isinstance(data["warnings"], list)
    assert isinstance(data["metadata"], dict)

    data["metadata"]["instrument"] = "MUTATED-INSTRUMENT"
    data["metadata"]["image_shape"][0] = 123
    data["metadata"]["mass_range_amu"][0] = 9.99
    data["warnings"].append("mutated")
    assert summary.metadata == original_metadata
    assert summary.warnings == original_warnings
    assert summary.metadata["image_shape"] == original_image_shape
    assert summary.metadata["mass_range_amu"] == original_mass_range


def _write_sample_raw(path: Path, header: str, records: list[bytes]) -> Path:
    header_bytes = (header + "\n").encode("ascii")
    if len(header_bytes) > HEADER_SIZE:
        raise ValueError("Header text exceeds PHI RAW header limit for synthetic fixture.")

    with path.open("wb") as fp:
        fp.write(header_bytes)
        fp.write(b"\x00" * (HEADER_SIZE - len(header_bytes)))
        for payload in records:
            fp.write(payload)

    return path


def test_phi_raw_qc_rejects_negative_sample_records(tmp_path):
    tiny_raw = _write_sample_raw(
        tmp_path / "negative_sample_records.raw",
        "Acquire Type=Spectrum\nImagePixels=4",
        [],
    )

    with pytest.raises(ValueError, match="non-negative"):
        run_phi_raw_qc(tiny_raw, sample_records=-1)


def test_phi_raw_qc_handles_junk_header(tmp_path):
    junk_raw = _write_sample_raw(tmp_path / "junk_header.raw", "Foo=Bar", [])
    summary = run_phi_raw_qc(junk_raw, sample_records=10)

    assert summary.header_ok is False
    assert summary.data_type == "unknown"
    assert summary.metadata["metadata_defaulted"] is True
    assert summary.metadata["header_trusted"] is False
    assert summary.metadata["polarity"] == "Unknown"
    assert summary.metadata["instrument"] == "unknown"
    assert any("missing required fields" in warning for warning in summary.warnings)
    assert any(
        "PHI RAW metadata was defaulted due to header trust issue." in warning
        for warning in summary.warnings
    )


@pytest.mark.parametrize(
    "header",
    [
        "Acquire Type=Spectrum",
        "Polarity=Positive",
        "Cycles=1",
        "ImagePixels=256",
        "SystemEx=TOF-SIMS",
        "MassCalSlopeInUSecPerSqrtAMU=2.6432000",
        "MassCalInterceptInUSec=2.4308825",
        "Ion Species=Ar+",
    ],
)
def test_phi_raw_qc_falls_back_for_single_signature_fields(tmp_path, header):
    raw_path = _write_sample_raw(tmp_path / "single_signature_field.raw", header, [])
    summary = run_phi_raw_qc(raw_path, sample_records=10)

    assert summary.header_ok is False
    assert summary.data_type == "unknown"
    assert summary.metadata["metadata_defaulted"] is True
    assert summary.metadata["header_trusted"] is False
    assert any("missing required fields" in warning for warning in summary.warnings)
    assert summary.metadata["polarity"] == "Unknown"
    assert summary.metadata["instrument"] == "unknown"
    assert summary.metadata["mass_range_amu"] == [0.0, 0.0]
    assert any(
        "PHI RAW metadata was defaulted due to header trust issue." in warning
        for warning in summary.warnings
    )


def test_phi_raw_qc_rejects_misleading_system_signature_and_falls_back(tmp_path):
    mixed_header = (
        "SystemEx=NotPHI\n"
        "Acquire Type=Spectrum\n"
        "Polarity=Positive"
    )
    raw_path = _write_sample_raw(tmp_path / "misleading_system_signature.raw", mixed_header, [])
    summary = run_phi_raw_qc(raw_path, sample_records=10)

    assert summary.header_ok is False
    assert summary.data_type == "unknown"
    assert summary.metadata["metadata_defaulted"] is True
    assert summary.metadata["header_trusted"] is False
    assert summary.metadata["instrument"] == "unknown"
    assert summary.metadata["polarity"] == "Unknown"
    assert summary.metadata["mass_range_amu"] == [0.0, 0.0]
    assert any("untrusted" in warning.lower() for warning in summary.warnings)
    assert any(
        "PHI RAW metadata was defaulted due to header trust issue." in warning
        for warning in summary.warnings
    )


def test_phi_raw_qc_rejects_notphi_system_ex_with_full_acquisition_quartet(tmp_path):
    mixed_header = (
        "SystemEx=NotPHI\n"
        "Acquire Type=Spectrum\n"
        "Polarity=Positive\n"
        "Cycles=1\n"
        "ImagePixels=4"
    )
    raw_path = _write_sample_raw(
        tmp_path / "notphi_full_acquisition.raw", mixed_header, []
    )
    summary = run_phi_raw_qc(raw_path, sample_records=10)

    assert summary.header_ok is False
    assert summary.data_type == "unknown"
    assert summary.metadata["metadata_defaulted"] is True
    assert summary.metadata["header_trusted"] is False
    assert summary.metadata["instrument"] == "unknown"
    assert summary.metadata["polarity"] == "Unknown"
    assert summary.metadata["mass_range_amu"] == [0.0, 0.0]
    assert any("untrusted" in warning.lower() for warning in summary.warnings)
    assert any(
        "PHI RAW metadata was defaulted due to header trust issue." in warning
        for warning in summary.warnings
    )


def test_phi_raw_qc_flags_untrusted_system_profile_as_unknown(tmp_path):
    raw_path = _write_sample_raw(
        tmp_path / "untrusted_profile_header.raw",
        "SystemEx=NotPHI\n"
        "Acquire Type=Phased Profile\n"
        "Cycles=120\n"
        "Raster Resolution=256\n",
        [],
    )
    summary = run_phi_raw_qc(raw_path, sample_records=10)

    assert summary.header_ok is False
    assert summary.data_type == "unknown"
    assert summary.metadata["metadata_defaulted"] is True
    assert summary.metadata["header_trusted"] is False
    assert summary.metadata["instrument"] == "unknown"
    assert summary.metadata["polarity"] == "Unknown"
    assert summary.metadata["n_cycles"] == 1
    assert summary.metadata["mass_range_amu"] == [0.0, 0.0]
    assert summary.metadata["image_shape"] == [0, 0]
    assert any("untrusted" in warning.lower() for warning in summary.warnings)
    assert any("defaulted" in warning.lower() for warning in summary.warnings)


@pytest.mark.parametrize(
    "header",
    [
        "Acquire Type=Spectrum\nPolarity=Positive\nCycles=1\nImagePixels=4\nMassCalSlopeInUSecPerSqrtAMU=bad\nSystemEx=TOF-SIMS",
        "Acquire Type=Spectrum\nPolarity=Positive\nCycles=1\nImagePixels=4\nMassCalInterceptInUSec=bad\nSystemEx=TOF-SIMS",
        "Acquire Type=Phased Profile\nImagePixels=4\nCycles=abc\nPolarity=Positive\nSystemEx=TOF-SIMS",
    ],
)
def test_phi_raw_qc_handles_invalid_metadata_values(tmp_path, header):
    bad_raw = _write_sample_raw(tmp_path / "bad_metadata.raw", header, [])
    summary = run_phi_raw_qc(bad_raw, sample_records=10)

    assert summary.header_ok is False
    assert summary.data_type == "unknown"
    assert summary.metadata["metadata_defaulted"] is True
    assert summary.metadata["header_trusted"] is False
    assert any("failed to parse phi raw metadata" in warning.lower() for warning in summary.warnings)


def test_phi_raw_qc_handles_small_file_without_header(tmp_path):
    raw_path = tmp_path / "too_small.raw"
    raw_path.write_bytes(b"Acquire Type=Spectrum\nImagePixels=4\nPolarity=Positive\n")

    summary = run_phi_raw_qc(raw_path, sample_records=10)

    assert summary.sampled_records == 0
    assert summary.valid_event_fraction == 0.0
    assert any("smaller than expected PHI RAW header size" in warning for warning in summary.warnings)


def test_phi_raw_qc_reports_record_alignment_for_misaligned_tail(tmp_path):
    raw_path = _write_sample_raw(
        tmp_path / "misaligned_tail.raw",
        "Acquire Type=Spectrum\nImagePixels=4\nPolarity=Positive\nSystemEx=TOF-SIMS",
        [],
    )
    raw_path.write_bytes(raw_path.read_bytes() + b"\x00")

    summary = run_phi_raw_qc(raw_path, sample_records=10)

    assert summary.record_alignment_ok is False
    assert any("not aligned" in warning.lower() for warning in summary.warnings)


def test_phi_raw_qc_will_warn_if_pixel_coordinates_exceed_image_shape(tmp_path):
    time_word = (0x20 << 26) | 123
    pixel_word = (200 & 0xFF) | ((200 & 0xFF) << 11)
    event_record = struct.pack("<II", time_word, pixel_word)

    raw_path = _write_sample_raw(
        tmp_path / "out_of_bounds.raw",
        "Acquire Type=Spectrum\nImagePixels=4\nPolarity=Positive\nCycles=1\nSystemEx=TOF-SIMS",
        [event_record],
    )

    summary = run_phi_raw_qc(raw_path, sample_records=10)

    assert summary.sampled_records == 1
    assert any("coordinates exceed declared image shape" in warning.lower() for warning in summary.warnings)


def test_phi_raw_qc_supports_mixed_valid_and_invalid_event_records(tmp_path):
    valid_record_1 = struct.pack("<II", (0x20 << 26) | 10, 1 | (2 << 11))
    valid_record_2 = struct.pack("<II", (0x20 << 26) | 11, 3 | (1 << 11))
    invalid_time_status = struct.pack("<II", (0x22 << 26) | 12, 1 | (1 << 11))
    invalid_pixel_word = struct.pack("<II", (0x20 << 26) | 13, 0x02000000)
    raw_path = _write_sample_raw(
        tmp_path / "mixed_events.raw",
        "Acquire Type=Spectrum\nPolarity=Positive\nCycles=1\nImagePixels=4\n",
        [
            valid_record_1,
            valid_record_2,
            invalid_time_status,
            invalid_pixel_word,
        ],
    )

    summary = run_phi_raw_qc(raw_path, sample_records=10)

    assert summary.sampled_records == 4
    assert summary.valid_event_fraction == 0.5


def test_phi_raw_qc_rejects_unapproved_event_parser(monkeypatch, sample_raw_small):
    monkeypatch.setattr(
        "tof_sims_studio.qc.phi_raw_qc.require_modules_approved_for_new_pipeline",
        lambda module_names, **_kwargs: (_ for _ in ()).throw(
            ValueError("event_parser not approved")
        ),
    )
    monkeypatch.setattr(
        "tof_sims_studio.qc.phi_raw_qc.parse_events_numpy",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("events should not be parsed")
        ),
    )

    with pytest.raises(ValueError, match="event_parser not approved"):
        run_phi_raw_qc(sample_raw_small, sample_records=10)
