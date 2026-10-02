"""Isotope spatial co-location corroboration for candidate scoring.

A candidate gains bounded support when a detected isotope satellite peak
(13C / 15N / 18O / 34S / 29Si / 30Si / 37Cl / 81Br) has a correlated ion
image. Absence or anti-correlation never demotes.
"""
import numpy as np
import pytest

from tof_sims_studio.core.analysis.spatial_corroboration import (
    peak_spatial_profiles,
    spatial_correlation,
)
from tof_sims_studio.core.annotation import annotate_peaks
from tof_sims_studio.core.annotation.formula import rank_formula_candidates

_C2H5N2_MASS = 57.03404
_13C_DELTA = 1.003355


def _rank(mass=_C2H5N2_MASS, context_masses=None, context_profiles=None, current=None):
    return rank_formula_candidates(
        mass,
        polarity="positive",
        tolerance_da=0.05,
        max_candidates=12,
        context_peak_masses=context_masses,
        context_spatial_profiles=context_profiles,
        current_spatial_profile=current,
    )


def _candidate(candidates, formula):
    for candidate in candidates:
        if candidate.formula == formula:
            return candidate
    return None


class TestPeakSpatialProfiles:
    def test_profiles_sum_bins_in_window_and_center(self):
        cube = np.arange(1 * 2 * 2 * 5, dtype=np.float64).reshape(1, 2, 2, 5)
        axis = np.array([10.0, 11.0, 12.0, 13.0, 14.0])

        profiles = peak_spatial_profiles(cube, axis, [11.5], 0.6, cycle=0)

        assert len(profiles) == 1
        expected = cube[0][:, :, 1:3].sum(axis=-1).reshape(-1)
        expected -= expected.mean()
        assert np.allclose(profiles[0], expected)

    def test_out_of_range_mass_gives_zero_vector(self):
        cube = np.ones((1, 2, 2, 5))
        axis = np.linspace(10.0, 14.0, 5)

        profiles = peak_spatial_profiles(cube, axis, [999.0], 0.1)

        assert np.all(profiles[0] == 0.0)


class TestSpatialCorrelation:
    def test_identical_profiles_correlate_fully(self):
        vector = np.array([1.0, -2.0, 3.0, -1.0])
        assert spatial_correlation(vector, vector.copy()) == pytest.approx(1.0)

    def test_orthogonal_profiles_score_zero(self):
        a = np.array([1.0, -1.0, 0.0, 0.0])
        b = np.array([0.0, 0.0, 1.0, -1.0])
        assert spatial_correlation(a, b) == pytest.approx(0.0)

    def test_zero_variance_is_no_evidence(self):
        a = np.zeros(8)
        b = np.arange(8, dtype=np.float64)
        assert spatial_correlation(a, b) == 0.0

    def test_anticorrelation_clipped_to_zero(self):
        a = np.array([1.0, -1.0, 2.0, -2.0])
        assert spatial_correlation(a, -a) == 0.0


