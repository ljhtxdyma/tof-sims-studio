"""Annotation-quality guards found from real known-material data.

On N-free samples (SiO2, PET) the engine assigned chemically implausible
nitrogen-rich formulas (CH5N4+, H7N5O+) at confidence A, and assigned H+ at
-400 ppm at confidence A. Labels must reflect chemistry and mass accuracy.
"""
from tof_sims_studio.core.annotation.formula import parse_formula, rank_formula_candidates
from tof_sims_studio.core.annotation.golden_rules import is_plausible


def _parseable(formula: str) -> bool:
    try:
        parse_formula(formula)
        return True
    except ValueError:
        return False


def test_implausible_formulas_never_grade_A():
    """High-N/C formulas (e.g. CH5N4) must not be confidence A, any source."""
    cands = rank_formula_candidates(73.0514, polarity="positive", tolerance_da=0.05)
    for c in cands:
        if _parseable(c.formula) and not is_plausible(parse_formula(c.formula)):
            assert c.confidence != "A", f"{c.formula} implausible but graded A"


def test_plausible_candidate_outranks_implausible_at_equal_mass():
    """A plausible formula must outrank an implausible one of similar mass."""
    cands = rank_formula_candidates(73.0488, polarity="positive", tolerance_da=0.05)
    assert cands, "expected candidates"
    top = cands[0]
    assert _parseable(top.formula) and is_plausible(parse_formula(top.formula))


def test_confidence_capped_by_mass_error_ppm():
    """A match hundreds of ppm away must never be confidence A."""
    cands = rank_formula_candidates(1.0050, polarity="positive", tolerance_da=0.05)
    for c in cands:
        if abs(c.mass_error_ppm) > 100.0:
            assert c.confidence != "A", f"{c.formula} at {c.mass_error_ppm:.0f} ppm graded A"
