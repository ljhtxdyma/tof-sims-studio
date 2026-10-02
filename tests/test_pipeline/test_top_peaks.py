"""End-to-end top-peak reporting from a TOF-DR ASC export."""
from __future__ import annotations

import csv

import numpy as np
import pytest

from tof_sims_studio.pipeline.top_peaks import (
    format_top_peaks_table,
    top_peaks_from_asc,
    top_peaks_from_spectrum,
    write_top_peaks_csv,
)

# Real singly-charged fragments, so a wrong polarity or a broken axis shows up as
# a nonsense assignment rather than a silently plausible one.
_PEAKS = ((27.0229, 400), (41.0386, 900), (55.0542, 300))


def _write_synthetic_asc(path, peaks=_PEAKS, width=0.0025, n=61):
    rows = []
    channel = 10_000
    for centre, height in peaks:
        offsets = np.linspace(-3.0, 3.0, n)
        masses = centre + offsets * width
        counts = np.rint(height * np.exp(-0.5 * offsets**2)).astype(int)
        for mass, count in zip(masses, counts):
            if count > 0:
                rows.append((channel, float(mass), int(count)))
                channel += 1
        channel += 500
    path.write_text(
        "".join(f"{ch:8d},{m:15.7f},{c:7d}\n" for ch, m, c in rows), encoding="ascii"
    )
    return rows


class TestTopPeaksFromAsc:
    def test_reports_the_strongest_peaks_at_the_right_masses(self, tmp_path):
        path = tmp_path / "001_Pos_1_Synthetic~pb1.asc"
        _write_synthetic_asc(path)

        report = top_peaks_from_asc(path, top_n=3)

        assert [p.rank for p in report.peaks] == [1, 2, 3]
        masses = [p.mass for p in report.peaks]
        assert masses[0] == pytest.approx(41.0386, abs=0.01)
        assert masses[1] == pytest.approx(27.0229, abs=0.01)
        assert masses[2] == pytest.approx(55.0542, abs=0.01)

    def test_shape_metrics_survive_the_annotation_round_trip(self, tmp_path):
        # InteractiveAnnotation.peaks drops area/FWHM/S-N; the report must take
        # them from the PeakList instead of silently reporting zeros. Asserting
        # ">0" is not enough -- a scaled or unit-swapped value passes that -- so
        # every metric is checked against what the synthetic input implies.
        path = tmp_path / "001_Pos_1_Synthetic~pb1.asc"
        rows = _write_synthetic_asc(path)

        report = top_peaks_from_asc(path, top_n=3)

        counts_by_centre = {
            centre: sum(c for _ch, m, c in rows if abs(m - centre) < 0.05)
            for centre, _height in _PEAKS
        }
        theoretical_fwhm = 2.35482 * 0.0025      # width used by _write_synthetic_asc

        for peak in report.peaks:
            centre = min(counts_by_centre, key=lambda c: abs(c - peak.mass))
            expected_counts = counts_by_centre[centre]
            expected_apex = dict(_PEAKS)[centre]

            # Area is the integral, so it must recover the counts actually written.
            assert peak.area == pytest.approx(expected_counts, rel=0.35)
            # Apex height is per-bin and therefore grid-dependent, so anchor it
            # to the binned spectrum itself rather than to the written apex --
            # a relative bound alone cannot catch a uniform scale error.
            assert expected_apex <= peak.intensity <= expected_counts
            # FWHM must stay the same order as the Gaussian that produced it.
            assert theoretical_fwhm * 0.5 < peak.fwhm_da < theoretical_fwhm * 2.0
            # Resolution is defined as m/FWHM; a mutated FWHM breaks the identity.
            assert peak.resolution == pytest.approx(peak.mass / peak.fwhm_da, rel=1e-6)

    def test_vendor_calibrated_axis_is_not_recalibrated_by_default(self, tmp_path):
        path = tmp_path / "001_Pos_1_Synthetic~pb1.asc"
        _write_synthetic_asc(path)

        report = top_peaks_from_asc(path, top_n=3)

        assert report.calibration_status == "skipped"

    def test_polarity_comes_from_the_filename_but_a_request_wins(self, tmp_path):
        path = tmp_path / "002_Neg_1_Synthetic~pb1.asc"
        _write_synthetic_asc(path)

        inferred = top_peaks_from_asc(path, top_n=1)
        assert inferred.polarity == "Negative"
        assert inferred.polarity_source == "filename"

        forced = top_peaks_from_asc(path, top_n=1, polarity="positive")
        assert forced.polarity == "Positive"
        assert forced.polarity_source == "requested"

    def test_rejects_an_unknown_polarity(self, tmp_path):
        path = tmp_path / "003_Synthetic~pb1.asc"
        _write_synthetic_asc(path)

        with pytest.raises(ValueError, match="polarity"):
            top_peaks_from_asc(path, polarity="sideways")

    def test_top_n_bounds_the_report_not_the_detection(self, tmp_path):
        path = tmp_path / "001_Pos_1_Synthetic~pb1.asc"
        _write_synthetic_asc(path)

        report = top_peaks_from_asc(path, top_n=1)

        assert len(report.peaks) == 1
        assert report.n_detected >= 3


