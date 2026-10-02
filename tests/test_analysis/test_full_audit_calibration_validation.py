"""Shared fit validation protects Qt, Web, and direct scientific callers alike."""
import numpy as np
import pytest

from tof_sims_studio.core.annotation.calibration import calibration_fit_from_pairs, fit_mass_calibration


def test_same_observed_lock_twice_cannot_produce_a_false_perfect_fit():
    with pytest.raises(ValueError, match="distinct"):
        fit_mass_calibration([27., 27.], [27., 27.])
    with pytest.raises(ValueError, match="distinct"):
        calibration_fit_from_pairs([(27., "Al"), (27., "Al")])


@pytest.mark.parametrize("observed,exact", [([12., 27.], [12., 12.]),
    ([12., 12. + 1e-12], [12., 27.]), ([12., 27.], [12., 12. + 1e-12])])
def test_fit_rejects_indistinguishable_reference_geometry(observed, exact):
    with pytest.raises(ValueError, match="distinct"):
        fit_mass_calibration(observed, exact)


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf, 0., -1.])
@pytest.mark.parametrize("side", ["observed", "exact"])
def test_fit_rejects_nonphysical_mass_values(bad, side):
    observed, exact = [12., 27.], [12., 27.]
    (observed if side == "observed" else exact)[0] = bad
    with pytest.raises(ValueError, match="finite and positive"):
        fit_mass_calibration(observed, exact)


def test_fit_rejects_reversed_mass_relationship():
    with pytest.raises(ValueError, match="positive slope"):
        fit_mass_calibration([12., 27.], [27., 12.])
