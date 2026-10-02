"""GUI wiring: selected-peak derived views integrate over the peak window."""
from __future__ import annotations

import pytest

from tof_sims_studio.ui.main_window import MainWindow


class TestPeakIntegrationMassTolerance:
    def test_explicit_window_drives_center_and_halfwidth(self, qapp):
        mass, tol = MainWindow._peak_integration_mass_tolerance(
            {"mass": 118.055, "lo_mass": 117.997, "hi_mass": 118.133}
        )
        assert mass == pytest.approx(118.065)
        assert tol == pytest.approx(0.068)

    def test_fwhm_derives_window(self, qapp):
        mass, tol = MainWindow._peak_integration_mass_tolerance(
            {"mass": 63.023, "apex_mass": 63.023, "fwhm_da": 0.04}
        )
        assert mass == pytest.approx(63.023)
        assert tol == pytest.approx(0.06)

    def test_windowless_peak_keeps_legacy_tolerance(self, qapp):
        mass, tol = MainWindow._peak_integration_mass_tolerance({"mass": 24.0})
        assert mass == pytest.approx(24.0)
        assert tol == pytest.approx(0.25)
