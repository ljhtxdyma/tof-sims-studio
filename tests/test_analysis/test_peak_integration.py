"""Tests for peak integration and the batch Job-Wizard table."""
from types import SimpleNamespace

import numpy as np
import pytest

from tof_sims_studio.core.analysis.peak_integration import (
    BatchIntegrationTable,
    PeakWindow,
    batch_integrate_peaks,
    consensus_peak_windows,
    cross_sample_comparison,
    integrate_peak,
    integrate_peaks,
    normalize_batch_table,
)


class TestIntegratePeak:
    def test_sums_within_bounds_inclusive(self):
        axis = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
        spec = np.array([10.0, 20.0, 30.0, 40.0, 50.0])
        assert integrate_peak(axis, spec, 2.0, 4.0) == 90.0

    def test_out_of_range_is_zero(self):
        axis = np.array([1.0, 2.0, 3.0])
        spec = np.array([10.0, 20.0, 30.0])
        assert integrate_peak(axis, spec, 10.0, 20.0) == 0.0


class TestIntegratePeaks:
    def test_returns_counts_per_window(self):
        axis = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
        spec = np.array([10.0, 20.0, 30.0, 40.0, 50.0])
        peaks = [PeakWindow("A", 1.0, 2.0), PeakWindow("B", 4.0, 5.0)]
        rows = integrate_peaks(axis, spec, peaks)
        assert [r["label"] for r in rows] == ["A", "B"]
        assert rows[0]["counts"] == 30.0
        assert rows[1]["counts"] == 90.0


class TestBatchIntegratePeaks:
    def test_builds_table_over_files(self):
        axis = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
        specs = {
            "a.raw": np.array([1.0, 1.0, 1.0, 1.0, 1.0]),
            "b.raw": np.array([0.0, 0.0, 5.0, 0.0, 0.0]),
        }

        def summarizer(path):
            return SimpleNamespace(mass_axis=axis, intensity=specs[str(path)])

        peaks = [PeakWindow("mid", 2.5, 3.5)]
        table = batch_integrate_peaks(["a.raw", "b.raw"], peaks, summarizer=summarizer)
        assert isinstance(table, BatchIntegrationTable)
        assert table.peak_labels == ("mid",)
        by_file = {row["file"]: row["mid"] for row in table.rows}
        assert by_file["a.raw"] == 1.0
        assert by_file["b.raw"] == 5.0

    def test_to_csv_writes_header_and_rows(self, tmp_path):
        axis = np.array([1.0, 2.0, 3.0])

        def summarizer(path):
            return SimpleNamespace(mass_axis=axis, intensity=np.array([2.0, 2.0, 2.0]))

        table = batch_integrate_peaks(
            ["x.raw"], [PeakWindow("p1", 1.0, 3.0)], summarizer=summarizer
        )
        out = tmp_path / "batch.csv"
        table.to_csv(out)
        text = out.read_text(encoding="utf-8")
        assert "file" in text and "p1" in text
        assert "x.raw" in text


class TestConsensusPeakWindows:
    def test_clusters_nearby_masses(self):
        windows = consensus_peak_windows([27.0, 27.05, 69.0], tolerance=0.2)
        assert len(windows) == 2
        centers = sorted(round((w.low + w.high) / 2, 3) for w in windows)
        assert centers[0] == pytest.approx(27.025, abs=1e-3)
        assert centers[1] == pytest.approx(69.0, abs=1e-3)

    def test_window_half_width_matches_tolerance(self):
        (window,) = consensus_peak_windows([50.0], tolerance=0.3)
        assert window.low == pytest.approx(49.7)
        assert window.high == pytest.approx(50.3)


class TestNormalizeBatchTable:
    def test_rows_normalized_to_fraction_of_total(self):
        table = BatchIntegrationTable(
            peak_labels=("p1", "p2"),
            rows=({"file": "a", "p1": 1.0, "p2": 3.0},),
        )
        out = normalize_batch_table(table)
        assert out.rows[0]["p1"] == pytest.approx(0.25)
        assert out.rows[0]["p2"] == pytest.approx(0.75)

    def test_zero_total_row_stays_zero(self):
        table = BatchIntegrationTable(
            peak_labels=("p1",), rows=({"file": "a", "p1": 0.0},)
        )
        out = normalize_batch_table(table)
        assert out.rows[0]["p1"] == 0.0


class TestCrossSampleComparison:
    def test_builds_normalized_comparison_matrix(self):
        axis = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
        specs = {
            "a": np.array([0.0, 0.0, 10.0, 0.0, 0.0]),
            "b": np.array([0.0, 4.0, 0.0, 0.0, 6.0]),
        }

        def summarizer(path):
            return SimpleNamespace(mass_axis=axis, intensity=specs[str(path)])

        def detector(mass_axis, intensity, top_n_peaks=15):
            return [{"mass": float(mass_axis[i])} for i in np.nonzero(intensity)[0]]

        table = cross_sample_comparison(
            ["a", "b"], tolerance=0.2, summarizer=summarizer, detector=detector
        )
        by_file = {row["file"]: row for row in table.rows}
        assert by_file["a"]["m/z 3.000"] == pytest.approx(1.0)
        assert by_file["b"]["m/z 2.000"] == pytest.approx(0.4)
        assert by_file["b"]["m/z 5.000"] == pytest.approx(0.6)


def test_cross_sample_default_detector_uses_new_engine():
    """With no detector injected, the new noise-aware detect_peaks engine drives
    the consensus peak list (a clean m/z 50 peak is found)."""
    import numpy as np
    from types import SimpleNamespace

    from tof_sims_studio.core.analysis.peak_integration import cross_sample_comparison

    x = np.linspace(40.0, 60.0, 40000)
    y = np.full_like(x, 2.0) + 1000.0 * np.exp(-0.5 * ((x - 50.0) / (0.012 / 2.3548)) ** 2)
    summary = SimpleNamespace(mass_axis=x, intensity=y)

    table = cross_sample_comparison(
        ["a"], tolerance=0.2, summarizer=lambda _p: summary, normalize=False
    )
    assert any("50.0" in label for label in table.peak_labels), table.peak_labels
