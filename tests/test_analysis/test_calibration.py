"""Tests for interactive multi-point mass calibration fitting."""
import numpy as np
import pytest

from tof_sims_studio.core.annotation.calibration import (
    MassCalibrationFit,
    calibration_fit_from_pairs,
    fit_mass_calibration,
)
from tof_sims_studio.core.annotation.formula import formula_mass


class TestFitMassCalibration:
    def test_perfect_pairs_give_identity(self):
        """observed == exact -> slope 1, intercept 0, ~zero residual."""
        masses = [12.0, 27.0, 69.0, 115.0]
        fit = fit_mass_calibration(masses, masses)
        assert isinstance(fit, MassCalibrationFit)
        assert fit.sqrt_slope == pytest.approx(1.0, abs=1e-6)
        assert fit.sqrt_intercept == pytest.approx(0.0, abs=1e-6)
        assert fit.rms_residual_ppm == pytest.approx(0.0, abs=1e-3)
        assert fit.n_points == 4

    def test_apply_recovers_exact_from_observed(self):
        """A known sqrt-domain distortion is inverted by apply()."""
        exact = np.array([12.0, 28.0, 69.0, 140.0])
        # Introduce a sqrt-domain affine distortion: sqrt(obs) = a*sqrt(exact)+b
        a, b = 1.0 / 1.02, 0.05
        observed = (a * np.sqrt(exact) + b) ** 2
        fit = fit_mass_calibration(observed, exact)
        recovered = np.array([fit.apply(m) for m in observed])
        assert np.allclose(recovered, exact, atol=1e-3)
        assert fit.rms_residual_ppm < 1.0

    def test_requires_at_least_two_points(self):
        with pytest.raises(ValueError):
            fit_mass_calibration([12.0], [12.0])

    def test_rejects_mismatched_lengths(self):
        with pytest.raises(ValueError):
            fit_mass_calibration([12.0, 27.0], [12.0])


class TestCalibrationFitFromPairs:
    def test_resolves_formula_exact_masses(self):
        pairs = [
            (formula_mass("Si"), "Si"),
            (formula_mass("Ga"), "Ga"),
            (formula_mass("In"), "In"),
        ]
        fit = calibration_fit_from_pairs(pairs)
        assert fit.n_points == 3
        assert fit.rms_residual_ppm < 1e-3
        assert [reference.formula for reference in fit.references] == [
            "Si",
            "Ga",
            "In",
        ]
        assert all(
            reference.calibrated_mass == pytest.approx(reference.exact_mass)
            for reference in fit.references
        )
        assert fit.max_abs_residual_ppm < 1e-3
        assert fit.reference_mass_range == pytest.approx(
            (formula_mass("Si"), formula_mass("In"))
        )

    def test_fit_retains_each_reference_and_residual_convention(self):
        fit = fit_mass_calibration(
            [11.9, 27.2, 68.8],
            [12.0, 27.0, 69.0],
            labels=["C", "Al", "Ga"],
        )

        assert len(fit.references) == 3
        for reference, residual in zip(
            fit.references, fit.residuals_da, strict=True
        ):
            assert reference.residual_da == pytest.approx(residual)
            assert reference.residual_da == pytest.approx(
                reference.exact_mass - reference.calibrated_mass
            )

    def test_skips_blank_rows_and_requires_two(self):
        with pytest.raises(ValueError):
            calibration_fit_from_pairs([(27.0, "Al"), (0.0, ""), (50.0, "   ")])
