"""Read a TOF-DR per-channel ASC spectrum export into an analysable spectrum.

TOF-DR writes ``~pb1.asc`` as three comma-separated columns::

    channel, calibrated m/z, counts

Only channels that recorded at least one ion appear, so the file is a *sparse*
point list rather than a sampled spectrum. Feeding those points straight to peak
detection would be wrong: the spacing between consecutive rows varies with the
local count density, so a baseline window expressed in Da would cover a wildly
different mass span from one region to the next. The reader therefore
re-accumulates the counts onto the same resolution-adaptive sqrt-mass grid the
RAW path uses, which is what the detector is tuned for.

Two ASC variants exist (see ``docs/phi_raw_format_forensics.md``). Only the
per-channel variant carries fractional calibrated masses and can be re-binned
this way; nominal-mass exports (one integer row per m/z) are already an integrated
histogram and are rejected rather than silently mis-analysed.

Caveat on apex height: the returned ``intensity`` is counts *per grid bin*. When
the grid is finer than the channel spacing -- the usual case for a real export --
each channel keeps its own bin and the apex equals the channel count. When the
grid is coarser (a wide mass range clamps ``SqrtMassGrid`` to ``max_bins``,
reported via ``resolution_capped``), neighbouring channels merge and the apex
rises by a factor that grows with mass, because sqrt-grid bins widen with mass.
Integrated ``area`` does not have that bias and is the safer ranking metric on a
capped grid.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from tof_sims_studio.core.analysis.mass_grid import SqrtMassGrid

# Per-channel masses deviate from the nearest integer by ~1e-4 or more even at
# low mass; nominal exports print exact integers.
_NOMINAL_MASS_TOLERANCE = 1e-6


@dataclass(frozen=True)
class AscSpectrum:
    """A TOF-DR ASC export re-binned onto a sqrt-mass grid."""

    mass_axis: np.ndarray
    intensity: np.ndarray
    source_path: str
    total_counts: int
    n_channels: int
    mass_range_amu: tuple[float, float]
    polarity_hint: str | None
    bin_width_da: float
    resolution_capped: bool


def _parse_columns(path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (channels, masses, counts) from a three-column ASC file.

    Every line is checked for exactly three fields. Flattening the file to one
    token stream and only testing ``total % 3 == 0`` is not enough: a 6-column
    export passes that test unconditionally, and 2-, 4-, 5- or 7-column files
    pass it whenever the row count happens to divide by three. The columns are
    then re-cut across line boundaries, so masses and counts are fabricated from
    unrelated fields and the run produces a full, plausible-looking report.

    ``utf-8-sig`` strips a byte-order mark if one is present; without it the BOM
    reaches the numeric parser and surfaces as an opaque "unmatched data" error
    that says nothing about the real cause.
    """
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    rows: list[tuple[float, float, float]] = []
    for number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        fields = line.replace(",", " ").split()
        if len(fields) != 3:
            raise ValueError(
                f"{path.name} line {number} has {len(fields)} fields, expected 3 "
                f"('channel, mass, counts'): {raw_line.strip()[:60]!r}"
            )
        try:
            rows.append((float(fields[0]), float(fields[1]), float(fields[2])))
        except ValueError as exc:
            raise ValueError(
                f"{path.name} line {number} is not numeric: {raw_line.strip()[:60]!r}"
            ) from exc

    if not rows:
        raise ValueError(
            f"{path.name} contains no data rows; expected a three-column "
            "'channel, mass, counts' ASC export"
        )
    table = np.asarray(rows, dtype=np.float64)
    return table[:, 0], table[:, 1], table[:, 2]


def _looks_like_nominal(masses: np.ndarray) -> bool:
    """Whether every mass is (near-)integer, i.e. a nominal-mass export.

    Applied at any row count. An earlier ``< 16 rows`` escape hatch let a short
    nominal file through the guard for no reason other than sample size.
    """
    if masses.size == 0:
        return False
    deviation = np.abs(masses - np.rint(masses))
    return bool(np.all(deviation <= _NOMINAL_MASS_TOLERANCE))


def _polarity_hint(name: str) -> str | None:
    """Infer polarity from the vendor's filename convention, or give up.

    TOF-DR names carry ``_Pos_``/``_Neg_``. This is a hint only -- the caller
    still decides, because a renamed file must not silently flip the ion mode
    that formula assignment depends on.
    """
    lowered = f"_{name.lower()}_"
    positive = "_pos_" in lowered
    negative = "_neg_" in lowered
    if positive == negative:            # both or neither: no usable signal
        return None
    return "Positive" if positive else "Negative"


def read_tofdr_asc_spectrum(
    path: str | Path,
    *,
    target_bin_width_da: float = 0.001,
) -> AscSpectrum:
    """Read a per-channel TOF-DR ASC export and re-bin it for peak detection."""
    path = Path(path)
    _channels, masses, counts = _parse_columns(path)

    finite = np.isfinite(masses) & np.isfinite(counts)
    masses, counts = masses[finite], counts[finite]
    positive_mass = masses > 0
    masses, counts = masses[positive_mass], counts[positive_mass]
    if masses.size == 0:
        raise ValueError(f"{path.name} contains no usable (mass, counts) rows")

    if _looks_like_nominal(masses):
        raise ValueError(
            f"{path.name} is a nominal-mass ASC export (one integer row per m/z). "
            "It is already an integrated histogram, so re-binning it would "
            "fabricate resolution. Export the per-channel variant instead."
        )

    # A counting export cannot hold negative counts. Accepting them would let a
    # corrupt row quietly subtract from a real peak, so refuse the file instead.
    negative = counts < 0
    if negative.any():
        first = int(np.flatnonzero(negative)[0])
        raise ValueError(
            f"{path.name} row {first + 1} has a negative count ({counts[first]:g}); "
            "a counting export cannot contain negative intensities"
        )
    if float(counts.sum()) <= 0:
        raise ValueError(
            f"{path.name} contains no counts at all (every row is zero), so there is "
            "no spectrum to analyse"
        )

    lo = float(masses.min())
    hi = float(masses.max())
    grid = SqrtMassGrid((lo, hi * 1.000001), target_bin_width_da=target_bin_width_da)
    # SqrtMassGrid silently clamps to its max_bins ceiling. Over a full 2-1850 amu
    # export that costs roughly half the requested resolution at the high-mass
    # end, which the caller must be able to see rather than assume away.
    ds = target_bin_width_da / (2.0 * np.sqrt(hi)) if hi > 0 else target_bin_width_da
    requested_bins = int(np.ceil((np.sqrt(hi) - np.sqrt(max(lo, 0.0))) / ds)) if ds > 0 else 0
    resolution_capped = grid.n_bins < requested_bins
    bin_width_da = (
        2.0 * np.sqrt(hi) * (np.sqrt(hi) - np.sqrt(max(lo, 0.0))) / grid.n_bins
        if grid.n_bins
        else float("nan")
    )
    bins = grid.bin_index(masses)
    inside = (bins >= 0) & (bins < grid.n_bins)
    intensity = np.bincount(
        bins[inside].astype(np.int64),
        weights=counts[inside],
        minlength=grid.n_bins,
    ).astype(np.float64)

    return AscSpectrum(
        mass_axis=np.asarray(grid.mass_axis, dtype=np.float64),
        intensity=intensity,
        source_path=str(path),
        total_counts=int(counts.sum()),
        n_channels=int(masses.size),
        mass_range_amu=(lo, hi),
        polarity_hint=_polarity_hint(path.stem),
        bin_width_da=float(bin_width_da),
        resolution_capped=bool(resolution_capped),
    )
