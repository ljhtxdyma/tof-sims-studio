"""Tests for Seven-Golden-Rules formula plausibility and scoring."""
from tof_sims_studio.core.annotation.formula import parse_formula
from tof_sims_studio.core.annotation.golden_rules import (
    golden_rule_score,
    hc_ratio_ok,
    is_plausible,
    passes_senior,
    rdbe,
)


def test_rdbe_benzene_is_four():
    assert abs(rdbe(parse_formula("C6H6")) - 4.0) < 1e-9


def test_rdbe_methane_is_zero():
    assert abs(rdbe(parse_formula("CH4")) - 0.0) < 1e-9


def test_negative_rdbe_is_implausible():
    # C2H8 has RDBE = (2 + 2*2 - 8) / 2 = -1 -> impossible neutral
    assert is_plausible(parse_formula("C2H8")) is False


def test_hc_ratio_bounds():
    assert hc_ratio_ok(parse_formula("C6H6")) is True
    assert hc_ratio_ok(parse_formula("C1H10")) is False     # H/C = 10 > 3.1


def test_extreme_hc_is_implausible():
    assert is_plausible(parse_formula("C1H10")) is False


def test_senior_parity_even_electron():
    assert passes_senior(parse_formula("CH4")) is True
    assert passes_senior(parse_formula("CO2")) is True


def test_score_prefers_plausible_over_extreme():
    assert golden_rule_score(parse_formula("C6H6")) > golden_rule_score(
        parse_formula("C1H10")
    )


def test_score_in_unit_interval():
    for f in ("C6H6", "CO2", "C1H10", "Si", "Al2O3"):
        s = golden_rule_score(parse_formula(f))
        assert 0.0 <= s <= 1.0


def test_pure_inorganic_is_plausible():
    # No carbon -> H/C and RDBE organic rules do not reject.
    assert is_plausible(parse_formula("Al2O3")) is True
    assert is_plausible(parse_formula("SiO2")) is True


def test_bare_carbon_clusters_are_plausible():
    # Cn cluster anions (C-, C2-, C3-, ...) are classic SIMS ions; H/C=0 is valid.
    for f in ("C", "C2", "C3", "C4", "C5"):
        assert is_plausible(parse_formula(f)) is True
    assert hc_ratio_ok(parse_formula("C3")) is True


def test_carbon_free_oxygen_megaclusters_are_implausible():
    # Real carbon-free oxoanions keep O small; mega-O clusters are not SIMS ions.
    assert is_plausible(parse_formula("NO3")) is True
    assert is_plausible(parse_formula("SO4")) is True
    assert is_plausible(parse_formula("PO3")) is True
    assert is_plausible(parse_formula("H2O14")) is False
    assert is_plausible(parse_formula("N4O12")) is False


def test_carbon_free_nitrogen_rich_is_implausible():
    # BrH8N6O5 (0 C, 6 N) at m/z ~251 is not a real secondary ion: with no carbon
    # to anchor them, nitrogens are bounded just like the carbon-free oxygen guard.
    assert not is_plausible(parse_formula("BrH8N6O5"))
    assert not is_plausible({"H": 4, "N": 5, "O": 2})


def test_real_carbon_free_ions_stay_plausible():
    assert is_plausible({"N": 1, "O": 3})   # nitrate NO3-
    assert is_plausible({"N": 3})           # azide N3-
    assert is_plausible({"S": 1, "O": 4})   # sulfate
    assert is_plausible({"N": 1, "H": 2})   # NH2-


def test_ionic_metal_carbon_fragment_is_implausible():
    # Alkali / alkaline-earth metals (Na, K, Li, Ca, Mg, ...) are ionic: they do
    # NOT form covalent C-H fragment ions in SIMS. CH3Na / C2H5K are not real
    # secondary ions -- the hydrocarbon at the same nominal mass is.
    assert not is_plausible(parse_formula("CH3Na"))
    assert not is_plausible(parse_formula("C2H5K"))
    assert not is_plausible(parse_formula("C3H6Ca"))


def test_metal_cations_oxides_halides_stay_plausible():
    assert is_plausible(parse_formula("Na"))     # Na+
    assert is_plausible(parse_formula("K"))      # K+
    assert is_plausible(parse_formula("CaOH"))   # CaOH+ (no carbon)
    assert is_plausible(parse_formula("NaOH"))
    assert is_plausible(parse_formula("C3H2"))   # the real hydrocarbon
