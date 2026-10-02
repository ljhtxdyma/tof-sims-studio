"""Bounded, read-only spectral tools over the existing annotation kernels.

Formula masses retain the neutral monoisotopic convention used by the PHI
calibration and candidate tables. Neither overlays nor library candidates alter
an acquired spectrum or its deterministic annotations.
"""
from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
from numbers import Integral, Real
from pathlib import Path
from time import perf_counter

import numpy as np

from tof_sims_studio.core.annotation.formula import parse_formula
from tof_sims_studio.core.annotation.isotopes import isotope_table_source, load_isotope_table
from tof_sims_studio.core.annotation.tools import (
    compound_id_matches, isotope_overlay, mass_calculator,
)
from tof_sims_studio.core.annotation.tofdr_reference import (
    _default_match_tolerance, _reference_top_peaks, decode_cas_ascii_spectrum,
    load_reference_library_index, reference_library_summary,
)
from tof_sims_studio.core.cancellation import raise_if_cancelled
from tof_sims_studio.core.operation_record import OperationRecord

MAX_FORMULA_LENGTH = 160
MAX_ATOMS = 512
MAX_TOP_N = 20
MAX_SPECTRUM_BINS = 5_000_000
MAX_LIBRARY_FAILURE_DETAILS = 20
MAX_LIBRARY_SOURCE_DETAILS = 8
MASS_CONVENTION = "neutral_monoisotopic"
ISOTOPE_LIMITS = {"max_delta_da": 2.2, "max_satellites": 8, "delta_bin_da": 0.0005}


