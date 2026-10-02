"""PHI TOF-DR reference-spectrum library access."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from tof_sims_studio.core.annotation.tofdr_paths import locate_tofdr_asset


@dataclass(frozen=True)
class ReferenceSpectrumEntry:
    identifier: str
    path: str
    technique: str
    file_type: str
    comment: str
    calibrated: bool | None
    data_type: str
    point_count: int | None
    mass_min: float | None
    mass_max: float | None
    structure_path: str | None

    @property
    def has_structure(self) -> bool:
        return self.structure_path is not None

    def to_dict(self) -> dict[str, object]:
        return {
            "identifier": self.identifier,
            "path": self.path,
            "technique": self.technique,
            "file_type": self.file_type,
            "comment": self.comment,
            "calibrated": self.calibrated,
            "data_type": self.data_type,
            "point_count": self.point_count,
            "mass_min": self.mass_min,
            "mass_max": self.mass_max,
            "structure_path": self.structure_path,
            "has_structure": self.has_structure,
        }


@dataclass(frozen=True)
class DecodedReferenceSpectrum:
    entry: ReferenceSpectrumEntry
    mass_axis: np.ndarray
    intensity: np.ndarray


@dataclass(frozen=True)
class ReferenceSpectrumMatch:
    identifier: str
    comment: str
    score: float
    matched_peak_count: int
    technique: str
    path: str
    structure_path: str | None
    matched_masses: tuple[float, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "identifier": self.identifier,
            "comment": self.comment,
            "score": self.score,
            "matched_peak_count": self.matched_peak_count,
            "technique": self.technique,
            "path": self.path,
            "structure_path": self.structure_path,
            "matched_masses": list(self.matched_masses),
        }


def reference_library_summary() -> dict[str, object]:
    entries = load_reference_library_index()
    positive = sum(1 for entry in entries if entry.technique.strip().startswith("+"))
    negative = sum(1 for entry in entries if entry.technique.strip().startswith("-"))
    calibrated = sum(1 for entry in entries if entry.calibrated is True)
    with_structures = sum(1 for entry in entries if entry.has_structure)
    return {
        "available": bool(entries),
        "status": "headers_indexed_spectra_decodable" if entries else "missing",
        "spectra_count": len(entries),
        "structure_count": with_structures,
        "positive_spectra_count": positive,
        "negative_spectra_count": negative,
        "calibrated_spectra_count": calibrated,
        "notes": [
            "TOF-DR .cas files are ASCII reference spectrum files with parseable headers.",
            "ASCII .cas spectra are decoded using PHI/Cadence zero-run expansion: negative values encode zero runs, non-negative values encode intensities.",
        ],
    }


def load_reference_library_index(
    *,
    spectra_dir: Path | str | None = None,
    structures_dir: Path | str | None = None,
) -> tuple[ReferenceSpectrumEntry, ...]:
    if spectra_dir is None:
        spectra_location = locate_tofdr_asset("CdbSpectra", kind="directory")
        if spectra_location is None:
            return ()
        spectra_path = spectra_location.path
    else:
        spectra_path = Path(spectra_dir)

    if structures_dir is None:
        structures_location = locate_tofdr_asset("Structures", kind="directory")
        structures_path = structures_location.path if structures_location is not None else None
    else:
        structures_path = Path(structures_dir)
    return _cached_reference_library_index(
        str(spectra_path),
        str(structures_path) if structures_path is not None else None,
    )


def decode_cas_ascii_spectrum(path: Path | str) -> DecodedReferenceSpectrum:
    """Decode a PHI/Cadence ASCII .cas reference spectrum."""
    path = Path(path)
    text = path.read_text(encoding="utf-8", errors="ignore")
    if "EOFH" not in text:
        raise ValueError(f"CAS file has no EOFH marker: {path}")
    header_text, data_text = text.split("EOFH", 1)
    fields = _parse_header_fields(header_text)
    entry = _entry_from_fields(path, fields, structure_lookup={})
    data = np.fromstring(data_text, sep=" ", dtype=np.int64)
    if data.size == 0:
        raise ValueError(f"CAS file has no ASCII spectrum data: {path}")
    point_count = entry.point_count or int(data[0])
    intensity = _expand_cas_zero_runs(data[1:], point_count)
    mass_axis = _cas_mass_axis(fields, point_count)
    return DecodedReferenceSpectrum(entry=entry, mass_axis=mass_axis, intensity=intensity)


def match_reference_spectra(
    mass_axis: np.ndarray,
    spectrum: np.ndarray,
    *,
    polarity: str,
    spectra_dir: Path | str | None = None,
    structures_dir: Path | str | None = None,
    top_n_matches: int = 5,
    top_n_peaks: int = 40,
    tolerance_da: float | None = None,
) -> tuple[ReferenceSpectrumMatch, ...]:
    """Rank TOF-DR reference spectra against a query spectrum."""
    entries = load_reference_library_index(spectra_dir=spectra_dir, structures_dir=structures_dir)
    query = _top_peak_vector(mass_axis, spectrum, top_n=top_n_peaks)
    if not entries or not query:
        return ()

    tolerance = tolerance_da if tolerance_da is not None else _default_match_tolerance(mass_axis)
    polarity_prefix = "-" if _normalize_polarity(polarity) == "negative" else "+"
    matches: list[ReferenceSpectrumMatch] = []
    for entry in entries:
        technique = entry.technique.strip()
        if technique.startswith(("+", "-")) and not technique.startswith(polarity_prefix):
            continue
        reference_peaks = _reference_top_peaks(entry.path, top_n_peaks)
        if not reference_peaks:
            continue
        score, matched_masses = _peak_vector_similarity(
            query,
            reference_peaks,
            tolerance_da=tolerance,
        )
        if score <= 0:
            continue
        matches.append(
            ReferenceSpectrumMatch(
                identifier=entry.identifier,
                comment=entry.comment,
                score=float(round(score, 4)),
                matched_peak_count=len(matched_masses),
                technique=entry.technique,
                path=entry.path,
                structure_path=entry.structure_path,
                matched_masses=tuple(round(mass, 5) for mass in matched_masses),
            )
        )
    matches.sort(key=lambda match: (-match.score, -match.matched_peak_count, match.identifier))
    return tuple(matches[:top_n_matches])


@lru_cache(maxsize=16)
def _cached_reference_library_index(
    spectra_dir: str,
    structures_dir: str | None,
) -> tuple[ReferenceSpectrumEntry, ...]:
    spectra_path = Path(spectra_dir)
    if not spectra_path.exists():
        return ()
    structure_lookup = _structure_lookup(Path(structures_dir)) if structures_dir else {}
    entries = []
    for path in sorted(spectra_path.glob("*.cas")):
        entry = _read_reference_header(path, structure_lookup=structure_lookup)
        if entry is not None:
            entries.append(entry)
    return tuple(entries)


def _structure_lookup(structures_dir: Path) -> dict[str, Path]:
    if not structures_dir.exists():
        return {}
    return {path.stem.upper(): path for path in structures_dir.glob("*.wmf")}


def _read_reference_header(
    path: Path,
    *,
    structure_lookup: dict[str, Path],
) -> ReferenceSpectrumEntry | None:
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            header_lines = []
            for line in handle:
                text = line.strip()
                if text == "EOFH":
                    break
                header_lines.append(line)
    except OSError:
        return None
    fields = _parse_header_fields("".join(header_lines))
    return _entry_from_fields(path, fields, structure_lookup=structure_lookup)


def _parse_header_fields(header_text: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in header_text.splitlines():
        text = line.strip()
        if ":" not in text:
            continue
        key, value = text.split(":", 1)
        fields[key.strip()] = value.strip()
    return fields


def _entry_from_fields(
    path: Path,
    fields: dict[str, str],
    *,
    structure_lookup: dict[str, Path],
) -> ReferenceSpectrumEntry:
    identifier = fields.get("AcqFilename") or path.stem
    point_count, mass_min, mass_max = _parse_spectral_region(fields.get("SpectralRegDef"))
    structure = structure_lookup.get(path.stem.upper()) or structure_lookup.get(identifier.upper())
    return ReferenceSpectrumEntry(
        identifier=identifier,
        path=str(path),
        technique=fields.get("Technique", ""),
        file_type=fields.get("FileType", ""),
        comment=fields.get("Comment", ""),
        calibrated=_parse_bool(fields.get("Calibrated")),
        data_type=fields.get("DataType", ""),
        point_count=point_count,
        mass_min=mass_min,
        mass_max=mass_max,
        structure_path=str(structure) if structure else None,
    )


def _parse_spectral_region(value: str | None) -> tuple[int | None, float | None, float | None]:
    if not value:
        return None, None, None
    parts = value.split()
    try:
        point_count = int(float(parts[2])) if len(parts) >= 3 else None
        mass_min = float(parts[5]) if len(parts) >= 6 else None
        mass_max = float(parts[6]) if len(parts) >= 7 else None
    except (TypeError, ValueError):
        return None, None, None
    return point_count, mass_min, mass_max


def _parse_bool(value: str | None) -> bool | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized in {"yes", "true", "1"}:
        return True
    if normalized in {"no", "false", "0"}:
        return False
    return None


def _expand_cas_zero_runs(values, point_count: int) -> np.ndarray:
    """Vectorized CAS run-length decode (was a per-sample Python loop -- the
    report bottleneck: 6 s over 493 reference spectra). Positive values are
    intensities placed at the running cursor; negative values are zero-runs that
    advance the cursor by ``-value``."""
    expanded = np.zeros(point_count, dtype=np.float64)
    values = np.asarray(values, dtype=np.int64)
    if values.size == 0 or point_count == 0:
        return expanded
    advance = np.where(values >= 0, 1, -values)
    cursor_before = np.cumsum(advance) - advance  # exclusive prefix sum
    placeable = (values >= 0) & (cursor_before < point_count)
    expanded[cursor_before[placeable]] = values[placeable].astype(np.float64)
    return expanded


def _cas_mass_axis(fields: dict[str, str], point_count: int) -> np.ndarray:
    time_min, time_max = _spectral_time_window(fields.get("SpectralRegDef"), point_count)
    try:
        mass_per_time = float(fields["Mass/Time"])
        mass_offset = float(fields.get("MassOffset", "0"))
    except (KeyError, TypeError, ValueError):
        mass_min, mass_max = _spectral_mass_window(fields.get("SpectralRegDef"), point_count)
        return np.linspace(mass_min, mass_max, point_count, dtype=np.float64)
    time_axis = np.linspace(time_min, time_max, point_count, dtype=np.float64)
    return np.square(time_axis * mass_per_time + mass_offset)


def _spectral_time_window(value: str | None, point_count: int) -> tuple[float, float]:
    if value:
        parts = value.split()
        try:
            return float(parts[3]), float(parts[4])
        except (IndexError, ValueError):
            pass
    return 0.0, float(max(point_count - 1, 0))


def _spectral_mass_window(value: str | None, point_count: int) -> tuple[float, float]:
    if value:
        parts = value.split()
        try:
            return float(parts[5]), float(parts[6])
        except (IndexError, ValueError):
            pass
    return 0.0, float(max(point_count - 1, 0))


@lru_cache(maxsize=4096)
def _reference_top_peaks(path: str, top_n: int) -> tuple[tuple[float, float], ...]:
    try:
        decoded = decode_cas_ascii_spectrum(path)
    except (OSError, ValueError):
        return ()
    return tuple(_top_peak_vector(decoded.mass_axis, decoded.intensity, top_n=top_n))


def _top_peak_vector(
    mass_axis: np.ndarray,
    spectrum: np.ndarray,
    *,
    top_n: int,
) -> list[tuple[float, float]]:
    axis = np.asarray(mass_axis, dtype=np.float64)
    values = np.asarray(spectrum, dtype=np.float64)
    if axis.size != values.size or axis.size == 0:
        return []
    finite = np.isfinite(axis) & np.isfinite(values) & (values > 0)
    if not np.any(finite):
        return []
    indices = np.flatnonzero(finite)
    candidate_count = min(indices.size, max(top_n * 8, top_n))
    if candidate_count < indices.size:
        candidate_positions = np.argpartition(values[indices], -candidate_count)[
            -candidate_count:
        ]
        indices = indices[candidate_positions]
    order = indices[np.argsort(values[indices])[::-1]]
    selected: list[tuple[float, float]] = []
    for index in order:
        mass = float(axis[index])
        intensity = float(values[index])
        if any(abs(mass - existing_mass) <= 0.02 for existing_mass, _ in selected):
            continue
        selected.append((mass, intensity))
        if len(selected) >= top_n:
            break
    return selected


def _peak_vector_similarity(
    query: list[tuple[float, float]],
    reference: tuple[tuple[float, float], ...],
    *,
    tolerance_da: float,
) -> tuple[float, list[float]]:
    query_norm = _normalize_peak_vector(query)
    reference_norm = _normalize_peak_vector(reference)
    if not query_norm or not reference_norm:
        return 0.0, []

    used_reference: set[int] = set()
    numerator = 0.0
    matched_masses: list[float] = []
    for query_mass, query_weight in query_norm:
        best_index = None
        best_error = tolerance_da
        for index, (reference_mass, _reference_weight) in enumerate(reference_norm):
            if index in used_reference:
                continue
            error = abs(query_mass - reference_mass)
            if error <= best_error:
                best_error = error
                best_index = index
        if best_index is None:
            continue
        used_reference.add(best_index)
        reference_mass, reference_weight = reference_norm[best_index]
        numerator += query_weight * reference_weight
        matched_masses.append((query_mass + reference_mass) / 2.0)

    query_energy = sum(weight * weight for _mass, weight in query_norm)
    reference_energy = sum(weight * weight for _mass, weight in reference_norm)
    if query_energy <= 0 or reference_energy <= 0:
        return 0.0, []
    return numerator / float(np.sqrt(query_energy * reference_energy)), matched_masses


def _normalize_peak_vector(peaks) -> list[tuple[float, float]]:
    if not peaks:
        return []
    max_intensity = max(float(intensity) for _mass, intensity in peaks)
    if max_intensity <= 0:
        return []
    return [(float(mass), float(intensity) / max_intensity) for mass, intensity in peaks]


def _default_match_tolerance(mass_axis: np.ndarray) -> float:
    axis = np.asarray(mass_axis, dtype=np.float64)
    if axis.size < 2:
        return 0.15
    steps = np.abs(np.diff(axis))
    finite = steps[np.isfinite(steps) & (steps > 0)]
    if finite.size == 0:
        return 0.15
    return float(min(max(np.median(finite) * 2.5, 0.05), 0.25))


def _normalize_polarity(polarity: str) -> str:
    text = str(polarity or "").strip().lower()
    if text.startswith("neg") or text in {"-", "negative"}:
        return "negative"
    return "positive"
