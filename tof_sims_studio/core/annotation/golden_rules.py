"""Seven-Golden-Rules heuristics for chemical-formula plausibility and scoring.

Implements the universal heuristic filters of Kind & Fiehn (BMC Bioinformatics
8:105, 2007): valence / RDBE rules (LEWIS/SENIOR), element-ratio bounds (H/C,
N/C, O/C, ...). Accurate mass alone cannot disambiguate formulas, so these rules
constrain the candidate pool and feed a continuous plausibility score that the
ranking layer combines with mass accuracy and isotope-pattern evidence.

TOF-SIMS secondary ions are frequently radical or even-electron *fragments*, so
SENIOR electron parity is treated as a *soft* signal (it informs the score) and
never used to hard-reject a candidate; the hard rejects are the physically
impossible ones (negative RDBE, wildly out-of-range element ratios).
"""
from __future__ import annotations

# Common valences for RDBE; default 2 (does not shift RDBE) for anything else.
_VALENCE = {
    "H": 1, "F": 1, "Cl": 1, "Br": 1, "I": 1, "Na": 1, "K": 1, "Li": 1, "Cs": 1,
    "C": 4, "Si": 4, "Ge": 4, "Sn": 4,
    "N": 3, "P": 3, "B": 3, "Al": 3, "Ga": 3, "As": 3,
    "O": 2, "S": 2, "Se": 2, "Mg": 2, "Ca": 2, "Zn": 2,
}

# Element-ratio bounds (relative to carbon) from the Seven Golden Rules,
# widened slightly to tolerate small inorganic-bearing fragments.
_HC_MIN, _HC_MAX = 0.2, 3.1
_NC_MAX = 1.3
_OC_MAX = 3.0

# Ionic metals (alkali / alkaline-earth): strongly electropositive, they bond
# ionically and do NOT form covalent C-H fragment ions in SIMS. They appear as
# bare cations (Na+, K+, Ca+), oxides/hydroxides (CaOH+, NaO-) or whole-molecule
# adducts -- never as a small organo-metal fragment like CH3Na+. A formula that
# puts one of these together with carbon is therefore implausible.
_IONIC_METALS = frozenset({"Li", "Na", "K", "Rb", "Cs", "Mg", "Ca", "Sr", "Ba"})


def rdbe(counts: dict[str, int]) -> float:
    """Rings-plus-double-bond equivalents = 1 + 0.5 * sum(n_i * (valence_i - 2))."""
    total = 0.0
    for element, n in counts.items():
        total += n * (_VALENCE.get(element, 2) - 2)
    return 1.0 + 0.5 * total


def passes_senior(counts: dict[str, int]) -> bool:
    """SENIOR even-electron check: the sum of valences is even.

    A soft signal only (even-electron neutrals); radical fragments fail it.
    """
    valence_sum = sum(_VALENCE.get(el, 2) * n for el, n in counts.items())
    return valence_sum % 2 == 0


def hc_ratio_ok(counts: dict[str, int]) -> bool:
    c = counts.get("C", 0)
    if c == 0:
        return True
    h = counts.get("H", 0)
    ratio = h / c
    if ratio > _HC_MAX:
        return False
    # Pure carbon clusters (Cn, H=0) are classic, valid SIMS ions; the H/C lower
    # bound is an organic-molecule heuristic and only applies when H is present.
    if h > 0 and ratio < _HC_MIN:
        return False
    return True


def heteroatom_ratios_ok(counts: dict[str, int]) -> bool:
    c = counts.get("C", 0)
    if c == 0:
        return True
    if counts.get("N", 0) / c > _NC_MAX:
        return False
    if counts.get("O", 0) / c > _OC_MAX:
        return False
    return True


def is_plausible(counts: dict[str, int]) -> bool:
    """Hard plausibility gate: reject physically impossible compositions."""
    if not counts:
        return False
    if rdbe(counts) < -0.5:
        return False
    if not hc_ratio_ok(counts):
        return False
    if not heteroatom_ratios_ok(counts):
        return False
    # Carbon-free hetero mega-clusters (e.g. H2O14, N6H8O5) are not real SIMS
    # secondary ions. Real carbon-free species (NO3, SO4, PO3, SiO2, azide N3, ...)
    # carry at most a handful of O and N, so bound both when there is no carbon to
    # anchor them. (With carbon, the O/C and N/C ratio bounds already apply.)
    if counts.get("C", 0) == 0 and (
        counts.get("O", 0) > 6 or counts.get("N", 0) > 3
    ):
        return False
    # Ionic metal covalently in an organic fragment (e.g. CH3Na, C2H5K) is not a
    # real secondary ion -- the hydrocarbon/CHNO species at the same nominal mass
    # is. (Bare cations and metal oxides/hydroxides have no carbon and are kept.)
    if counts.get("C", 0) > 0 and any(counts.get(m, 0) > 0 for m in _IONIC_METALS):
        return False
    return True


def golden_rule_score(counts: dict[str, int]) -> float:
    """Continuous plausibility in ``[0, 1]`` blending the heuristic checks."""
    if not counts:
        return 0.0
    if not is_plausible(counts):
        return 0.0
    score = 0.5                              # plausible baseline
    if hc_ratio_ok(counts):
        score += 0.2
    if heteroatom_ratios_ok(counts):
        score += 0.1
    if rdbe(counts) >= 0:
        score += 0.1
    if passes_senior(counts):
        score += 0.1
    return min(score, 1.0)
