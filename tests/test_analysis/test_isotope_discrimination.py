"""Isotope-pattern discrimination: a strong M+2 fingerprints the heavy element.

A peak with an M+2 companion at +1.998 Da fingerprints its heavy element by the
ratio (Cu 0.45, Cl 0.32, Br 0.97). The annotator must (a) detect it, (b) generate
the matching metal/halogen candidate, and (c) rank it above carbon-only formulas
that cannot explain the observed M+2 -- while NOT injecting a heavy element into
clean CHNO peaks that have no such companion.
"""
import numpy as np

from tof_sims_studio.core.annotation.formula import rank_formula_candidates
from tof_sims_studio.core.annotation.isotope_pattern import detect_heavy_isotope_elements


def _gauss(x, mu, amp, fwhm=0.012):
    sigma = fwhm / 2.3548200450309493
    return amp * np.exp(-0.5 * ((x - mu) / sigma) ** 2)


def _spectrum(lo, hi, peaks):
    x = np.linspace(lo, hi, int((hi - lo) * 40000))
    y = np.full_like(x, 2.0)
    for mu, amp in peaks:
        y += _gauss(x, mu, amp)
    return x, y


def test_detect_cu_from_m2_ratio():
    # Cu: 65Cu/63Cu = 0.45 at +1.998 Da
    x, y = _spectrum(112.0, 120.0, [(114.936, 1000), (114.936 + 1.9982, 450)])
    elems = detect_heavy_isotope_elements(114.936, x, y)
    assert any(el == "Cu" for el, _ in elems), elems


def test_detect_cl_from_m2_ratio():
    x, y = _spectrum(33.0, 40.0, [(34.969, 1000), (34.969 + 1.9970, 320)])
    elems = detect_heavy_isotope_elements(34.969, x, y)
    assert any(el == "Cl" for el, _ in elems), elems


def test_no_heavy_element_for_clean_chno_peak():
    # A pure CHNO peak: only a small ~2% 13C M+1, no M+2 companion.
    x, y = _spectrum(40.0, 48.0, [(43.0184, 1000), (43.0184 + 1.00336, 30)])
    assert detect_heavy_isotope_elements(43.0184, x, y) == []


def test_cu_candidate_generated_and_ranked_top():
    x, y = _spectrum(112.0, 120.0, [(114.936, 1000), (114.936 + 1.9982, 450)])
    cands = rank_formula_candidates(
        114.936, polarity="negative", tolerance_da=0.02, mass_axis=x, spectrum=y,
        max_candidates=5,
    )
    assert cands, "expected candidates"
    assert any("Cu" in c.formula for c in cands[:2]), [c.formula for c in cands]


def test_clean_chno_peak_not_given_metal(qtbot=None):
    x, y = _spectrum(40.0, 48.0, [(43.0184, 1000), (43.0184 + 1.00336, 30)])
    cands = rank_formula_candidates(
        43.0184, polarity="negative", tolerance_da=0.02, mass_axis=x, spectrum=y,
        max_candidates=5,
    )
    top = cands[0].formula
    assert "Cu" not in top and "Cl" not in top and "Br" not in top, top


# --- Two-atom halogen signatures require M+4 confirmation (false-positive guard) ---
# A lone unrelated ion ~+1.998 Da away mimics the Cl2/Br2 M+2 ratio but has no
# M+4 companion. A genuine Cl2 (M+2 0.64) MUST also show M+4 ~0.10; Br2 (M+2 1.95)
# MUST show M+4 ~0.95. Without M+4, the 2-atom call is a false positive that floods
# the candidate list with high-confidence Cl2.../Br2... formulas (real CHNO peaks
# at m/z 206.996 / 250.975 in the official negative.pk were mislabelled this way).
_D2 = 1.9978


def test_cl2_without_m4_is_not_detected():
    # M+2 at the Cl2 ratio (0.64) but NO M+4 -> a coincidental neighbour, not Cl2.
    x, y = _spectrum(204.0, 214.0, [(206.996, 1000), (206.996 + _D2, 640)])
    elems = detect_heavy_isotope_elements(206.996, x, y)
    assert not any(el == "Cl" and n == 2 for el, n in elems), elems


def test_cl2_with_m4_is_detected():
    # Genuine Cl2: M+2 0.64 AND M+4 0.10 both present.
    x, y = _spectrum(
        204.0, 214.0,
        [(206.996, 1000), (206.996 + _D2, 640), (206.996 + 2 * _D2, 102)],
    )
    elems = detect_heavy_isotope_elements(206.996, x, y)
    assert any(el == "Cl" and n == 2 for el, n in elems), elems