class TestTopPeakOutputs:
    def test_csv_has_one_row_per_ranked_peak(self, tmp_path):
        path = tmp_path / "001_Pos_1_Synthetic~pb1.asc"
        _write_synthetic_asc(path)
        report = top_peaks_from_asc(path, top_n=3)

        out = write_top_peaks_csv(report, tmp_path / "out" / "top_peaks.csv")

        with out.open(encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        assert [row["rank"] for row in rows] == ["1", "2", "3"]
        assert float(rows[0]["mass_mz"]) == pytest.approx(41.0386, abs=0.01)
        assert float(rows[0]["intensity_counts"]) > 0

    def test_table_lists_every_ranked_peak(self, tmp_path):
        path = tmp_path / "001_Pos_1_Synthetic~pb1.asc"
        _write_synthetic_asc(path)
        report = top_peaks_from_asc(path, top_n=3)

        table = format_top_peaks_table(report)

        lines = table.splitlines()
        # header + rule + one line per ranked peak
        assert len(lines) == 2 + len(report.peaks)
        assert "m/z" in lines[0]
        assert lines[-1].strip().startswith(str(len(report.peaks)))


class TestTopPeaksFromSpectrum:
    def test_reported_apex_matches_the_binned_spectrum(self, tmp_path):
        # An absolute anchor: the strongest reported peak must carry the actual
        # maximum of the spectrum the reader produced. Bounds relative to the
        # input alone survive a uniform scale error on the intensity column.
        from tof_sims_studio.core.io.tofdr_asc_spectrum import read_tofdr_asc_spectrum

        path = tmp_path / "001_Pos_1_Synthetic~pb1.asc"
        _write_synthetic_asc(path)
        spectrum = read_tofdr_asc_spectrum(path)

        report = top_peaks_from_asc(path, top_n=1)

        # Detection measures the apex on a lightly smoothed trace, which costs
        # about 23% of the height here, so the reported apex sits below the raw
        # maximum -- but never by the margin a scale error would introduce.
        raw_max = float(spectrum.intensity.max())
        assert 0.6 * raw_max <= report.peaks[0].intensity <= raw_max

    def test_accepts_an_in_memory_spectrum(self):
        mass_axis = np.linspace(20.0, 60.0, 40_001)
        intensity = np.zeros_like(mass_axis)
        for centre, height in _PEAKS:
            intensity += height * np.exp(-0.5 * ((mass_axis - centre) / 0.004) ** 2)

        report = top_peaks_from_spectrum(
            mass_axis, intensity, source_path="memory", polarity="positive", top_n=2
        )

        assert report.polarity == "Positive"
        assert report.polarity_source == "requested"
        assert report.peaks[0].mass == pytest.approx(41.0386, abs=0.01)
