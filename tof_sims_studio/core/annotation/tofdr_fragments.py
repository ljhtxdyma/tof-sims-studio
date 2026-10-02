"""TOF-DR fragment-library access for peak formula candidates."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
import csv
from dataclasses import dataclass
from functools import lru_cache
import math
import re

from tof_sims_studio.core.annotation.tofdr_paths import locate_tofdr_asset

_FORMULA_TOKEN = re.compile(r"([A-Z][a-z]?)(\d*)")
_METAL_OR_INORGANIC_ELEMENTS = {
    "Li",
    "Be",
    "B",
    "Na",
    "Mg",
    "Al",
    "Si",
    "P",
    "S",
    "K",
    "Ca",
    "Ti",
    "Cr",
    "Mn",
    "Fe",
    "Co",
    "Ni",
    "Cu",
    "Zn",
    "Ga",
    "Ge",
    "As",
    "Se",
    "Ag",
    "Cd",
    "In",
    "Sn",
    "Sb",
    "Te",
    "Cs",
    "Ba",
    "W",
    "Au",
    "Hg",
    "Pb",
    "Bi",
}


@dataclass(frozen=True)
class TofDrFragment:
    exact_mass: float
    formula: str
    isotope_composition: str
    display_formula: str
    fragment_id: int
    family: str


def query_tofdr_fragments(measured_mass: float, tolerance_da: float) -> tuple[TofDrFragment, ...]:
    """Return PHI TOF-DR fragment-library entries inside a mass window."""
    if tolerance_da <= 0 or not math.isfinite(measured_mass):
        return ()
    rows = load_tofdr_fragment_table()
    if not rows:
        return ()
    masses = _tofdr_fragment_masses()
    low = measured_mass - tolerance_da
    high = measured_mass + tolerance_da
    start = bisect_left(masses, low)
    stop = bisect_right(masses, high)
    return rows[start:stop]


@lru_cache(maxsize=1)
def load_tofdr_fragment_table() -> tuple[TofDrFragment, ...]:
    """Load the highest-priority available PHI TOF-DR fragment table."""
    location = locate_tofdr_asset(
        "Learning",
        "SupportFiles",
        "ML_FragmentTable.csv",
        packaged_parts=("ML_FragmentTable.csv",),
    )
    if location is None:
        return ()
    try:
        with location.path.open("r", encoding="utf-8-sig", newline="") as handle:
            return _read_fragment_rows(handle)
    except OSError:
        return ()


@lru_cache(maxsize=1)
def _tofdr_fragment_masses() -> tuple[float, ...]:
    return tuple(row.exact_mass for row in load_tofdr_fragment_table())


def _read_fragment_rows(handle) -> tuple[TofDrFragment, ...]:
    fragments: list[TofDrFragment] = []
    for row in csv.reader(handle):
        if len(row) < 5:
            continue
        try:
            exact_mass = float(row[0])
            fragment_id = int(float(row[4]))
        except ValueError:
            continue
        formula = row[1].strip()
        isotope_composition = row[2].strip()
        display_formula = row[3].strip()
        if not formula or not math.isfinite(exact_mass):
            continue
        fragments.append(
            TofDrFragment(
                exact_mass=exact_mass,
                formula=formula,
                isotope_composition=isotope_composition,
                display_formula=display_formula,
                fragment_id=fragment_id,
                family=_fragment_family(formula, isotope_composition, display_formula),
            )
        )
    fragments.sort(key=lambda fragment: (fragment.exact_mass, fragment.fragment_id))
    return tuple(fragments)


def _fragment_family(formula: str, isotope_composition: str, display_formula: str) -> str:
    composition = _parse_simple_formula(formula)
    if not composition:
        return "tofdr_fragment"
    elements = set(composition)
    if len(elements) == 1:
        return "isotope_element" if _has_explicit_isotope(isotope_composition, display_formula) else "inorganic_element"
    if elements <= {"C", "H", "N", "O"}:
        return "organic_fragment"
    if "Si" in elements:
        return "silicon_fragment"
    if "O" in elements and elements & _METAL_OR_INORGANIC_ELEMENTS:
        return "oxide_hydroxide_cluster"
    if elements & _METAL_OR_INORGANIC_ELEMENTS:
        return "inorganic_fragment"
    return "tofdr_fragment"


def _parse_simple_formula(formula: str) -> dict[str, int]:
    composition: dict[str, int] = {}
    cursor = 0
    for match in _FORMULA_TOKEN.finditer(formula):
        if match.start() != cursor:
            return {}
        element = match.group(1)
        count = int(match.group(2) or "1")
        composition[element] = composition.get(element, 0) + count
        cursor = match.end()
    if cursor != len(formula):
        return {}
    return composition


def _has_explicit_isotope(isotope_composition: str, display_formula: str) -> bool:
    return bool(re.search(r"\b\d+[A-Z][a-z]?", isotope_composition)) or bool(
        re.search(r"\b\d+[A-Z][a-z]?", display_formula)
    )