def test_overlapping_neighbor_not_scored_as_failed_isotope():
    # C5H at m/z 61.008: its 13C M+1 (~5.5%) position coincides with a much larger
    # unrelated ion (~15x the parent). A satellite cannot exceed its parent, so
    # this is a coincidental overlap, NOT evidence against C5H -- the isotope score
    # must not collapse to ~0 (which would let a 0-carbon formula with far worse
    # mass accuracy win).
    from tof_sims_studio.core.annotation.formula import _estimate_isotope_evidence

    x, y = _spectrum(58.0, 65.0, [(61.008, 100), (61.008 + 1.00336, 1500)])
    ev = _estimate_isotope_evidence(
        "C5H", 61.008, mass_axis=x, spectrum=y, tolerance_da=0.02
    )
    assert ev is None or ev.score > 0.5, (ev.score if ev else None)


# --- Isotope-satellite labelling: a weak peak that is the 13C M+1 or 65Cu/37Cl/81Br
# M+2 of a stronger parent is the parent's isotope, not its own organic formula. ---
def test_13c_satellite_is_relabelled_to_parent():
    from tof_sims_studio.core.annotation.isotope_pattern import label_isotope_satellites
    peaks = [
        {"mass": 61.008, "intensity": 1000.0, "formula": "C5H", "ion_label": "C5H-"},
        # +1.00336, 55 counts ~= 5 * 1.07% of parent -> the 13C satellite of C5H
        {"mass": 61.008 + 1.00336, "intensity": 55.0, "formula": "C2H3N2O", "ion_label": "C2H3N2O-"},
    ]
    out = label_isotope_satellites(peaks)
    assert out[1].get("isotope_of") == "C5H", out[1]


def test_65cu_satellite_is_relabelled_to_cu():
    from tof_sims_studio.core.annotation.isotope_pattern import label_isotope_satellites
    peaks = [
        {"mass": 62.929, "intensity": 1000.0, "formula": "Cu", "ion_label": "Cu+"},
        # +1.998, 446 counts ~= 44.6% (65Cu) -> the 65Cu satellite of Cu
        {"mass": 62.929 + 1.9982, "intensity": 446.0, "formula": "Si2", "ion_label": "Si2+"},
    ]
    out = label_isotope_satellites(peaks)
    assert out[1].get("isotope_of") == "Cu", out[1]
    assert out[1].get("satellite_label") == "65Cu", out[1]


def test_independent_peak_not_mislabelled_as_satellite():
    from tof_sims_studio.core.annotation.isotope_pattern import label_isotope_satellites
    # A strong peak +1.003 from a weak one is NOT a 13C satellite (satellite must
    # be weaker and match the parent's carbon-count ratio).
    peaks = [
        {"mass": 61.008, "intensity": 50.0, "formula": "C5H", "ion_label": "C5H-"},
        {"mass": 61.008 + 1.00336, "intensity": 900.0, "formula": "C2H3N2O", "ion_label": "C2H3N2O-"},
    ]
    out = label_isotope_satellites(peaks)
    assert "isotope_of" not in out[1], out[1]


# --- Generated inorganic clusters without isotope confirmation are speculative and
# must not read as A/B (Mg/Al/Na/K have no M+2 to confirm them); but an
# isotope-confirmed cluster (e.g. Cu2OH with Cu's M+2) keeps its confidence. ---
def test_unconfirmed_inorganic_cluster_capped_at_c():
    from tof_sims_studio.core.annotation.formula import (
        _cap_inorganic_confidence, _INORGANIC_CLUSTER_SOURCE,
    )
    assert _cap_inorganic_confidence("A", _INORGANIC_CLUSTER_SOURCE, None) == "C"
    assert _cap_inorganic_confidence("B", _INORGANIC_CLUSTER_SOURCE, False) == "C"


def test_isotope_confirmed_inorganic_cluster_not_capped():
    from tof_sims_studio.core.annotation.formula import (
        _cap_inorganic_confidence, _INORGANIC_CLUSTER_SOURCE,
    )
    # Cu2OH on a real Cu sample: Cu is isotope-confirmed -> keep B.
    assert _cap_inorganic_confidence("B", _INORGANIC_CLUSTER_SOURCE, True) == "B"


def test_non_inorganic_confidence_unchanged():
    from tof_sims_studio.core.annotation.formula import (
        _cap_inorganic_confidence, _TOFDR_FRAGMENT_SOURCE,
    )
    assert _cap_inorganic_confidence("A", _TOFDR_FRAGMENT_SOURCE, None) == "A"
