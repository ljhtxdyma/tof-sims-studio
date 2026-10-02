import struct
from pathlib import Path

import numpy as np
import pytest

from tof_sims_studio.config import HEADER_SIZE, RECORD_SIZE
from tof_sims_studio.core.data_model import DatasetMetadata, MassCalibration
from tof_sims_studio.pipeline.peak_annotation import (
    InteractiveAnnotation,
    TotalSpectrumSummary,
    _match_excluded_records,
    annotate_spectrum_summary,
    annotate_total_spectrum,
    build_total_spectrum_summary,
)


def test_excluded_lock_residual_uses_exact_minus_calibrated_convention():
    records = [
        {
            "label": "reference",
            "observed_mass": 10.0,
            "exact_mass": 10.2,
            "uncorrected_error_da": -0.2,
        }
    ]

    without_fit = _match_excluded_records(records)[0]
    with_fit = _match_excluded_records(records, slope=1.0, intercept=0.0)[0]

    assert without_fit["fit_residual_da"] == pytest.approx(0.2)
    assert with_fit["fit_residual_da"] == pytest.approx(0.2)
    assert with_fit["fit_residual_ppm"] > 0.0


def _ion_record(calibration: MassCalibration, mass: float, pixel_word: int = 0) -> bytes:
    tick = int(calibration.mass_to_time_ticks(mass))
    return struct.pack("<II", (0x20 << 26) | tick, pixel_word)


def _write_raw_with_phi_control_records(path: Path) -> Path:
    header = "\n".join(
        [
            "Acquire Type=Spectrum",
            "Polarity=Positive",
            "Raster Resolution=256",
            "SystemEx=nanoTOF3+",
            "Start Mass (amu)=0.0",
            "End Mass (amu)=5.0",
            "MassCalSlopeInUSecPerSqrtAMU=1.0",
            "MassCalInterceptInUSec=0.0",
            "Ion Species=Bi",
        ]
    ).encode("ascii")
    header += b"\x00" * (HEADER_SIZE - len(header))
    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    marker = b"Length_(s):15"
    marker += b" " * ((RECORD_SIZE - len(marker) % RECORD_SIZE) % RECORD_SIZE)

    records = bytearray()
    records.extend(_ion_record(calibration, 1.0))
    records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
    records.extend(_ion_record(calibration, 2.0, (1 << 11) | 1))  # exported guard
    records.extend(_ion_record(calibration, 3.0, (2 << 11) | 2))  # trailer false ion
    records.extend(marker)
    records.extend(struct.pack("<II", 0x20202020, 0x20202020))
    records.extend(struct.pack("<II", 0x866C0005, 0xADAD003C))
    records.extend(struct.pack("<II", 0xADADADAD, 0x00000008))
    records.extend(_ion_record(calibration, 2.5, 0x0007F8FF))  # marker residue
    records.extend(_ion_record(calibration, 4.0, (3 << 11) | 3))
    path.write_bytes(header + records)
    return path


def _empty_summary() -> TotalSpectrumSummary:
    metadata = DatasetMetadata(
        source_path="already-streamed.raw",
        instrument="test",
        polarity="Negative",
        pixel_size_um=1.0,
        image_shape=(1, 1),
        mass_range_amu=(1.0, 2.0),
        n_cycles=1,
        is_depth_profile=False,
        raw_metadata={},
    )
    return TotalSpectrumSummary(
        mass_axis=np.linspace(1.0, 2.0, 100),
        intensity=np.zeros(100, dtype=np.uint64),
        metadata=metadata,
        n_events=0,
    )


def _vendor_asc_total(path: Path) -> int:
    return sum(
        int(parts[2])
        for line in path.read_text(encoding="utf-8").splitlines()
        if len(parts := [part.strip() for part in line.split(",")]) >= 3
    )


def test_build_total_spectrum_excludes_phi_control_records_across_chunks(
    tmp_path, monkeypatch
):
    raw_path = _write_raw_with_phi_control_records(tmp_path / "control_records.raw")
    monkeypatch.setattr(
        "tof_sims_studio.pipeline.peak_annotation.CHUNK_SIZE", 3 * RECORD_SIZE
    )

    summary = build_total_spectrum_summary(raw_path, n_mass_bins=100)

    assert summary.n_events == 3
    assert int(summary.intensity.sum()) == summary.n_events
    assert sorted(summary.intensity[summary.intensity > 0].tolist()) == [1, 1, 1]


def test_annotate_spectrum_summary_accepts_already_streamed_spectrum():
    result = annotate_spectrum_summary(_empty_summary())

    assert isinstance(result, InteractiveAnnotation)
    assert result.polarity == "Negative"
    assert result.peaks == []
    assert result.calibration["status"] == "not_applied"


def test_annotate_total_spectrum_delegates_to_summary_helper(monkeypatch):
    summary = _empty_summary()
    expected = object()
    seen = {}

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.peak_annotation.build_total_spectrum_summary",
        lambda *args, **kwargs: summary,
    )

    def fake_annotate(existing_summary, **kwargs):
        seen["summary"] = existing_summary
        seen["kwargs"] = kwargs
        return expected

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.peak_annotation.annotate_spectrum_summary",
        fake_annotate,
    )

    result = annotate_total_spectrum(
        "not-read.raw",
        polarity="Negative",
        snr=4.0,
        top_n_peaks=7,
        annotate_top_n=5,
        max_candidates_per_peak=2,
    )

    assert result is expected
    assert seen["summary"] is summary
    assert seen["kwargs"] == {
        "polarity": "Negative",
        "snr": 4.0,
        "top_n_peaks": 7,
        "annotate_top_n": 5,
        "max_candidates_per_peak": 2,
        "should_cancel": None,
    }


@pytest.mark.slow
def test_real_008_total_spectrum_matches_vendor_asc_exactly(sample_raw_large):
    asc_path = sample_raw_large.with_name(f"{sample_raw_large.stem}~pb1.asc")
    if not asc_path.exists():
        pytest.skip("TOF-DR ASC reference export not found")

    summary = build_total_spectrum_summary(sample_raw_large, n_mass_bins=500)

    assert summary.n_events == _vendor_asc_total(asc_path)
    assert int(summary.intensity.sum()) == summary.n_events