class SpectralToolError(ValueError):
    """Stable error code plus a human-readable explanation for both frontends."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")

    def to_dict(self):
        return {"code": self.code, "message": self.message}


def _warning(code, message, **details):
    return {"code": code, "message": message, "details": details}


def validate_formula(formula: str) -> str:
    if not isinstance(formula, str) or not formula.strip():
        raise SpectralToolError("formula_required", "Enter a chemical formula.")
    text = formula.strip()
    if len(text) > MAX_FORMULA_LENGTH:
        raise SpectralToolError("formula_too_long", f"Formula length must not exceed {MAX_FORMULA_LENGTH} characters.")
    try:
        composition = parse_formula(text)
    except ValueError as exc:
        raise SpectralToolError("formula_invalid", "Use a plain chemical formula with supported element symbols and positive atom counts; charges, isotope labels and parentheses are unsupported.") from exc
    # Check each token as well as merged element counts, so C0C cannot hide a
    # zero count behind a later occurrence of the same element.
    import re
    if any(int(count) <= 0 for count in re.findall(r"[A-Z][a-z]?(\d+)", text)):
        raise SpectralToolError("formula_atom_count", "Every explicit atom count must be positive.")
    if any(count <= 0 for count in composition.values()) or sum(composition.values()) > MAX_ATOMS:
        raise SpectralToolError("formula_atom_count", f"Formula must contain 1 to {MAX_ATOMS} atoms in total.")
    return text


def calculate_formula(formula: str, min_relative_intensity: float = 0.01) -> dict:
    """Calculate mass and an explicitly truncated theoretical isotope overlay."""
    started = perf_counter()
    text = validate_formula(formula)
    threshold = min_relative_intensity
    if (isinstance(threshold, bool) or not isinstance(threshold, Real)
            or not np.isfinite(threshold) or not 0.001 <= threshold <= 1):
        raise SpectralToolError("isotope_threshold", "Minimum relative intensity must be between 0.001 and 1.")
    calculation = mass_calculator(text)
    markers = [asdict(marker) for marker in isotope_overlay(text, min_relative_intensity=float(threshold))]
    if not np.isfinite(calculation.exact_mass) or calculation.exact_mass <= 0:
        raise SpectralToolError("formula_mass_invalid", "Calculated mass must be finite and positive.")
    if any(not np.isfinite([item["mass"], item["relative_intensity"]]).all() for item in markers):
        raise SpectralToolError("isotope_result_invalid", "The isotope calculation produced an invalid marker.")
    warnings = [_warning(
        "isotope_truncated", "This is a truncated theoretical isotope pattern, not a complete isotope distribution or an identification.",
        **ISOTOPE_LIMITS,
    )]
    missing = sorted(set(calculation.composition) - set(load_isotope_table()))
    if missing:
        warnings.append(_warning("isotope_elements_missing", "Some elements have no isotope records; their isotope variation is omitted.", elements=missing))
    provenance = {
        "algorithm": "core.annotation.tools.mass_calculator + isotope_overlay",
        "isotope_table": isotope_table_source(), "mass_convention": MASS_CONVENTION,
        "electron_mass_correction": False, "relative_intensity_reference": "all-most-abundant-isotope composition = 1",
        "advisory": True, "source_data_modified": False,
    }
    record = OperationRecord.create(
        operation_key="spectral_formula", title="Formula mass and isotope pattern", status="warning",
        summary=f"Calculated neutral exact mass and a truncated isotope pattern for {text}.",
        parameters={"formula": text, "min_relative_intensity": float(threshold)},
        results={"exact_mass": calculation.exact_mass, "mass_unit": "u", "composition": calculation.composition, "markers": len(markers)},
        evidence_columns=("Marker", "Mass", "Relative intensity"),
        evidence_rows=[(m["label"], m["mass"], m["relative_intensity"]) for m in markers],
        notes=[item["message"] for item in warnings], provenance=provenance,
        duration_ms=(perf_counter() - started) * 1000,
    )
    return {**asdict(calculation), "mass_unit": "u", "mass_convention": MASS_CONVENTION,
            "markers": markers, "min_relative_intensity": float(threshold),
            "isotope_limits": dict(ISOTOPE_LIMITS), "warnings": warnings,
            "provenance": provenance, "operation_record": record.to_dict()}


def known_polarity(polarity: str) -> str:
    value = str(polarity or "").strip().lower()
    if value in {"positive", "+"}:
        return "Positive"
    if value in {"negative", "-"}:
        return "Negative"
    raise SpectralToolError("polarity_unknown", "Reference matching requires a known Positive or Negative polarity.")


def validate_matching_parameters(top_n: int, tolerance_da: float | None) -> None:
    if isinstance(top_n, bool) or not isinstance(top_n, Integral) or not 1 <= top_n <= MAX_TOP_N:
        raise SpectralToolError("match_top_n", f"Number of reference candidates must be between 1 and {MAX_TOP_N}.")
    if tolerance_da is not None and (
        isinstance(tolerance_da, bool) or not isinstance(tolerance_da, Real)
        or not np.isfinite(tolerance_da) or not 0.001 <= tolerance_da <= 1.0
    ):
        raise SpectralToolError("match_tolerance", "Matching tolerance must be between 0.001 and 1 Da, or automatic.")


def snapshot_spectrum(mass_axis, intensity) -> tuple[np.ndarray, np.ndarray]:
    """Validate and detach a full-resolution source without resampling it."""
    axis, counts = np.asarray(mass_axis), np.asarray(intensity)
    if (axis.ndim != 1 or counts.ndim != 1 or axis.size != counts.size
            or not axis.size or axis.dtype.kind not in "iuf" or counts.dtype.kind not in "iuf"):
        raise SpectralToolError("spectrum_invalid", "Matching requires equal, nonempty numeric mass and intensity arrays.")
    if axis.size > MAX_SPECTRUM_BINS:
        raise SpectralToolError("spectrum_too_large", f"Reference matching supports at most {MAX_SPECTRUM_BINS:,} spectrum bins.")
    axis, counts = np.array(axis, dtype=float, copy=True), np.array(counts, dtype=float, copy=True)
    if not np.isfinite(axis).all() or np.any(axis < 0) or np.any(np.diff(axis) <= 0):
        raise SpectralToolError("spectrum_axis_invalid", "Mass values must be finite, nonnegative and strictly increasing.")
    if not np.isfinite(counts).all() or np.any(counts < 0) or not np.isfinite(counts.sum()):
        raise SpectralToolError("spectrum_counts_invalid", "Spectrum counts must be finite and nonnegative with a finite total.")
    axis.flags.writeable = counts.flags.writeable = False
    return axis, counts


def inspect_reference_library(polarity: str, *, should_cancel=None, progress_cb=None) -> dict:
    """Check the same polarity scope and cached peaks used by the shared matcher.

    An indexed header is not evidence that its data can be decoded. The shared
    peak cache proves nonempty entries usable without decoding them twice. For
    an empty cache result, use the shared decoder to distinguish an empty valid
    spectrum from a read/decode failure. Failure paths remain bounded audit data.
    """
    raise_if_cancelled(should_cancel)
    entries = load_reference_library_index()
    prefix = "+" if known_polarity(polarity) == "Positive" else "-"
    eligible = tuple(entry for entry in entries if not entry.technique.strip().startswith(("+", "-"))
                     or entry.technique.strip().startswith(prefix))
    sources = sorted({str(Path(entry.path).parent) for entry in entries})
    result = {
        "indexed_count": len(entries), "eligible_count": len(eligible),
        "decoded_count": 0, "searchable_count": 0, "empty_count": 0, "failed_count": 0,
        "polarity": polarity, "unmarked_polarity_included": True,
        "source_directories": sources[:MAX_LIBRARY_SOURCE_DETAILS],
        "source_directories_omitted": max(0, len(sources) - MAX_LIBRARY_SOURCE_DETAILS),
        "searchable_peak_mass_range_da": None,
        "failures": [], "failure_details_limit": MAX_LIBRARY_FAILURE_DETAILS, "failures_omitted": 0,
        "decoder": "core.annotation.tofdr_reference._reference_top_peaks + decode_cas_ascii_spectrum",
    }
    for index, entry in enumerate(eligible):
        raise_if_cancelled(should_cancel)
        try:
            peaks = _reference_top_peaks(entry.path, 40)
            raise_if_cancelled(should_cancel)
            if peaks:
                result["decoded_count"] += 1
                result["searchable_count"] += 1
                masses = [mass for mass, _weight in peaks]
                bounds = [min(masses), max(masses)]
                previous = result["searchable_peak_mass_range_da"]
                result["searchable_peak_mass_range_da"] = bounds if previous is None else [
                    min(previous[0], bounds[0]), max(previous[1], bounds[1])]
            else:
                # The core peak cache intentionally maps both malformed files
                # and valid empty spectra to (). Only the decoder separates them.
                decode_cas_ascii_spectrum(entry.path)
                result["decoded_count"] += 1
                result["empty_count"] += 1
        except (OSError, ValueError) as exc:
            result["failed_count"] += 1
            if len(result["failures"]) < MAX_LIBRARY_FAILURE_DETAILS:
                result["failures"].append({"path": str(entry.path), "reason": str(exc)[:500]})
        raise_if_cancelled(should_cancel)
        if progress_cb:
            progress_cb((index + 1) / max(1, len(eligible)), "Checking reference spectrum availability")
    result["failures_omitted"] = max(0, result["failed_count"] - len(result["failures"]))
    raise_if_cancelled(should_cancel)
    return result


def run_compound_matching(
    mass_axis, intensity, *, polarity: str, top_n: int = 10,
    tolerance_da: float | None = None, source_path: str = "", source_kind: str = "",
    calibrated: bool = False, generation: int | None = None,
    should_cancel=None, progress_cb=None,
) -> dict:
    """Use the complete source spectrum with the shared CAS reference matcher.

    The existing matcher has no mid-library cancellation hook. Cancellation is
    checked before and after its call; a cancelled result can never be published.
    """
    started = perf_counter()

    def progress(value, message):
        raise_if_cancelled(should_cancel)
        if progress_cb:
            progress_cb(value, message)
        raise_if_cancelled(should_cancel)

    progress(0.0, "Validating reference-matching spectrum")
    normalized = known_polarity(polarity)
    validate_matching_parameters(top_n, tolerance_da)
    axis, counts = snapshot_spectrum(mass_axis, intensity)
    source = {"path": str(source_path), "kind": source_kind, "polarity": normalized,
              "mass_range": [float(axis[0]), float(axis[-1])], "total_counts": float(counts.sum()),
              "n_bins": int(axis.size), "calibrated": bool(calibrated),
              "mass_axis_sha256": sha256(axis.astype("<f8", copy=False).tobytes()).hexdigest(),
              "intensity_sha256": sha256(counts.astype("<f8", copy=False).tobytes()).hexdigest(),
              "hash_encoding": "little-endian float64 contiguous array bytes"}
    effective_tolerance = float(tolerance_da) if tolerance_da is not None else _default_match_tolerance(axis)
    progress(0.1, "Reading reference-library availability")
    library = dict(reference_library_summary())
    matches = []
    warnings = []
    if not library.get("available"):
        status = "library_unavailable"
        warnings.append(_warning("reference_library_unavailable", "TOF-DR reference spectra are unavailable. Configure TOF_DR_HOME or install the reference library."))
    else:
        inspection = inspect_reference_library(normalized, should_cancel=should_cancel,
            progress_cb=lambda value, message: progress(0.1 + 0.1 * value, message))
        library.update(index_status=library.get("status"), inspection=inspection)
        if not inspection["searchable_count"]:
            library.update(available=False, status="no_searchable_spectra")
            status = "library_unavailable"
            warnings.append(_warning(
                "reference_library_unusable", "No usable reference spectra are available for this polarity. The indexed records may be unreadable, undecodable, empty, or for the opposite polarity. See the local audit evidence.",
                eligible_count=inspection["eligible_count"], decoded_count=inspection["decoded_count"],
                failed_count=inspection["failed_count"], empty_count=inspection["empty_count"],
            ))
        else:
            library["status"] = "spectra_partially_decodable" if inspection["failed_count"] else "spectra_checked"
            if inspection["failed_count"]:
                warnings.append(_warning(
                    "reference_library_incomplete", "Some reference spectra could not be decoded. Matching covers only the usable reference spectra; see the local audit evidence for counts and failed files.",
                    failed_count=inspection["failed_count"], searchable_count=inspection["searchable_count"],
                ))
    if library.get("available"):
        progress(0.2, "Matching reference candidates against the full source spectrum")
        matches = [match.to_dict() for match in compound_id_matches(
            axis, counts, polarity=normalized, top_n=int(top_n), tolerance_da=effective_tolerance,
        )]
        raise_if_cancelled(should_cancel)
        status = "matched" if matches else "no_matches"
        warnings.append(_warning("reference_candidates_only", "Library scores rank spectral similarity; they are not identification probabilities or confirmed compound identities."))
        if not matches:
            warnings.append(_warning("reference_no_matches", "No reference spectrum matched the current spectrum and parameters."))
    if not calibrated:
        warnings.append(_warning("reference_uncalibrated", "No active annotation calibration is available; mass-axis error can affect reference matching."))
    parameters = {"top_n": int(top_n), "top_n_peaks": 40, "tolerance_da": tolerance_da,
                  "effective_tolerance_da": effective_tolerance,
                  "tolerance_mode": "automatic_grid" if tolerance_da is None else "explicit",
                  "automatic_tolerance_bounds_da": [0.05, 0.25], "polarity": normalized}
    provenance = {"algorithm": "core.annotation.tools.compound_id_matches",
                  "reference_source": "TOF-DR CAS reference library", "input": "full_resolution_display_spectrum",
                  "resampled": False, "source_data_modified": False, "advisory": True,
                  "mass_convention": "source_axis_unchanged", "electron_mass_correction": False,
                  "cancellation": "checked before and after the shared library matcher"}
    record = OperationRecord.create(
        operation_key="compound_id", title="Reference spectrum candidates",
        status="success" if matches else "warning", summary=f"Reference matching: {status}; {len(matches)} candidate(s).",
        dataset=str(source_path), dataset_source=str(source_path),
        input_revision_id=str(generation) if generation is not None else "",
        parameters=parameters, results={"status": status, "matches": len(matches), "source": source, "library": library},
        evidence_columns=("Rank", "Identifier", "Score", "Matched peaks", "Description"),
        evidence_rows=[(i + 1, m["identifier"], m["score"], m["matched_peak_count"], m["comment"]) for i, m in enumerate(matches)],
        notes=[item["message"] for item in warnings], provenance=provenance,
        duration_ms=(perf_counter() - started) * 1000,
    )
    progress(1.0, "Reference matching complete")
    return {"status": status, "matches": matches, "library": library, "parameters": parameters,
            "source": source, "warnings": warnings, "provenance": provenance, "operation_record": record.to_dict()}
