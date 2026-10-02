"""The neutral-vs-ion mass convention, pinned in both directions.

Anchors and candidate masses must agree with each other and with TOF-DR's own
calibrated axis, which places peaks at neutral monoisotopic masses. This file
exists so that "fixing" one side without the other -- in either direction --
fails loudly instead of silently shifting every reported ppm error by up to
46 ppm at low mass.
"""
from __future__ import annotations

import pytest

from tof_sims_studio.core.annotation.formula import (
    formula_mass,
    ion_mass_from_neutral_mass,
    rank_formula_candidates,
)
from tof_sims_studio.pipeline.peak_annotation import _lock_mass_table

ELECTRON_DA = 0.000548579909065


class TestElectronMassHelper:
    def test_cation_is_one_electron_lighter(self):
        assert ion_mass_from_neutral_mass(12.0, polarity="positive") == pytest.approx(
            12.0 - ELECTRON_DA, abs=1e-12
        )

    def test_anion_is_one_electron_heavier(self):
        assert ion_mass_from_neutral_mass(12.0, polarity="negative") == pytest.approx(
            12.0 + ELECTRON_DA, abs=1e-12
        )


class TestReferenceMassConvention:
    """Both tables use neutral masses; see ion_mass_from_neutral_mass for why."""

    @pytest.mark.parametrize("polarity", ["Positive", "Negative"])
    def test_lock_mass_anchors_are_neutral_masses(self, polarity):
        anchors = {row["label"]: row["exact_mass"] for row in _lock_mass_table(polarity)}

        assert anchors["12C"] == pytest.approx(12.0, abs=1e-9)
        assert anchors["16O"] == pytest.approx(formula_mass("O"), abs=1e-9)
        assert anchors["28Si"] == pytest.approx(formula_mass("Si"), abs=1e-9)

    @pytest.mark.parametrize(
        ("polarity", "formula"), [("positive", "C3H5"), ("negative", "C2H")]
    )
    def test_candidate_masses_are_neutral_masses(self, polarity, formula):
        neutral = formula_mass(formula)

        candidates = rank_formula_candidates(
            neutral, polarity=polarity, tolerance_da=0.02
        )

        match = next(c for c in candidates if c.formula == formula)
        assert match.exact_mass == pytest.approx(neutral, abs=1e-9)
        # A measurement sitting exactly on the neutral mass must report zero error,
        # not the ~13-46 ppm an electron-corrected reference would produce.
        assert match.mass_error_ppm == pytest.approx(0.0, abs=1e-3)

    def test_anchors_and_candidates_agree_with_each_other(self):
        # The two tables are consumed by one calibration -> assignment chain, so a
        # convention applied to only one of them would bias every reported error.
        anchors = {row["label"]: row["exact_mass"] for row in _lock_mass_table("Positive")}
        candidates = rank_formula_candidates(
            formula_mass("Si"), polarity="positive", tolerance_da=0.02
        )

        silicon = next(c for c in candidates if c.formula in ("Si", "28Si"))
        assert anchors["28Si"] == pytest.approx(silicon.exact_mass, abs=1e-9)
