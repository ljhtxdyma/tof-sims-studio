"""Cross-peak series corroboration for formula candidate scoring.

A candidate gains bounded support (never a demotion) when another detected
peak sits at the partner mass of a characteristic relationship: CH2 / H2O
homologous steps for organics, Na-H / K-H adduct exchange for positive-mode
organics, and O / OH steps for oxide clusters.
"""
import pytest

from tof_sims_studio.core.annotation import annotate_peaks
from tof_sims_studio.core.annotation.formula import rank_formula_candidates

_C2H5N2_MASS = 57.03404  # C2H5N2+ exact mass region
_CH2 = 14.01565
_H2O = 18.01056
_NA_H = 21.98194
_O = 15.99491


def _candidate(candidates, formula):
    for candidate in candidates:
        if candidate.formula == formula:
            return candidate
    return None


def _rank(context=None, polarity="positive", mass=_C2H5N2_MASS):
    return rank_formula_candidates(
        mass,
        polarity=polarity,
        tolerance_da=0.05,
        max_candidates=12,
        context_peak_masses=context,
    )


def test_ch2_partner_boosts_fragment_candidate():
    base = _candidate(_rank(), "C2H5N2")
    with_partner = _candidate(_rank(context=[_C2H5N2_MASS + _CH2]), "C2H5N2")
    assert base is not None and with_partner is not None
    assert with_partner.score == pytest.approx(base.score + 0.05, abs=2e-4)
    assert "series_corroborated" in with_partner.evidence_tags
    assert "series_corroborated" not in base.evidence_tags
    assert any(
        "series partner CH2" in note for note in with_partner.notes
    )


def test_na_h_partner_applies_to_positive_mode_only():
    partner_mass = _C2H5N2_MASS + _NA_H
    pos_base = _candidate(_rank(polarity="positive"), "C2H5N2")
    pos_with = _candidate(_rank(context=[partner_mass], polarity="positive"), "C2H5N2")
    neg_base = _candidate(_rank(polarity="negative"), "C2H5N2")
    neg_with = _candidate(_rank(context=[partner_mass], polarity="negative"), "C2H5N2")
    assert pos_base is not None and pos_with is not None
    assert pos_with.score == pytest.approx(pos_base.score + 0.05, abs=2e-4)
    if neg_base is not None and neg_with is not None:
        assert neg_with.score == neg_base.score
        assert "series_corroborated" not in neg_with.evidence_tags


def test_partner_outside_tolerance_does_not_boost():
    base = _candidate(_rank(), "C2H5N2")
    far = _candidate(_rank(context=[_C2H5N2_MASS + _CH2 + 0.2]), "C2H5N2")
    assert far is not None
    assert far.score == base.score
    assert "series_corroborated" not in far.evidence_tags


def test_empty_context_matches_no_context():
    plain = {c.formula: c.score for c in _rank()}
    empty = {c.formula: c.score for c in _rank(context=[])}
    assert plain == empty


def test_multiple_partners_saturate_below_weight_cap():
    context = [
        _C2H5N2_MASS + _CH2,
        _C2H5N2_MASS + _H2O,
        _C2H5N2_MASS + _NA_H,
    ]
    base = _candidate(_rank(), "C2H5N2")
    boosted = _candidate(_rank(context=context), "C2H5N2")
    # 3 distinct spacings -> corroboration 1 - 0.5**3 = 0.875 -> lift 0.0875
    assert boosted.score == pytest.approx(base.score + 0.0875, abs=2e-4)


def test_oxide_partner_supports_cluster_candidate():
    mass = 2 * 26.98153853 + 15.99491462  # Al2O region
    candidates = _rank(mass=mass)
    oxide = next(
        (c for c in candidates if "O" in c.formula and c.family == "oxide_hydroxide_cluster"),
        None,
    )
    assert oxide is not None
    with_partner = _rank(mass=mass, context=[oxide.exact_mass + _O])
    boosted = _candidate(with_partner, oxide.formula)
    assert boosted is not None
    assert "series_corroborated" in boosted.evidence_tags
    assert any("series partner O" in note for note in boosted.notes)


def test_annotate_peaks_passes_full_peak_list_as_context():
    peaks = [
        {"mass": _C2H5N2_MASS, "intensity": 100.0},
        {"mass": _C2H5N2_MASS + _CH2, "intensity": 80.0},
    ]
    annotated = annotate_peaks(peaks, polarity="Positive", tolerance_da=0.05)
    first = _candidate(annotated[0].candidates, "C2H5N2")
    assert first is not None
    assert "series_corroborated" in first.evidence_tags
