"""Chemical formula candidates for TOF-SIMS peak annotations.

The assignment model intentionally reports ranked candidates instead of forcing
one formula. TOF-SIMS peak identity is often ambiguous without calibrated high
resolution mass, isotope evidence, sample context, and reference libraries.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from bisect import bisect_left
import math
import re
from typing import Iterable, Sequence

import numpy as np

from tof_sims_studio.core.annotation.isotope_pattern import (
    IsotopePatternEvidence,
    score_isotope_pattern,
)
from tof_sims_studio.core.cancellation import CancelCheck, raise_if_cancelled
from tof_sims_studio.core.annotation.golden_rules import (
    golden_rule_score,
    is_plausible,
)
from tof_sims_studio.core.annotation.isotope_pattern import detect_heavy_isotope_elements
from tof_sims_studio.core.annotation.isotopes import isotope_markers
from tof_sims_studio.core.analysis.spatial_corroboration import spatial_correlation
from tof_sims_studio.core.annotation.tofdr_fragments import (
    _METAL_OR_INORGANIC_ELEMENTS,
    query_tofdr_fragments,
)

try:  # pragma: no cover - fallback is exercised only without optional plugins
    from pyteomics import mass as pyteomics_mass
except Exception:  # pragma: no cover
    pyteomics_mass = None


_ELECTRON_MASS_DA = 0.000548579909065
_PROTON_MASS_DA = 1.007276466621
_TOFDR_FRAGMENT_SOURCE = "tofdr_fragment_library"
_CURATED_ION_SOURCE = "tof_sims_ion_library"
_PERMUTATION_SOURCE = "permutation_hcno"
_INORGANIC_CLUSTER_SOURCE = "generated_inorganic_cluster"
_ISOTOPE_DRIVEN_SOURCE = "isotope_pattern_driven"

# Cross-peak series corroboration spacings (Da). A candidate formula gains
# bounded support when another detected peak sits at the partner mass of a
# characteristic relationship: homologous CH2 series and hydration for
# organics, alkali-adduct exchange for positive-mode organics, and oxide /
# hydroxide steps for inorganic clusters.
_SPACING_CH2_DA = 14.01565
_SPACING_H2O_DA = 18.01056
_SPACING_O_DA = 15.99491
_SPACING_OH_DA = 17.00274
_SPACING_NA_H_DA = 21.98194
_SPACING_K_H_DA = 37.95588
# Bounded score lift for full corroboration; corroboration itself saturates
# as 1 - 0.5 ** n_partners, so one partner adds 0.05, three add ~0.09.
_SERIES_CORROBORATION_WEIGHT = 0.10
# Spatial co-location: a detected isotope satellite peak whose ion image
# correlates with the candidate's image is physically-grounded support.
_SPATIAL_CORROBORATION_WEIGHT = 0.08
# Combined corroboration lift cap so stacked evidence cannot inflate scores.
_CORROBORATION_LIFT_CAP = 0.15

# Isotope satellite mass deltas (Da) used for spatial co-location: a partner
# peak at one of these offsets must image the same element distribution when
# the assignment is correct.
_ISOTOPE_PARTNER_DELTAS: dict[str, tuple[tuple[str, float], ...]] = {
    "C": (("13C", 1.003355),),
    "N": (("15N", 0.997035),),
    "O": (("18O", 2.004245),),
    "S": (("34S", 1.995796),),
    "Si": (("29Si", 0.999281), ("30Si", 1.996563)),
    "Cl": (("37Cl", 1.997050),),
    "Br": (("81Br", 1.997953),),
}

_FALLBACK_MONOISOTOPIC_MASS = {
    "H": 1.00782503223,
    "Li": 7.0160034366,
    "B": 11.00930536,
    "C": 12.0,
    "N": 14.00307400443,
    "O": 15.99491461957,
    "F": 18.99840316273,
    "Na": 22.9897692820,
    "Mg": 23.985041697,
    "Al": 26.98153853,
    "Si": 27.97692653465,
    "P": 30.97376199842,
    "S": 31.9720711744,
    "Cl": 34.968852682,
    "K": 38.9637064864,
    "Ca": 39.962590863,
    "Ti": 47.94794198,
    "Cr": 51.94050623,
    "Mn": 54.93804391,
    "Fe": 55.93493633,
    "Co": 58.93319429,
    "Ni": 57.93534241,
    "Cu": 62.92959772,
    "Zn": 63.92914201,
    "Ga": 68.9255735,
    "Ge": 73.921177761,
    "As": 74.92159457,
    "Se": 79.9165218,
    "Br": 78.9183376,
    "Ag": 106.9050916,
    "Cd": 113.90336509,
    "In": 114.903878776,
    "Sn": 119.90220163,
    "Sb": 120.9038120,
    "Te": 129.906222748,
    "I": 126.9044719,
    "Cs": 132.905451961,
    "Ba": 137.9052470,
    "W": 183.95093092,
    "Au": 196.96656879,
    "Hg": 201.9706434,
    "Pb": 207.9766525,
    "Bi": 208.9803991,
}

_FORMULA_TOKEN = re.compile(r"([A-Z][a-z]?)(\d*)")
_ELEMENT_ORDER = (
    "C",
    "H",
    "N",
    "O",
    "Si",
    "Al",
    "Na",
    "K",
    "Mg",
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
    "Br",
    "Ag",
    "Cd",
    "In",
    "Sn",
    "Sb",
    "Te",
    "I",
    "Cs",
    "Ba",
    "W",
    "Au",
    "Hg",
    "Pb",
    "Bi",
    "F",
    "Cl",
    "P",
    "S",
)
_INORGANIC_CLUSTER_ELEMENTS = (
    "Al",
    "Ga",
    "Si",
    "In",
    "Na",
    "K",
    "Mg",
    "Ca",
    "Ti",
    "Cr",
    "Mn",
    "Fe",
    "Co",
    "Ni",
    "Cu",
    "Zn",
    "Ag",
    "Cd",
    "Sn",
    "Sb",
    "Cs",
    "Ba",
    "W",
    "Pb",
    "Bi",
)


@dataclass(frozen=True)
class KnownIon:
    formula: str
    polarity: str
    family: str
    label: str | None = None
    exact_mass: float | None = None


@dataclass(frozen=True)
class FormulaCandidate:
    formula: str
    ion_label: str
    exact_mass: float
    measured_mass: float
    mass_error_da: float
    mass_error_ppm: float
    score: float
    confidence: str
    source: str
    family: str
    isotope_score: float | None = None
    plausibility: str = "plausible"
    evidence_tags: tuple[str, ...] = field(default_factory=tuple)
    notes: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        return {
            "formula": self.formula,
            "ion_label": self.ion_label,
            "exact_mass": self.exact_mass,
            "measured_mass": self.measured_mass,
            "mass_error_da": self.mass_error_da,
            "mass_error_ppm": self.mass_error_ppm,
            "score": self.score,
            "confidence": self.confidence,
            "source": self.source,
            "family": self.family,
            "isotope_score": self.isotope_score,
            "plausibility": self.plausibility,
            "evidence_tags": list(self.evidence_tags),
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class AnnotatedPeak:
    peak: dict[str, object]
    candidates: tuple[FormulaCandidate, ...]

    @property
    def best_candidate(self) -> FormulaCandidate | None:
        return self.candidates[0] if self.candidates else None

    def to_dict(self) -> dict[str, object]:
        best = self.best_candidate
        return {
            "peak": dict(self.peak),
            "best_candidate": best.to_dict() if best else None,
            "candidates": [candidate.to_dict() for candidate in self.candidates],
        }


_CURATED_FORMULA_IONS: tuple[KnownIon, ...] = tuple(
    KnownIon(formula, polarity, family)
    for polarity, family, formulas in (
        (
            "positive",
            "organic_fragment",
            (
                "H",
                "H2",
                "C",
                "CH",
                "CH2",
                "CH3",
                "C2",
                "C2H",
                "C2H2",
                "C2H3",
                "C2H4",
                "C2H5",
                "C3",
                "C3H3",
                "C3H5",
                "C3H7",
                "C4H7",
                "C4H9",
                "CN",
                "CHN",
                "CNO",
                "CHO",
                "C2HO",
                "C2H3O",
                "C3H3O",
                "C3H5O",
                "C2H4N",
                "C3H6N",
            ),
        ),
        (
            "negative",
            "organic_fragment",
            (
                "H",
                "C",
                "CH",
                "CH2",
                "C2",
                "C2H",
                "C2H2",
                "C2H3",
                "C3",
                "C3H",
                "C3H3",
                "CN",
                "CNO",
                "CHO",
                "C2O",
                "C2HO",
                "C2H3O",
            ),
        ),
        (
            "any",
            "inorganic_element",
            (
                "Li",
                "B",
                "C",
                "N",
                "O",
                "F",
                "Na",
                "Mg",
                "Al",
                "Si",
                "P",
                "S",
                "Cl",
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
                "Br",
                "Ag",
                "Cd",
                "In",
                "Sn",
                "Sb",
                "Te",
                "I",
                "Cs",
                "Ba",
                "W",
                "Au",
                "Hg",
                "Pb",
                "Bi",
            ),
        ),
        (
            "any",
            "oxide_hydroxide_cluster",
            (
                "OH",
                "O2",
                "AlO",
                "AlO2",
                "Al2",
                "Al2O",
                "Al2O2",
                "SiH",
                "SiO",
                "SiO2",
                "Si2",
                "Si2O",
                "Si2O2",
                "NaO",
                "NaOH",
                "KO",
                "KOH",
                "MgO",
                "CaO",
                "TiO",
                "TiO2",
                "CrO",
                "CrO2",
                "MnO",
                "FeO",
                "FeO2",
                "NiO",
                "CuO",
                "ZnO",
                "GaO",
                "Ga2",
                "Ga2O",
                "InO",
                "SnO",
                "PbO",
                "PO",
                "PO2",
                "PO3",
                "SO",
                "SO2",
                "SO3",
            ),
        ),
        (
            "positive",
            "adduct_or_cluster",
            (
                "Na",
                "K",
                "NH4",
                "CH3Na",
                "C2H5Na",
                "CH3K",
                "C2H5K",
            ),
        ),
        (
            "negative",
            "halide_or_anion",
            (
                "F",
                "Cl",
                "Br",
                "I",
                "NO2",
                "NO3",
                "CO2",
                "CO3",
                "SO3",
                "SO4",
                "PO2",
                "PO3",
            ),
        ),
    )
    for formula in formulas
)

_ISOTOPE_IONS: tuple[KnownIon, ...] = (
    KnownIon("C", "any", "isotope_element", label="13C", exact_mass=13.00335),
    KnownIon("N", "any", "isotope_element", label="15N", exact_mass=15.00011),
    KnownIon("O", "any", "isotope_element", label="17O", exact_mass=16.99913),
    KnownIon("O", "any", "isotope_element", label="18O", exact_mass=17.99916),
    KnownIon("Si", "any", "isotope_element", label="29Si", exact_mass=28.97650),
    KnownIon("Si", "any", "isotope_element", label="30Si", exact_mass=29.97377),
    KnownIon("S", "any", "isotope_element", label="34S", exact_mass=33.96790),
    KnownIon("Cl", "any", "isotope_element", label="37Cl", exact_mass=36.96590),
    KnownIon("K", "any", "isotope_element", label="41K", exact_mass=40.96180),
    KnownIon("Ga", "any", "isotope_element", label="71Ga", exact_mass=70.92470),
    KnownIon("Br", "any", "isotope_element", label="81Br", exact_mass=80.91630),
    KnownIon("Al2", "positive", "isotope_cluster", label="Al2", exact_mass=53.96307706),
    KnownIon("Ga2", "positive", "isotope_cluster", label="69Ga2", exact_mass=137.851147),
    KnownIon("Ga2", "positive", "isotope_cluster", label="69Ga71Ga", exact_mass=139.8502735),
    KnownIon("Ga2", "positive", "isotope_cluster", label="71Ga2", exact_mass=141.8494),
)

_KNOWN_IONS: tuple[KnownIon, ...] = (*_CURATED_FORMULA_IONS, *_ISOTOPE_IONS)


def annotate_peaks(
    peaks: Iterable[dict[str, object]],
    *,
    polarity: str = "Positive",
    mass_axis: np.ndarray | None = None,
    spectrum: np.ndarray | None = None,
    tolerance_da: float | None = None,
    max_candidates_per_peak: int = 5,
    spatial_profiles: Sequence[np.ndarray] | None = None,
    spatial_evidence_kind: str = "image",
    should_cancel: CancelCheck | None = None,
) -> list[AnnotatedPeak]:
    """Return ranked chemical formula candidates for each peak.

    ``spatial_profiles`` (one flattened, mean-centred ion-image or depth-curve
    vector per peak, aligned with ``peaks``) enables isotope co-location
    corroboration; see ``core.analysis.spatial_corroboration``. The
    ``spatial_evidence_kind`` label ("image" / "depth-curve") is recorded in
    the candidate notes so the evidence stays truthful about its source.

    Formula enumeration costs tens of milliseconds per peak, so ``should_cancel``
    is polled once per peak: a cancelled run raises ``AnalysisCancelled`` instead
    of returning a silently truncated annotation list.
    """
    peak_list = list(peaks)
    if not peak_list:
        return []
    resolved_tolerance = (
        float(tolerance_da)
        if tolerance_da is not None
        else estimate_mass_tolerance_da(mass_axis)
    )
    normalized_polarity = _normalize_polarity(polarity)

    annotated: list[AnnotatedPeak] = []
    context_masses = [_candidate_mass_from_peak(peak) for peak in peak_list]
    for index, peak in enumerate(peak_list):
        raise_if_cancelled(should_cancel)
        measured_mass = _candidate_mass_from_peak(peak)
        current_profile = (
            spatial_profiles[index]
            if spatial_profiles is not None and index < len(spatial_profiles)
            else None
        )
        candidates = rank_formula_candidates(
            measured_mass,
            polarity=normalized_polarity,
            tolerance_da=resolved_tolerance,
            mass_axis=mass_axis,
            spectrum=spectrum,
            max_candidates=max_candidates_per_peak,
            context_peak_masses=context_masses,
            context_spatial_profiles=spatial_profiles,
            current_spatial_profile=current_profile,
            spatial_evidence_kind=spatial_evidence_kind,
        )
        annotated.append(AnnotatedPeak(peak=dict(peak), candidates=tuple(candidates)))
    return annotated


def rank_formula_candidates(
    measured_mass: float,
    *,
    polarity: str,
    tolerance_da: float,
    mass_axis: np.ndarray | None = None,
    spectrum: np.ndarray | None = None,
    max_candidates: int = 5,
    context_peak_masses: Iterable[float] | None = None,
    context_spatial_profiles: Sequence[np.ndarray] | None = None,
    current_spatial_profile: np.ndarray | None = None,
    spatial_evidence_kind: str = "image",
) -> list[FormulaCandidate]:
    formulas: dict[str, tuple[str, str, float | None, tuple[str, ...]]] = {}
    for ion in _iter_known_ions(polarity):
        display_formula = ion.label or ion.formula
        formulas.setdefault(
            display_formula,
            (_CURATED_ION_SOURCE, ion.family, ion.exact_mass, ()),
        )
    for fragment in query_tofdr_fragments(measured_mass, tolerance_da):
        notes = (
            f"TOF-DR fragment id {fragment.fragment_id}",
            f"TOF-DR display formula {fragment.display_formula}",
            f"TOF-DR isotope composition {fragment.isotope_composition}",
        )
        formulas.setdefault(
            fragment.formula,
            (_TOFDR_FRAGMENT_SOURCE, fragment.family, fragment.exact_mass, notes),
        )
    for formula in _enumerate_hcno_formulas(measured_mass, tolerance_da):
        formulas.setdefault(formula, (_PERMUTATION_SOURCE, "organic_permutation", None, ()))
    for formula in _enumerate_inorganic_cluster_formulas(measured_mass, tolerance_da):
        formulas.setdefault(
            formula,
            (_INORGANIC_CLUSTER_SOURCE, "oxide_hydroxide_cluster", None, ()),
        )
    # Isotope-pattern-driven generation: a confirmed heavy-element M+2 (Cu/Cl/Br)
    # injects the matching metal/halogen composition the generic generators never
    # propose, and flags those elements so isotope consistency drives the ranking.
    heavy_elements = detect_heavy_isotope_elements(measured_mass, mass_axis, spectrum)
    heavy_symbols = {element for element, _ in heavy_elements}
    if heavy_elements:
        for formula in _enumerate_heavy_isotope_formulas(
            measured_mass, tolerance_da, heavy_elements
        ):
            formulas.setdefault(
                formula, (_ISOTOPE_DRIVEN_SOURCE, "isotope_matched_cluster", None, ())
            )

    normalized_polarity = _normalize_polarity(polarity)
    # Build context masses in ascending order. When spatial profiles are
    # supplied, they MUST be reordered in lockstep so that index lookups into
    # the sorted mass tuple address the matching profile (otherwise a
    # non-monotonic input order makes a candidate correlate with its own image).
    context_masses: tuple[float, ...] = ()
    context_profiles_sorted: tuple[np.ndarray, ...] | None = None
    if context_peak_masses is not None:
        if context_spatial_profiles is not None and len(context_spatial_profiles) == len(
            tuple(context_peak_masses)
        ):
            # Pair (mass, profile), filter finite masses, sort by mass, unzip.
            pairs = sorted(
                (float(mass), profile)
                for mass, profile in zip(context_peak_masses, context_spatial_profiles)
                if math.isfinite(float(mass))
            )
            context_masses = tuple(mass for mass, _profile in pairs)
            context_profiles_sorted = tuple(profile for _mass, profile in pairs)
        else:
            context_masses = tuple(
                sorted(
                    float(mass)
                    for mass in context_peak_masses
                    if math.isfinite(float(mass))
                )
            )

    candidates: list[FormulaCandidate] = []
    for formula, (source, family, exact_mass_override, source_notes) in formulas.items():
        # Neutral monoisotopic mass, matching the lock-mass anchors in
        # ``pipeline.peak_annotation._lock_mass_table`` and TOF-DR's own calibrated
        # axis. Converting to a singly charged m/z here is physically right but was
        # measured to worsen agreement with vendor exports; see
        # ``ion_mass_from_neutral_mass``.
        exact_mass = (
            float(exact_mass_override)
            if exact_mass_override is not None
            else formula_mass(formula)
        )
        mass_error_da = float(measured_mass - exact_mass)
        if abs(mass_error_da) > tolerance_da:
            continue
        # Seven Golden Rules plausibility for every parseable candidate (any
        # source). Generated permutation formulas that are implausible are dropped
        # outright; implausible *fragment/curated* hits (e.g. CH5N4 with N/C=4 on
        # an N-free sample) are kept but heavily penalised so a plausible
        # neighbour wins. Display labels like '71Ga'/'13C' are not formulas, raise
        # on parse, and are trusted as-is.
        golden_score = 1.0
        plausible = True
        try:
            _counts = parse_formula(formula)
        except ValueError:
            _counts = None
        if _counts:
            plausible = is_plausible(_counts)
            golden_score = golden_rule_score(_counts)
            if source == _PERMUTATION_SOURCE and not plausible:
                continue
        # Isotope consistency: when the spectrum has a confirmed heavy-element M+2,
        # candidates containing that element are favoured and those that cannot
        # explain it are demoted (None when no heavy element was detected).
        heavy_match: bool | None = None
        if heavy_symbols:
            heavy_match = bool(_counts) and any(sym in _counts for sym in heavy_symbols)
        mass_error_ppm = mass_error_da / exact_mass * 1_000_000 if exact_mass else 0.0
        isotope_evidence = _estimate_isotope_evidence(
            formula,
            measured_mass,
            mass_axis=mass_axis,
            spectrum=spectrum,
            tolerance_da=tolerance_da,
        )
        isotope_score = isotope_evidence.score if isotope_evidence is not None else None
        isotope_max_expected = (
            max(
                (point.expected_relative_intensity for point in isotope_evidence.points),
                default=0.0,
            )
            if isotope_evidence is not None
            else 0.0
        )
        plausibility, plausibility_notes = _formula_plausibility(formula, source)
        isotope_notes = _isotope_marker_notes(formula)
        observed_isotope_notes = (
            (isotope_evidence.summary_note(),) if isotope_evidence is not None else ()
        )
        series_partners: tuple[tuple[str, float], ...] = ()
        if context_masses and _counts:
            series_partners = _series_partners(
                exact_mass,
                _series_spacings_for(_counts, family, normalized_polarity),
                context_masses,
                tolerance_da,
            )
        corroboration_score = (
            1.0 - 0.5 ** len(series_partners) if series_partners else 0.0
        )
        series_notes = tuple(
            f"series partner {label} at m/z {partner_mass:.4f}"
            for label, partner_mass in series_partners
        )
        spatial_correlations: list[tuple[str, float, float]] = []
        if (
            current_spatial_profile is not None
            and context_profiles_sorted is not None
            and context_masses
            and len(context_profiles_sorted) == len(context_masses)
            and _counts
        ):
            for label, index in _spatial_isotope_partners(
                exact_mass, _counts, context_masses, tolerance_da
            ):
                correlation = spatial_correlation(
                    current_spatial_profile, context_profiles_sorted[index]
                )
                if correlation > 0:
                    spatial_correlations.append(
                        (label, context_masses[index], correlation)
                    )
        spatial_corroboration = (
            max(correlation for _label, _mass, correlation in spatial_correlations)
            if spatial_correlations
            else 0.0
        )
        spatial_notes = tuple(
            f"isotope {spatial_evidence_kind} correlation r={correlation:.3f} "
            f"with {label} partner at m/z {partner_mass:.4f}"
            for label, partner_mass, correlation in spatial_correlations
        )
        evidence_tags = _evidence_tags(
            source=source,
            isotope_score=isotope_score,
            plausibility=plausibility,
            mass_error_da=mass_error_da,
            tolerance_da=tolerance_da,
        )
        if series_partners:
            evidence_tags = (*evidence_tags, "series_corroborated")
        if spatial_corroboration >= 0.8:
            evidence_tags = (*evidence_tags, "spatial_isotope_corroborated")
        notes = (
            *source_notes,
            *plausibility_notes,
            *isotope_notes,
            *observed_isotope_notes,
            *series_notes,
            *spatial_notes,
        )
        score = _candidate_score(
            mass_error_da=mass_error_da,
            tolerance_da=tolerance_da,
            source=source,
            isotope_score=isotope_score,
            plausibility=plausibility,
            isotope_max_expected=isotope_max_expected,
            golden_score=golden_score,
            chemically_plausible=plausible,
            heavy_isotope_match=heavy_match,
            corroboration_score=corroboration_score,
            spatial_corroboration=spatial_corroboration,
        )
        candidates.append(
            FormulaCandidate(
                formula=formula,
                ion_label=_ion_label(formula, polarity),
                exact_mass=float(exact_mass),
                measured_mass=float(measured_mass),
                mass_error_da=mass_error_da,
                mass_error_ppm=float(mass_error_ppm),
                score=score,
                confidence=_cap_inorganic_confidence(
                    _confidence_level(score, mass_error_ppm), source, heavy_match
                ),
                source=source,
                family=family,
                isotope_score=isotope_score,
                plausibility=plausibility,
                evidence_tags=evidence_tags,
                notes=tuple(notes),
            )
        )

    candidates.sort(
        key=lambda candidate: (
            -candidate.score,
            abs(candidate.mass_error_da),
            _source_sort_priority(candidate.source),
            candidate.formula,
        )
    )
    return candidates[:max_candidates]


def estimate_mass_tolerance_da(mass_axis: np.ndarray | None) -> float:
    """Choose a conservative mass tolerance from the available spectrum grid."""
    if mass_axis is None:
        return 0.05
    axis = np.asarray(mass_axis, dtype=np.float64)
    if axis.size < 2:
        return 0.05
    steps = np.abs(np.diff(axis))
    finite = steps[np.isfinite(steps) & (steps > 0)]
    if finite.size == 0:
        return 0.05
    bin_width = float(np.median(finite))
    return float(min(max(bin_width * 1.5, 0.01), 0.5))


@lru_cache(maxsize=65536)
def formula_mass(formula: str) -> float:
    if pyteomics_mass is not None:
        try:
            return float(pyteomics_mass.calculate_mass(formula=formula))
        except Exception:
            return _fallback_formula_mass(formula)
    return _fallback_formula_mass(formula)


def _fallback_formula_mass(formula: str) -> float:
    composition = parse_formula(formula)
    return float(
        sum(_FALLBACK_MONOISOTOPIC_MASS[element] * count for element, count in composition.items())
    )


def parse_formula(formula: str) -> dict[str, int]:
    composition: dict[str, int] = {}
    cursor = 0
    for match in _FORMULA_TOKEN.finditer(formula):
        if match.start() != cursor:
            raise ValueError(f"Unsupported formula syntax: {formula!r}")
        element = match.group(1)
        count = int(match.group(2) or "1")
        if element not in _FALLBACK_MONOISOTOPIC_MASS:
            raise ValueError(f"Unsupported element {element!r} in formula {formula!r}")
        composition[element] = composition.get(element, 0) + count
        cursor = match.end()
    if cursor != len(formula) or not composition:
        raise ValueError(f"Unsupported formula syntax: {formula!r}")
    return composition


def composition_to_formula(composition: dict[str, int]) -> str:
    pieces: list[str] = []
    used: set[str] = set()
    for element in _ELEMENT_ORDER:
        count = composition.get(element, 0)
        if count > 0:
            pieces.append(element if count == 1 else f"{element}{count}")
            used.add(element)
    for element in sorted(set(composition) - used):
        count = composition[element]
        if count > 0:
            pieces.append(element if count == 1 else f"{element}{count}")
    return "".join(pieces)


def _iter_known_ions(polarity: str) -> Iterable[KnownIon]:
    for ion in _KNOWN_IONS:
        if ion.polarity in {"any", polarity}:
            yield ion


def _enumerate_hcno_formulas(measured_mass: float, tolerance_da: float) -> Iterable[str]:
    target_min = max(0.0, measured_mass - tolerance_da)
    target_max = measured_mass + tolerance_da
    masses = {element: formula_mass(element) for element in ("H", "C", "N", "O")}
    max_c = min(int(target_max // masses["C"]) + 1, 40)
    seen: set[str] = set()
    for carbon in range(max_c + 1):
        c_mass = carbon * masses["C"]
        max_n = min(int((target_max - c_mass) // masses["N"]) + 1, 10)
        for nitrogen in range(max_n + 1):
            cn_mass = c_mass + nitrogen * masses["N"]
            max_o = min(int((target_max - cn_mass) // masses["O"]) + 1, 15)
            for oxygen in range(max_o + 1):
                heavy_mass = cn_mass + oxygen * masses["O"]
                if heavy_mass > target_max:
                    continue
                h_low = max(0, math.floor((target_min - heavy_mass) / masses["H"]) - 1)
                h_high = min(
                    math.ceil((target_max - heavy_mass) / masses["H"]) + 1,
                    _hydrogen_cap(carbon, nitrogen, oxygen),
                )
                for hydrogen in range(h_low, h_high + 1):
                    # The monoisotopic mass is the element-mass sum -- identical to
                    # formula_mass() for a CHNO formula -- so window-filter it
                    # arithmetically and only build the string for survivors. This
                    # avoids ~60k pyteomics calls per peak (the annotation hotspot).
                    mass = heavy_mass + hydrogen * masses["H"]
                    if abs(mass - measured_mass) > tolerance_da:
                        continue
                    if not _passes_basic_organic_filter(carbon, hydrogen, nitrogen, oxygen):
                        continue
                    formula = composition_to_formula(
                        {"C": carbon, "H": hydrogen, "N": nitrogen, "O": oxygen}
                    )
                    if not formula or formula in seen:
                        continue
                    seen.add(formula)
                    yield formula


def _hydrogen_cap(carbon: int, nitrogen: int, oxygen: int) -> int:
    if carbon == 0:
        return max(4, nitrogen * 3 + oxygen * 2 + 2)
    return min(2 * carbon + nitrogen + 4, 90)


def _passes_basic_organic_filter(carbon: int, hydrogen: int, nitrogen: int, oxygen: int) -> bool:
    if carbon == 0:
        return hydrogen <= nitrogen * 3 + oxygen * 2 + 4
    if hydrogen > 2 * carbon + nitrogen + 4:
        return False
    dbe = carbon - hydrogen / 2.0 + nitrogen / 2.0 + 1.0
    return dbe >= -0.5


def _enumerate_heavy_isotope_formulas(
    measured_mass: float,
    tolerance_da: float,
    elements: list[tuple[str, int]],
) -> Iterable[str]:
    """Generate ``element(s) + CHNO-residual`` formulas for isotope-detected heavy
    elements (Cu/Cl/Br). Lets a peak with a confirmed metal/halogen M+2 receive
    the matching composition the generic generators never propose (e.g. CuC2N2)."""
    residual_tol = max(tolerance_da, 0.02)
    seen: set[str] = set()
    for element, count in elements:
        prefix = element + (str(count) if count > 1 else "")
        base_mass = count * formula_mass(element)
        residual = measured_mass - base_mass
        # the heavy element on its own (residual within tolerance)
        if abs(residual) <= residual_tol and prefix not in seen:
            seen.add(prefix)
            yield prefix
        if residual <= residual_tol:
            continue
        for organic in _enumerate_hcno_formulas(residual, residual_tol):
            formula = prefix + organic
            if formula not in seen:
                seen.add(formula)
                yield formula


def _enumerate_inorganic_cluster_formulas(
    measured_mass: float,
    tolerance_da: float,
) -> Iterable[str]:
    target_max = measured_mass + tolerance_da
    oxygen_mass = formula_mass("O")
    hydrogen_mass = formula_mass("H")
    seen: set[str] = set()
    for element in _INORGANIC_CLUSTER_ELEMENTS:
        element_mass = formula_mass(element)
        max_element_count = min(4, int(target_max // element_mass) + 1)
        for element_count in range(1, max_element_count + 1):
            base_mass = element_mass * element_count
            if base_mass > target_max:
                continue
            max_oxygen_count = min(8, int((target_max - base_mass) // oxygen_mass) + 2)
            # oxygen_count starts at 0 so bare metal ions (Ba+, In+, Ba2+, ...) are
            # enumerated too -- the strongest heavy-element peaks carry no oxygen.
            for oxygen_count in range(0, max_oxygen_count + 1):
                oxide_mass = base_mass + oxygen_mass * oxygen_count
                if oxide_mass > target_max + hydrogen_mass * 4:
                    continue
                max_hydrogen_count = min(4, int(max(0.0, target_max - oxide_mass) // hydrogen_mass) + 1)
                for hydrogen_count in range(0, max_hydrogen_count + 1):
                    mass = oxide_mass + hydrogen_mass * hydrogen_count
                    if abs(mass - measured_mass) > tolerance_da:
                        continue
                    formula = _inorganic_cluster_formula(
                        element,
                        element_count,
                        oxygen_count,
                        hydrogen_count,
                    )
                    if formula in seen:
                        continue
                    seen.add(formula)
                    yield formula


def _inorganic_cluster_formula(
    element: str,
    element_count: int,
    oxygen_count: int,
    hydrogen_count: int,
) -> str:
    pieces = [element if element_count == 1 else f"{element}{element_count}"]
    if oxygen_count > 0:
        pieces.append("O" if oxygen_count == 1 else f"O{oxygen_count}")
    if hydrogen_count > 0:
        pieces.append("H" if hydrogen_count == 1 else f"H{hydrogen_count}")
    return "".join(pieces)


def _formula_plausibility(formula: str, source: str) -> tuple[str, list[str]]:
    if source == _CURATED_ION_SOURCE:
        return "curated", ["known TOF-SIMS ion or fragment"]
    if source == _TOFDR_FRAGMENT_SOURCE:
        return "curated", ["physically allowed PHI TOF-DR fragment"]
    if source == _INORGANIC_CLUSTER_SOURCE:
        return "plausible", ["generated inorganic oxide/hydroxide cluster"]
    composition = parse_formula(formula)
    carbon = composition.get("C", 0)
    hydrogen = composition.get("H", 0)
    nitrogen = composition.get("N", 0)
    hetero = sum(count for element, count in composition.items() if element not in {"C", "H"})
    notes: list[str] = []
    if carbon == 0 and sum(composition.values()) > 3:
        return "weak", ["no carbon with high atom count"]
    if carbon > 0:
        dbe = carbon - hydrogen / 2.0 + nitrogen / 2.0 + 1.0
        notes.append(f"DBE={dbe:.1f}")
        if dbe < -0.5:
            return "weak", notes + ["negative DBE"]
        if hetero > carbon + 4:
            return "weak", notes + ["high heteroatom count"]
    return "plausible", notes


def _series_spacings_for(
    counts: dict[str, int],
    family: str,
    polarity: str,
) -> tuple[tuple[str, float], ...]:
    """Return the characteristic series spacings a candidate may corroborate."""
    spacings: list[tuple[str, float]] = []
    if counts.get("C"):
        spacings.append(("CH2", _SPACING_CH2_DA))
        spacings.append(("H2O", _SPACING_H2O_DA))
        if polarity == "positive":
            spacings.append(("Na-H", _SPACING_NA_H_DA))
            spacings.append(("K-H", _SPACING_K_H_DA))
    is_oxide_cluster = (
        family == "oxide_hydroxide_cluster"
        or (counts.get("O") and bool(set(counts) & _METAL_OR_INORGANIC_ELEMENTS))
    )
    if counts.get("O") and is_oxide_cluster:
        spacings.append(("O", _SPACING_O_DA))
        spacings.append(("OH", _SPACING_OH_DA))
    return tuple(spacings)


def _series_partners(
    exact_mass: float,
    spacings: tuple[tuple[str, float], ...],
    context_masses: tuple[float, ...],
    tolerance_da: float,
) -> tuple[tuple[str, float], ...]:
    """Find detected peaks matching each series partner of ``exact_mass``.

    Partners are searched in both directions (M - spacing and M + spacing)
    and each spacing contributes at most once, so corroboration counts
    distinct chemical relationships rather than peak density.
    """
    if not context_masses or tolerance_da <= 0:
        return ()
    partners: list[tuple[str, float]] = []
    for label, spacing in spacings:
        for direction in (-1.0, 1.0):
            target = exact_mass + direction * spacing
            index = bisect_left(context_masses, target - tolerance_da)
            if index < len(context_masses) and abs(context_masses[index] - target) <= tolerance_da:
                partners.append((label, context_masses[index]))
                break
    return tuple(partners)


def _spatial_isotope_partners(
    exact_mass: float,
    counts: dict[str, int],
    context_masses: tuple[float, ...],
    tolerance_da: float,
) -> tuple[tuple[str, int], ...]:
    """Locate detected peaks at the isotope satellite masses of a formula.

    Returns ``(isotope label, context index)`` pairs. Each isotope contributes
    at most once; partners must sit above the candidate mass (satellites are
    heavier), so only the +delta direction is searched.
    """
    if not context_masses or tolerance_da <= 0:
        return ()
    partners: list[tuple[str, int]] = []
    for element, deltas in _ISOTOPE_PARTNER_DELTAS.items():
        if element not in counts:
            continue
        for label, delta in deltas:
            target = exact_mass + delta
            index = bisect_left(context_masses, target - tolerance_da)
            if index < len(context_masses) and abs(context_masses[index] - target) <= tolerance_da:
                partners.append((label, index))
    return tuple(partners)


def _candidate_score(
    *,
    mass_error_da: float,
    tolerance_da: float,
    source: str,
    isotope_score: float | None,
    plausibility: str,
    isotope_max_expected: float = 0.0,
    golden_score: float = 1.0,
    chemically_plausible: bool = True,
    heavy_isotope_match: bool | None = None,
    corroboration_score: float = 0.0,
    spatial_corroboration: float = 0.0,
) -> float:
    if tolerance_da <= 0:
        mass_score = 0.0
    else:
        mass_score = max(0.0, 1.0 - abs(mass_error_da) / tolerance_da)
    # Curated TOF-SIMS ions and PHI fragments are the expected/known species and
    # rank highest. Enumerated organic permutations are mid. Generated inorganic
    # clusters are a combinatorial soup of metal oxide/hydride formulas that are
    # mostly not real secondary ions, so they rank lowest -- they should only win
    # when no curated/fragment/permutation candidate is reasonably close. This is
    # what stops exotic NaH2-/AlO2H3- from beating curated C2H-/NO3- (validated
    # against the official TOF-DR negative.pk peak list).
    if source in {_CURATED_ION_SOURCE, _TOFDR_FRAGMENT_SOURCE, _ISOTOPE_DRIVEN_SOURCE}:
        source_score = 1.0
    elif source == _INORGANIC_CLUSTER_SOURCE:
        source_score = 0.4
    else:
        source_score = 0.72
    plausibility_score = {"curated": 1.0, "plausible": 0.86, "weak": 0.35}.get(
        plausibility, 0.5
    )
    # Seven Golden Rules numeric plausibility gently modulates the string-derived
    # term (multiplier 0.85-1.0); default 1.0 leaves legacy callers unchanged.
    plausibility_score *= 0.85 + 0.15 * float(golden_score)
    # Adaptive weighting (Seven Golden Rules / SIRIUS): the isotope pattern is the
    # strongest discriminator and should dominate when the predicted pattern is
    # distinctive (a strong M+1/M+2 marker). With no spectrum it is excluded.
    if isotope_score is None:
        score = 0.62 * mass_score + 0.22 * source_score + 0.16 * plausibility_score
    elif isotope_max_expected >= 0.10:
        score = (
            0.34 * mass_score
            + 0.12 * source_score
            + 0.08 * plausibility_score
            + 0.46 * isotope_score
        )
    else:
        score = (
            0.50 * mass_score
            + 0.16 * source_score
            + 0.10 * plausibility_score
            + 0.24 * isotope_score
        )
    # Chemically impossible compositions (negative RDBE, N/C or H/C far out of
    # range -- e.g. CH5N4 on an N-free sample) are heavily demoted so a plausible
    # neighbour of similar mass always wins, whatever the candidate's source.
    if not chemically_plausible:
        score *= 0.4
    # Isotope consistency with a confirmed heavy-element M+2: reward formulas that
    # contain the element, demote those that cannot explain the observed M+2.
    if heavy_isotope_match is True:
        score = score * 1.1 + 0.08
    elif heavy_isotope_match is False:
        score *= 0.5
    # Cross-peak corroboration only adds bounded support; its absence never
    # demotes, because sparse spectra legitimately lack partner peaks. Series
    # and spatial evidence share one capped lift so stacked corroboration
    # cannot inflate the score.
    if corroboration_score > 0 or spatial_corroboration > 0:
        lift = (
            _SERIES_CORROBORATION_WEIGHT * min(corroboration_score, 1.0)
            + _SPATIAL_CORROBORATION_WEIGHT * min(spatial_corroboration, 1.0)
        )
        score += min(lift, _CORROBORATION_LIFT_CAP)
    return float(round(max(0.0, min(score, 1.0)), 4))


def _evidence_tags(
    *,
    source: str,
    isotope_score: float | None,
    plausibility: str,
    mass_error_da: float,
    tolerance_da: float,
) -> tuple[str, ...]:
    tags: list[str] = ["mass_match"]
    if tolerance_da > 0 and abs(mass_error_da) <= tolerance_da * 0.25:
        tags.append("tight_mass_match")
    if source == _TOFDR_FRAGMENT_SOURCE:
        tags.append("tofdr_fragment_table")
    elif source == _CURATED_ION_SOURCE:
        tags.append("curated_tof_sims_ion")
    elif source == _PERMUTATION_SOURCE:
        tags.append("generated_formula")
    elif source == _INORGANIC_CLUSTER_SOURCE:
        tags.append("generated_inorganic_cluster")
    if plausibility == "curated":
        tags.append("curated_plausibility")
    elif plausibility == "weak":
        tags.append("weak_chemical_plausibility")
    if isotope_score is not None:
        tags.append("tofdr_isotope_table")
        if isotope_score >= 0.75:
            tags.append("isotope_pattern_supported")
        elif isotope_score < 0.35:
            tags.append("isotope_pattern_weak")
    return tuple(tags)


def _confidence_level(score: float, mass_error_ppm: float = 0.0) -> str:
    if score >= 0.86:
        grade = "A"
    elif score >= 0.72:
        grade = "B"
    elif score >= 0.52:
        grade = "C"
    else:
        grade = "D"
    # Mass accuracy caps the grade: a match hundreds of ppm off the assigned
    # formula cannot be high-confidence, however good the other evidence (this is
    # what keeps H+ at -400 ppm, or any label on an uncalibrated spectrum, honest).
    ppm = abs(float(mass_error_ppm))
    if ppm > 100.0:
        cap = "C"
    elif ppm > 50.0:
        cap = "B"
    else:
        cap = "A"
    order = "ABCD"
    return order[max(order.index(grade), order.index(cap))]


def _cap_inorganic_confidence(
    confidence: str, source: str, heavy_isotope_match: bool | None
) -> str:
    """Cap a generated inorganic-cluster candidate at C unless an element it claims
    is isotope-confirmed.

    The combinatorial metal-oxide/hydride generator (Mg/Al/Na/K/Ti/Mn... -- none of
    which have a decisive M+2) produces a soup that should never read as A/B on its
    own: a good mass fit alone does not make an unsupported metal cluster a
    confident ID. An isotope-confirmed cluster (e.g. Cu2OH where Cu's M+2 is seen)
    keeps its grade. (Validated: this demotes Mg2O5H/Al3O5 on organic spectra while
    preserving Cu2OH on a real Cu sample.)
    """
    if source == _INORGANIC_CLUSTER_SOURCE and heavy_isotope_match is not True:
        if confidence in ("A", "B"):
            return "C"
    return confidence


def _source_sort_priority(source: str) -> int:
    if source == _TOFDR_FRAGMENT_SOURCE:
        return 0
    if source == _CURATED_ION_SOURCE:
        return 1
    if source == _INORGANIC_CLUSTER_SOURCE:
        return 2
    if source == _PERMUTATION_SOURCE:
        return 3
    return 4



def _estimate_isotope_evidence(
    formula: str,
    measured_mass: float,
    *,
    mass_axis: np.ndarray | None,
    spectrum: np.ndarray | None,
    tolerance_da: float,
) -> IsotopePatternEvidence | None:
    if mass_axis is None or spectrum is None:
        return None

    try:
        composition = parse_formula(formula)
    except ValueError:
        return None
    return score_isotope_pattern(
        composition,
        measured_mass,
        mass_axis=mass_axis,
        spectrum=spectrum,
        tolerance_da=tolerance_da,
    )


def _isotope_marker_notes(formula: str) -> tuple[str, ...]:
    try:
        composition = parse_formula(formula)
    except ValueError:
        return ()
    markers = isotope_markers(composition, max_delta_da=2.2, min_relative_intensity=0.05)
    if not markers:
        return ()
    pieces = [
        f"{marker.label} delta {marker.delta_mass:.4f} Da rel {marker.relative_intensity:.2f}"
        for marker in markers[:3]
    ]
    return (f"TOF-DR isotope table expected markers: {', '.join(pieces)}",)



def _candidate_mass_from_peak(peak: dict[str, object]) -> float:
    value = peak.get("centroid_mass", peak.get("mass"))
    if value is None:
        raise ValueError(f"Peak has no mass field: {peak!r}")
    return float(value)


def _normalize_polarity(polarity: str) -> str:
    text = str(polarity or "").strip().lower()
    if text.startswith("neg") or text in {"-", "negative"}:
        return "negative"
    return "positive"


def _ion_label(formula: str, polarity: str) -> str:
    suffix = "-" if polarity == "negative" else "+"
    return f"{formula}{suffix}"


def ion_mass_from_neutral_mass(neutral_mass: float, *, polarity: str) -> float:
    """Convert a neutral monoisotopic mass to a singly charged ion m/z.

    A cation has lost one electron and an anion has gained one, so the ion is
    lighter (positive) or heavier (negative) by 0.549 mDa. Works on masses rather
    than formulas, so it also applies to display labels such as ``13C`` or ``71Ga``
    that carry a tabulated mass but do not parse as formulas.

    Deliberately NOT applied to the lock-mass anchors or the formula candidate
    table. That correction is correct physics but was measured against three
    vendor-calibrated TOF-DR exports (``001_Neg_1``, ``013_Neg_2_M1``,
    ``009_TOF_Pos``) and worsened the median absolute mass error by 3.7-4.6 ppm in
    all three, because TOF-DR's calibrated axis puts peaks at neutral monoisotopic
    masses in both polarities. Anchors, candidates and the axis therefore share one
    convention. Changing that is an instrument-convention decision, not a bug fix:
    re-measure before touching it.
    """
    if _normalize_polarity(polarity) == "positive":
        return float(neutral_mass) - _ELECTRON_MASS_DA
    return float(neutral_mass) + _ELECTRON_MASS_DA


def ion_mass_from_neutral(formula: str, *, polarity: str, adduct: str | None = None) -> float:
    """Return a simple singly charged ion m/z for future adduct-aware workflows."""
    neutral = formula_mass(formula)
    normalized = _normalize_polarity(polarity)
    if adduct == "H":
        return neutral + _PROTON_MASS_DA if normalized == "positive" else neutral - _PROTON_MASS_DA
    return ion_mass_from_neutral_mass(neutral, polarity=polarity)
