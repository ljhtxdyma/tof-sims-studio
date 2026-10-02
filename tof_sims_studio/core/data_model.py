"""Unified data model for TOF-SIMS datasets."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def _parse_int_field(fields: dict[str, str], *names: str, default: int = 1) -> int:
    saw_value = False
    for name in names:
        value = fields.get(name)
        if value is None:
            continue
        value = value.strip()
        if not value:
            continue
        saw_value = True
        try:
            parsed = int(float(value))
        except ValueError:
            continue
        if parsed > 0:
            return parsed
    if saw_value:
        raise ValueError(f"Could not parse a positive integer from {', '.join(names)}")
    return default


def _parse_first_float(value: str) -> float:
    return float(str(value).split(",")[0].strip())


#: Returned when a PHI header states no usable polarity at all. Positive is the
#: more common secondary-ion mode, but the value is a guess -- ``qc.phi_raw_qc``
#: warns whenever this fallback is taken, because formula assignment is
#: polarity-dependent and a wrong ion mode yields confident nonsense.
POLARITY_FALLBACK = "Positive"


def polarity_from_phi_fields(fields: dict[str, str]) -> str:
    """Return "Positive" or "Negative" for one PHI RAW header.

    The single place this decision is made. Three separate implementations used to
    exist with mutually inverted defaults -- ``from_phi_raw`` treated an absent
    field as Negative while ``auto_analyze._read_raw_polarity`` treated it as
    Positive -- so ``Examples/Examp.raw`` (no ``Polarity`` key, ``SecIonPolarity:
    +``) was analysed as a negative spectrum by one path and a positive one by the
    other. The descriptive ``Polarity`` field wins when it is decisive; the
    instrument's own ``SecIonPolarity`` sign is the fallback before guessing.
    """
    text = str(fields.get("Polarity", ""))
    if "Positive" in text:
        return "Positive"
    if "Negative" in text:
        return "Negative"

    sign = str(fields.get("SecIonPolarity", "")).strip().lower()
    if sign.startswith("+") or "pos" in sign:
        return "Positive"
    if sign.startswith("-") or "neg" in sign:
        return "Negative"

    return POLARITY_FALLBACK


def phi_header_states_polarity(fields: dict[str, str]) -> bool:
    """Whether the header actually declares a polarity, rather than being guessed."""
    text = str(fields.get("Polarity", ""))
    if "Positive" in text or "Negative" in text:
        return True
    sign = str(fields.get("SecIonPolarity", "")).strip().lower()
    return bool(sign) and (
        sign.startswith(("+", "-")) or "pos" in sign or "neg" in sign
    )


@dataclass
class MassCalibration:
    """Mass calibration parameters for converting time ticks to mass (amu).

    PHI RAW format uses:
        time_usec = time_tick * time_per_channel_psec * 1e-6
        mass_amu = ((time_usec - intercept) / slope)^2
    """

    slope_usec_per_sqrt_amu: float
    intercept_usec: float
    time_per_channel_psec: float

    @classmethod
    def from_phi(
        cls,
        slope_usec_per_sqrt_amu: float,
        intercept_usec: float,
        time_per_channel_psec: float,
    ) -> MassCalibration:
        return cls(
            slope_usec_per_sqrt_amu=slope_usec_per_sqrt_amu,
            intercept_usec=intercept_usec,
            time_per_channel_psec=time_per_channel_psec,
        )

    @classmethod
    def from_mass_time(
        cls,
        mass_per_time: float,
        mass_offset: float,
        time_per_channel_psec: float = 1.0,
    ) -> MassCalibration:
        """Build calibration from PHI's uncalibrated Mass/Time representation.

        PHI/TOF-DR uncalibrated ASC exports use:
            sqrt(mass) = Mass/Time * time_usec + MassOffset
        which is equivalent to the slope/intercept form used internally here.
        """
        if mass_per_time == 0:
            raise ValueError("Mass/Time must be non-zero")
        return cls(
            slope_usec_per_sqrt_amu=1.0 / mass_per_time,
            intercept_usec=-mass_offset / mass_per_time,
            time_per_channel_psec=time_per_channel_psec,
        )

    def time_to_mass(self, time_tick: int | np.ndarray) -> float | np.ndarray:
        """Convert time tick(s) to mass (amu).

        Returns 0.0 for ticks that produce negative sqrt_mass
        (i.e. time_usec < intercept, which means the tick is below
        the calibration range).
        """
        time_usec = np.asarray(time_tick, dtype=np.float64) * self.time_per_channel_psec * 1e-6
        sqrt_mass = (time_usec - self.intercept_usec) / self.slope_usec_per_sqrt_amu
        # Clamp negative values to 0; these ticks are below calibration range.
        sqrt_mass = np.maximum(sqrt_mass, 0.0)
        return sqrt_mass ** 2

    def time_to_sqrt_mass(self, time_tick: int | np.ndarray) -> float | np.ndarray:
        """Convert time tick(s) to sqrt(mass) without clamping.

        Ticks below the calibration intercept produce negative values, kept so
        binning callers can reject them with one comparison instead of a clamp
        plus a downstream ``mass > 0`` filter.
        """
        time_usec = np.asarray(time_tick, dtype=np.float64) * self.time_per_channel_psec * 1e-6
        return (time_usec - self.intercept_usec) / self.slope_usec_per_sqrt_amu

    def mass_to_time_ticks(self, mass_amu: float) -> float:
        """Convert mass (amu) back to time ticks (for mass filter bounds)."""
        sqrt_mass = mass_amu ** 0.5
        time_usec = sqrt_mass * self.slope_usec_per_sqrt_amu + self.intercept_usec
        return time_usec / (self.time_per_channel_psec * 1e-6)


@dataclass
class DatasetMetadata:
    """Instrument and acquisition metadata."""

    source_path: str
    instrument: str
    polarity: str  # "Positive" or "Negative"
    pixel_size_um: float
    image_shape: tuple[int, int]
    mass_range_amu: tuple[float, float]
    n_cycles: int
    is_depth_profile: bool
    raw_metadata: dict[str, str]
    calibration: MassCalibration | None = None
    ion_species: str = ""

    @classmethod
    def from_phi_raw(cls, fields: dict[str, str]) -> DatasetMetadata:
        image_pixels = int(fields.get("ImagePixels", fields.get("Raster Resolution", 256)))
        scan_width = float(fields.get("ScanWidthX", fields.get("Image Size X (um)", 600.0)))
        polarity = polarity_from_phi_fields(fields)
        start_mass = float(fields.get("Start Mass (amu)", 2.0))
        end_mass = float(fields.get("End Mass (amu)", 150.0))
        acquire_type = fields.get("Acquire Type", fields.get("AcquisitionType", "Spectrum"))
        is_depth_profile = acquire_type == "Phased Profile"
        if is_depth_profile:
            cycles = _parse_int_field(fields, "NoSputCycles", "NoFrames", "Cycles")
        else:
            cycles = 1

        # PHI RAW event ticks are already in picoseconds.
        # "Time Per Channel (pSec)" describes the TDC resolution but stored
        # tick values are absolute time in psec, not channel indices.
        raw_tick_tpc = 1.0

        calibrated = fields.get("Calibrated", "").strip().lower()
        mass_time = fields.get("Mass/Time")
        mass_offset = fields.get("MassOffset")
        if calibrated in {"no", "false", "0"} and mass_time and mass_offset:
            calibration = MassCalibration.from_mass_time(
                _parse_first_float(mass_time),
                _parse_first_float(mass_offset),
                raw_tick_tpc,
            )
        else:
            # Mass calibration: use first value of comma-separated pair.
            # No fallback constants here on purpose. Substituting one instrument's
            # slope/intercept for a header that does not carry its own would put a
            # complete, plausible mass axis on every spectrum built from the file,
            # with no downstream signal that the masses are fabricated. Leaving the
            # calibration unset makes the readers refuse the file instead.
            slope_str = fields.get("MassCalSlopeInUSecPerSqrtAMU")
            intercept_str = fields.get("MassCalInterceptInUSec")
            if slope_str is None and intercept_str is None:
                calibration = None
            elif slope_str is None or intercept_str is None:
                missing = (
                    "MassCalSlopeInUSecPerSqrtAMU"
                    if slope_str is None
                    else "MassCalInterceptInUSec"
                )
                raise ValueError(
                    f"PHI RAW header has an incomplete mass calibration: {missing} "
                    "is missing while its counterpart is present"
                )
            else:
                calibration = MassCalibration.from_phi(
                    _parse_first_float(slope_str),
                    _parse_first_float(intercept_str),
                    raw_tick_tpc,
                )

        return cls(
            source_path=fields.get("Acquisition Filename", ""),
            instrument=fields.get("SystemEx", "unknown"),
            polarity=polarity,
            pixel_size_um=scan_width / image_pixels,
            image_shape=(image_pixels, image_pixels),
            mass_range_amu=(start_mass, end_mass),
            n_cycles=cycles,
            is_depth_profile=is_depth_profile,
            raw_metadata=fields,
            calibration=calibration,
            ion_species=fields.get("Ion Species", ""),
        )


@dataclass
class SpectrumDataset:
    """Unified in-memory representation of a TOF-SIMS dataset.

    The spectra_cube has shape (n_cycles, height, width, n_mass_bins).
    For non-depth-profile data, n_cycles=1.
    """

    metadata: DatasetMetadata
    mass_axis: np.ndarray | None = None
    spectra_cube: np.ndarray | None = None
    # False once in-memory preprocessing changes the original source counts or
    # retained mass domain. Re-reading the source RAW would undo that revision.
    raw_event_compatible: bool = True

    @property
    def n_cycles(self) -> int:
        return self.metadata.n_cycles

    @property
    def image_shape(self) -> tuple[int, int]:
        return self.metadata.image_shape

    def get_ion_image(
        self, mass: float, tolerance: float = 0.1, cycle: int = 0,
        *, mass_bounds: tuple[float, float] | None = None,
    ) -> np.ndarray:
        """Extract an ion image from the existing histogram cube.

        Explicit bounds preserve inverse-calibrated endpoints without a
        center/half-width round trip. Spatial integration still has the stored
        cube's mass resolution, including the legacy overlapping-bin fallback.
        """
        if self.spectra_cube is None or self.mass_axis is None:
            raise ValueError("Spectra cube not loaded")
        axis = self.mass_axis
        if mass_bounds is None:
            lo, hi = mass - tolerance, mass + tolerance
        else:
            lo, hi = map(float, mass_bounds)
            if not np.isfinite([lo, hi]).all() or lo >= hi:
                raise ValueError("mass_bounds must be finite increasing bounds")
        mask = (axis >= lo) & (axis <= hi)
        if not mask.any() and axis.size >= 2:
            # Bins are histogram buckets: a narrow peak integration window can
            # fall entirely between bin centers on the coarse display axis
            # (e.g. a 0.07 Da FWHM window on a ~0.3 Da-spaced 500-bin cube),
            # which used to produce an all-zero image for a real peak. Rescue
            # with every bin whose edge range (center midpoints) overlaps the
            # window. Windows that already contain a bin center are untouched.
            mid = (axis[1:] + axis[:-1]) / 2.0
            edges = np.concatenate(
                ([axis[0] - (mid[0] - axis[0])], mid, [axis[-1] + (axis[-1] - mid[-1])])
            )
            mask = (edges[1:] > lo) & (edges[:-1] < hi)
        return self.spectra_cube[cycle][:, :, mask].sum(axis=-1)

    def get_tic_image(self, cycle: int = 0) -> np.ndarray:
        """Total ion count image for a given cycle."""
        if self.spectra_cube is None:
            raise ValueError("Spectra cube not loaded")
        return self.spectra_cube[cycle].sum(axis=-1)

    def get_spectrum(self, x: int, y: int, cycle: int = 0) -> np.ndarray:
        """Single-pixel spectrum."""
        if self.spectra_cube is None:
            raise ValueError("Spectra cube not loaded")
        return self.spectra_cube[cycle, y, x, :]

    def get_region_spectrum(self, roi_mask: np.ndarray, cycle: int = 0) -> np.ndarray:
        """Average spectrum over an ROI mask (bool array matching image_shape).

        Returns a zero array if the mask selects no pixels.
        """
        if self.spectra_cube is None:
            raise ValueError("Spectra cube not loaded")
        if roi_mask.sum() == 0:
            return np.zeros(self.spectra_cube.shape[-1], dtype=np.float64)
        return self.spectra_cube[cycle][roi_mask, :].mean(axis=0)
