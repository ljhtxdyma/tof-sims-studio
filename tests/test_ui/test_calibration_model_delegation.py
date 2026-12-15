"""The sqrt mass model has one definition; Qt must not re-implement it."""
import numpy as np
import pytest

from tof_sims_studio.core.annotation.calibration import (
    MassCalibrationFit,
    apply_sqrt_mass_model,
)
from tof_sims_studio.ui.mass_calibration_dialog import MassCalibrationDialog


def _fit(slope: float = 1.000123, intercept: float = -0.000456) -> MassCalibrationFit:
    return MassCalibrationFit(
        sqrt_slope=slope,
        sqrt_intercept=intercept,
        rms_residual_ppm=11.5,
        n_points=5,
        residuals_da=(0.0,),
    )


@pytest.mark.parametrize("observed", [0.0, 12.0, 26.9815, 115.0, 500.0])
def test_shared_model_matches_documented_formula(observed):
    slope, intercept = 1.000123, -0.000456
    expected = max(slope * np.sqrt(max(observed, 0.0)) + intercept, 0.0) ** 2
    assert apply_sqrt_mass_model(slope, intercept, observed) == pytest.approx(expected)


def test_shared_model_clips_negative_mass_and_keeps_scalar_type():
    assert apply_sqrt_mass_model(1.0, 0.0, -5.0) == pytest.approx(0.0)
    assert isinstance(apply_sqrt_mass_model(1.0, 0.0, 10.0), float)


def test_shared_model_accepts_arrays():
    masses = np.array([0.0, 26.9815, 115.0])
    result = apply_sqrt_mass_model(1.000123, -0.000456, masses)
    assert isinstance(result, np.ndarray)
    assert result.shape == masses.shape


def test_fit_apply_delegates_to_shared_model():
    fit = _fit()
    for observed in (0.0, 26.9815, 115.0):
        assert fit.apply(observed) == pytest.approx(
            apply_sqrt_mass_model(fit.sqrt_slope, fit.sqrt_intercept, observed)
        )


def test_dialog_prediction_uses_the_fit_model():
    fit = _fit()
    for observed in (0.0, 26.9815, 115.0):
        assert MassCalibrationDialog._predict_mass(fit, observed) == pytest.approx(
            fit.apply(observed)
        )
