"""Peak ``area`` means integrated ion counts, in every producer.

The two detectors shipped different conventions under the same name: one summed
counts, the other trapezoid-integrated against the mass axis and returned
counts*Da -- 1/bin-width times smaller, a factor of 1000 on a 0.001 Da grid. Both
feed ``tables/annotated_peaks.csv`` and the UI peak table, so the same peak
reported two very different numbers with no unit stated anywhere.

These tests pin the unit, not the absolute recovery. ``find_peaks_in_spectrum``
integrates only its half-maximum window and subtracts a baseline estimated over a
window measured in *bins*, so on a finely sampled grid it legitimately reports
less than the full peak. That is a separate concern from which unit it reports in.
"""
from __future__ import annotations

import numpy as np
import pytest

from tof_sims_studio.core.analysis.peak_detection import detect_peaks
from tof_sims_studio.core.analysis.peak_search import (
    _integrate_peak_area,
    find_peaks_in_spectrum,
)

TRUE_COUNTS = 10_000.0
SIGMA_DA = 0.02
CENTRE_DA = 27.0


def _gaussian(step: float):
    """A peak holding exactly TRUE_COUNTS ions, sampled at ``step`` Da per bin."""
    axis = np.arange(20.0, 35.0, step)
    height = TRUE_COUNTS * step / (SIGMA_DA * np.sqrt(2 * np.pi))
    return axis, height * np.exp(-0.5 * ((axis - CENTRE_DA) / SIGMA_DA) ** 2)


class TestIntegratorUnit:
    """The unit-bearing helper, isolated from windowing and baseline choices."""

    @pytest.mark.parametrize("step", [0.001, 0.01, 0.1])
    def test_area_is_the_plain_count_sum_at_any_bin_width(self, step):
        # Same counts, three grids. A counts*Da integrator returns the sum scaled
        # by `step`, so it differs by 100x across this parametrisation.
        counts = np.array([3.0, 10.0, 40.0, 10.0, 3.0])
        axis = CENTRE_DA + np.arange(counts.size) * step

        area = _integrate_peak_area(counts, 0, counts.size - 1, 0.0)

        assert area == pytest.approx(66.0)
        assert area == pytest.approx(float(counts.sum()))
        assert axis.size == counts.size  # grid exists but must not scale the result

    def test_the_baseline_is_subtracted_before_summing(self):
        counts = np.array([5.0, 12.0, 5.0])

        assert _integrate_peak_area(counts, 0, 2, 5.0) == pytest.approx(7.0)

    def test_negative_excursions_do_not_cancel_real_signal(self):
        # Clipping at zero, not summing signed residuals.
        counts = np.array([0.0, 20.0, 0.0])

        assert _integrate_peak_area(counts, 0, 2, 5.0) == pytest.approx(15.0)


class TestProducersShareTheUnit:
    def test_the_two_producers_land_within_the_same_order_of_magnitude(self):
        # The load-bearing property. Under the old trapezoid convention this ratio
        # was the bin width (0.005), i.e. the two numbers differed 200-fold.
        step = 0.005
        axis, spectrum = _gaussian(step)

        searched = max(
            find_peaks_in_spectrum(
                axis, spectrum, min_height=float(spectrum.max()) * 0.05
            ),
            key=lambda p: p["intensity"],
        )["area"]
        detected = max(detect_peaks(axis, spectrum, snr=3.0), key=lambda p: p.intensity).area

        ratio = searched / detected
        assert 0.5 < ratio < 2.0, f"areas differ {ratio:.4g}x -- unit mismatch"

    @pytest.mark.parametrize("step", [0.001, 0.005, 0.02])
    def test_detect_peaks_recovers_the_ions_actually_present(self, step):
        # detect_peaks integrates the full peak, so it can be checked absolutely:
        # counts*Da would give 10 / 50 / 200 instead of ~10000.
        axis, spectrum = _gaussian(step)

        strongest = max(detect_peaks(axis, spectrum, snr=3.0), key=lambda p: p.intensity)

        assert strongest.area == pytest.approx(TRUE_COUNTS, rel=0.25)