class TestIsotopeColocationScoring:
    def test_correlated_isotope_partner_boosts_candidate(self):
        rng = np.random.default_rng(3)
        image = rng.normal(size=64)
        base = _candidate(_rank(), "C2H5N2")
        boosted = _candidate(
            _rank(
                context_masses=[_C2H5N2_MASS + _13C_DELTA],
                context_profiles=[image.copy()],
                current=image,
            ),
            "C2H5N2",
        )
        assert base is not None and boosted is not None
        assert boosted.score == pytest.approx(base.score + 0.08, abs=2e-4)
        assert "spatial_isotope_corroborated" in boosted.evidence_tags
        assert any("isotope image correlation" in note for note in boosted.notes)

    def test_uncorrelated_partner_gives_no_boost(self):
        rng = np.random.default_rng(4)
        current = rng.normal(size=64)
        other = rng.normal(size=64)
        base = _candidate(_rank(), "C2H5N2")
        with_partner = _candidate(
            _rank(
                context_masses=[_C2H5N2_MASS + _13C_DELTA],
                context_profiles=[other],
                current=current,
            ),
            "C2H5N2",
        )
        assert with_partner is not None
        assert "spatial_isotope_corroborated" not in with_partner.evidence_tags
        assert with_partner.score <= base.score + 0.08 + 1e-4

    def test_no_profiles_keeps_scores_unchanged(self):
        plain = {c.formula: c.score for c in _rank()}
        masses_only = {
            c.formula: c.score
            for c in _rank(context_masses=[_C2H5N2_MASS + _13C_DELTA])
        }
        boosted = {
            c.formula: c.score
            for c in _rank(
                context_masses=[_C2H5N2_MASS + _13C_DELTA],
                context_profiles=[np.zeros(16)],
                current=np.zeros(16),
            )
        }
        assert plain == masses_only == boosted

    def test_profile_count_mismatch_disables_spatial_evidence(self):
        rng = np.random.default_rng(5)
        image = rng.normal(size=32)
        candidates = _rank(
            context_masses=[_C2H5N2_MASS + _13C_DELTA],
            context_profiles=[image, image],  # misaligned with one context mass
            current=image,
        )
        candidate = _candidate(candidates, "C2H5N2")
        assert candidate is not None
        assert "spatial_isotope_corroborated" not in candidate.evidence_tags

    def test_annotate_peaks_wires_aligned_profiles(self):
        rng = np.random.default_rng(6)
        shared_image = rng.normal(size=64)
        peaks = [
            {"mass": _C2H5N2_MASS, "intensity": 100.0},
            {"mass": _C2H5N2_MASS + _13C_DELTA, "intensity": 5.0},
        ]
        annotated = annotate_peaks(
            peaks,
            polarity="Positive",
            tolerance_da=0.05,
            spatial_profiles=[shared_image, shared_image.copy()],
        )
        first = _candidate(annotated[0].candidates, "C2H5N2")
        assert first is not None
        assert "spatial_isotope_corroborated" in first.evidence_tags

    def test_descending_context_masses_do_not_correlate_candidate_with_itself(self):
        """Regression: context masses are sorted internally, so the spatial
        profiles MUST be reordered to match. Without that, a descending input
        order makes the candidate correlate with its OWN profile (r=1.0)
        instead of the true 13C partner, producing false evidence.

        Setup: candidate at m/z 57.034 (C2H5N2); its 13C satellite at +1.003.
        Provide context in DESCENDING order [partner, self]. The partner's
        profile is uncorrelated noise; the self profile equals ``current``.
        A correct implementation must use the partner profile (r~0), not the
        self profile (r=1.0).
        """
        rng = np.random.default_rng(11)
        current = rng.normal(size=64)
        partner_profile = rng.normal(size=64)  # uncorrelated with current
        self_profile = current.copy()          # identical to current (the trap)

        # Descending: partner mass first, then candidate's own mass.
        descending_masses = [_C2H5N2_MASS + _13C_DELTA, _C2H5N2_MASS]
        descending_profiles = [partner_profile, self_profile]

        candidate = _candidate(
            _rank(
                context_masses=descending_masses,
                context_profiles=descending_profiles,
                current=current,
            ),
            "C2H5N2",
        )
        assert candidate is not None
        # Must NOT report near-perfect correlation (the self-profile trap).
        for note in candidate.notes:
            if "correlation" in note:
                assert "r=1.000" not in note, (
                    f"sort/profile misalignment: candidate correlated with its "
                    f"own image. note={note!r}"
                )
        # The uncorrelated partner gives no boost.
        assert "spatial_isotope_corroborated" not in candidate.evidence_tags


class TestPeakDepthProfiles:
    def test_depth_profiles_sum_over_pixels_per_cycle(self):
        from tof_sims_studio.core.analysis.spatial_corroboration import (
            peak_depth_profiles,
        )

        cube = np.arange(3 * 2 * 2 * 4, dtype=np.float64).reshape(3, 2, 2, 4)
        axis = np.array([10.0, 11.0, 12.0, 13.0])

        profiles = peak_depth_profiles(cube, axis, [11.0], 0.1)

        assert len(profiles) == 1
        expected = cube[:, :, :, 1].sum(axis=(1, 2))
        expected -= expected.mean()
        assert np.allclose(profiles[0], expected)

    def test_out_of_range_mass_gives_cycle_sized_zero_vector(self):
        from tof_sims_studio.core.analysis.spatial_corroboration import (
            peak_depth_profiles,
        )

        cube = np.ones((3, 2, 2, 4))
        axis = np.linspace(10.0, 13.0, 4)

        profiles = peak_depth_profiles(cube, axis, [999.0], 0.1)

        assert profiles[0].shape == (3,)
        assert np.all(profiles[0] == 0.0)


class TestDepthCurveColocation:
    def test_depth_curve_correlation_boosts_with_truthful_note(self):
        rng = np.random.default_rng(8)
        curve = rng.normal(size=12)
        base = _candidate(_rank(), "C2H5N2")
        boosted = _candidate(
            rank_formula_candidates(
                _C2H5N2_MASS,
                polarity="positive",
                tolerance_da=0.05,
                max_candidates=12,
                context_peak_masses=[_C2H5N2_MASS + _13C_DELTA],
                context_spatial_profiles=[curve.copy()],
                current_spatial_profile=curve,
                spatial_evidence_kind="depth-curve",
            ),
            "C2H5N2",
        )
        assert base is not None and boosted is not None
        assert boosted.score == pytest.approx(base.score + 0.08, abs=2e-4)
        assert any(
            "isotope depth-curve correlation" in note for note in boosted.notes
        )
        assert not any("image correlation" in note for note in boosted.notes)

    def test_annotate_peaks_passes_evidence_kind(self):
        rng = np.random.default_rng(9)
        curve = rng.normal(size=10)
        peaks = [
            {"mass": _C2H5N2_MASS, "intensity": 100.0},
            {"mass": _C2H5N2_MASS + _13C_DELTA, "intensity": 5.0},
        ]
        annotated = annotate_peaks(
            peaks,
            polarity="Positive",
            tolerance_da=0.05,
            spatial_profiles=[curve, curve.copy()],
            spatial_evidence_kind="depth-curve",
        )
        first = _candidate(annotated[0].candidates, "C2H5N2")
        assert first is not None
        assert any(
            "isotope depth-curve correlation" in note for note in first.notes
        )
