"""Cooperative cancellation checkpoints for the annotation/batch pipelines."""
from __future__ import annotations

import numpy as np
import pytest

from tof_sims_studio.core.annotation.formula import annotate_peaks
from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.data_model import DatasetMetadata
from tof_sims_studio.pipeline.batch import run_batch_auto_analysis
from tof_sims_studio.pipeline.peak_annotation import (
    TotalSpectrumSummary,
    annotate_spectrum_summary,
)


def _summary() -> TotalSpectrumSummary:
    mass_axis = np.linspace(2.0, 150.0, 2000)
    intensity = np.zeros_like(mass_axis)
    intensity[500] = 1000.0
    metadata = DatasetMetadata(
        source_path="synthetic.raw",
        instrument="test",
        polarity="Positive",
        pixel_size_um=1.0,
        image_shape=(1, 1),
        mass_range_amu=(2.0, 150.0),
        n_cycles=1,
        is_depth_profile=False,
        raw_metadata={},
    )
    return TotalSpectrumSummary(
        mass_axis=mass_axis, intensity=intensity, metadata=metadata, n_events=1000
    )


def test_annotate_peaks_polls_cancel_hook_per_peak():
    peaks = [{"mass": 27.0, "intensity": 100.0, "index": i} for i in range(3)]

    with pytest.raises(AnalysisCancelled):
        annotate_peaks(peaks, polarity="Positive", should_cancel=lambda: True)


def test_annotate_peaks_runs_to_completion_when_not_cancelled():
    peaks = [{"mass": 26.9815, "intensity": 100.0, "index": 10}]

    annotated = annotate_peaks(
        peaks, polarity="Positive", should_cancel=lambda: False
    )

    assert len(annotated) == 1


def test_annotate_spectrum_summary_honours_cancel_hook():
    with pytest.raises(AnalysisCancelled):
        annotate_spectrum_summary(_summary(), should_cancel=lambda: True)


def test_annotate_spectrum_summary_completes_when_not_cancelled():
    result = annotate_spectrum_summary(_summary(), should_cancel=lambda: False)

    assert result.polarity == "Positive"


def test_batch_analysis_cancels_before_first_file(tmp_path):
    fake_raw = tmp_path / "fake.raw"
    fake_raw.write_bytes(b"\x00" * 64)

    with pytest.raises(AnalysisCancelled):
        run_batch_auto_analysis(
            [tmp_path], output_root=tmp_path / "out", should_cancel=lambda: True
        )


def test_run_auto_analysis_cancelled_after_qc(sample_raw_small, tmp_path):
    """A real RAW proves the checkpoint fires between QC and package writing."""
    from tof_sims_studio.pipeline.auto_analyze import run_auto_analysis

    with pytest.raises(AnalysisCancelled):
        run_auto_analysis(
            sample_raw_small,
            output_root=tmp_path,
            should_cancel=lambda: True,
        )
    # No partial package may be left behind claiming completion.
    assert list(tmp_path.glob("analysis_*")) == []
