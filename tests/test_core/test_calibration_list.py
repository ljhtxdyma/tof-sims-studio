"""Portable calibration list: JSON round-trip, validation, re-locking."""
import json

import numpy as np
import pytest

from tof_sims_studio.core.annotation.calibration import (
    calibration_fit_from_pairs,
    fit_mass_calibration,
)
from tof_sims_studio.core.annotation.calibration_list import (
    SCHEMA_VERSION,
    load_calibration_list,
    save_calibration_list,
    snap_observed_mass,
)
from tof_sims_studio.core.annotation.formula import formula_mass


def test_save_load_round_trip(tmp_path):
    path = tmp_path / "calib.json"
    fit = calibration_fit_from_pairs([(27.9, "Si"), (69.9, "Ga")])

    save_calibration_list(
        path,
        [(27.9, "Si"), (69.9, "Ga")],
        sqrt_slope=fit.sqrt_slope,
        sqrt_intercept=fit.sqrt_intercept,
        source="009_TOF_Pos.raw",
    )

    loaded = load_calibration_list(path)
    assert [entry.formula for entry in loaded.entries] == ["Si", "Ga"]
    assert loaded.entries[0].observed_mass == pytest.approx(27.9)
    assert loaded.entries[0].exact_mass == pytest.approx(formula_mass("Si"))
    assert loaded.sqrt_slope == pytest.approx(fit.sqrt_slope)
    assert loaded.sqrt_intercept == pytest.approx(fit.sqrt_intercept)
    assert loaded.source == "009_TOF_Pos.raw"


def test_save_rejects_fewer_than_two_references(tmp_path):
    with pytest.raises(ValueError, match="at least two"):
        save_calibration_list(tmp_path / "one.json", [(27.9, "Si")])


def test_load_rejects_unknown_schema_version(tmp_path):
    path = tmp_path / "future.json"
    path.write_text(
        json.dumps({"schema_version": SCHEMA_VERSION + 1, "references": []}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="schema version"):
        load_calibration_list(path)


def test_load_rejects_bad_masses(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": SCHEMA_VERSION,
                "references": [
                    {"formula": "Si", "observed_mass": -1.0, "exact_mass": 27.9},
                    {"formula": "Ga", "observed_mass": 69.9, "exact_mass": 68.9},
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="reference 1"):
        load_calibration_list(path)


def test_snap_observed_mass_locks_onto_local_maximum():
    axis = np.linspace(26.5, 27.5, 1001)
    counts = np.zeros_like(axis)
    counts[np.argmin(abs(axis - 26.982))] = 5000.0

    snapped = snap_observed_mass(axis, counts, 26.95)

    assert snapped == pytest.approx(26.982, abs=0.002)


def test_snap_observed_mass_keeps_target_when_no_peak_nearby():
    axis = np.linspace(0.0, 10.0, 101)
    counts = np.zeros_like(axis)

    assert snap_observed_mass(axis, counts, 42.0) == 42.0
    assert snap_observed_mass([], [], 27.9) == 27.9


def test_fit_reports_pearson_correlation():
    fit = fit_mass_calibration([27.9, 69.9, 138.9], [27.977, 69.925, 138.806])

    assert fit.correlation > 0.999999
    # A visibly scattered fit still reports a finite, bounded coefficient.
    noisy = fit_mass_calibration([10.0, 50.0, 100.0], [10.5, 49.0, 101.0])
    assert -1.0 <= noisy.correlation <= 1.0
