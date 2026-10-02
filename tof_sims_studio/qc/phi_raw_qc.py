"""PHI RAW quick QC checks."""
from __future__ import annotations

from pathlib import Path
import re

import numpy as np

from tof_sims_studio.config import HEADER_SIZE, RECORD_SIZE
from tof_sims_studio.core.data_model import (
    DatasetMetadata,
    phi_header_states_polarity,
)
from tof_sims_studio.core.event_parser import parse_events_numpy
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
from tof_sims_studio.validation.module_gate import require_modules_approved_for_new_pipeline

from tof_sims_studio.qc.models import QCSummary


_SUMMARY_RAW_HEADER_KEYS = (
    "AcquisitionType",
    "NoFrames",
    "NoSputCycles",
    "FramesPerCycle",
    "Acquire Type",
    "Polarity",
    "Cycles",
    "Raster Resolution",
    "SystemEx",
    "MassCalSlopeInUSecPerSqrtAMU",
    "MassCalInterceptInUSec",
    "Ion Species",
    "Start Mass (amu)",
    "End Mass (amu)",
)


def _has_trusted_phi_system_signature(value: str) -> bool:
    """Return whether the SystemEx field looks like a known PHI/TOF-SIMS system."""
    value = value.strip().lower()
    if not value:
        return False

    collapsed = re.sub(r"[^a-z0-9]+", "", value)
    if "notphi" in collapsed:
        return False

    words = re.findall(r"[a-z0-9]+", value)
    return any(
        word == "phi" or word.startswith("nanotof") or word.startswith("trift")
        for word in words
    ) or "tofsims" in collapsed or ("tof" in words and "sims" in words)


def _has_phi_raw_header_signature(fields: dict[str, str]) -> bool:
    """Return whether the parsed header contains PHI/TOF-SIMS signatures."""

    def _has_value(name: str) -> bool:
        return bool(fields.get(name, "").strip())

    has_acquisition_signature = (
        _has_value("Acquire Type")
        and _has_value("Polarity")
        and _has_value("Cycles")
        and (_has_value("ImagePixels") or _has_value("Raster Resolution"))
    )

    system_ex_value = fields.get("SystemEx", "").strip()
    has_system_ex = bool(system_ex_value)
    has_valid_system_ex = (
        _has_trusted_phi_system_signature(system_ex_value) if has_system_ex else False
    )
    if has_system_ex and not has_valid_system_ex:
        return False

    strong_signature_count = (
        int(has_acquisition_signature)
        + int(_has_value("MassCalSlopeInUSecPerSqrtAMU"))
        + int(_has_value("MassCalInterceptInUSec"))
        + int(_has_value("Ion Species"))
        + int(has_valid_system_ex)
    )

    return strong_signature_count >= 2


def _normalize_polarity(raw_value: str) -> str:
    raw = raw_value.strip().lower()
    if "positive" in raw:
        return "Positive"
    if "negative" in raw:
        return "Negative"
    return "Unknown"


def _fallback_metadata(path: Path, fields: dict[str, str]) -> DatasetMetadata:
    return DatasetMetadata(
        source_path=str(path),
        instrument="unknown",
        polarity="Unknown",
        # Conservative defaults for corrupted/missing metadata.
        pixel_size_um=0.0,
        image_shape=(0, 0),
        mass_range_amu=(0.0, 0.0),
        n_cycles=1,
        is_depth_profile=False,
        raw_metadata=fields,
        calibration=None,
        ion_species=fields.get("Ion Species", ""),
    )


def _raw_header_subset(fields: dict[str, str]) -> dict[str, str]:
    return {key: fields[key] for key in _SUMMARY_RAW_HEADER_KEYS if key in fields}


def run_phi_raw_qc(path: str | Path, *, sample_records: int = 50_000) -> QCSummary:
    """Run a quick QC pass over a PHI RAW file without full parsing."""
    if sample_records < 0:
        raise ValueError("sample_records must be non-negative")

    raw_path = Path(path)
    file_size = raw_path.stat().st_size
    data_size = max(0, file_size - HEADER_SIZE)

    record_alignment_ok = (data_size % RECORD_SIZE) == 0
    warnings: list[str] = []
    if not record_alignment_ok:
        warnings.append("Raw data region is not aligned to RECORD_SIZE.")

    fields = PhiRawReader().read_header(raw_path)
    raw_header = _raw_header_subset(fields)
    header_ok = _has_phi_raw_header_signature(fields)
    header_trusted = header_ok
    metadata_defaulted = False
    has_system_ex = bool(fields.get("SystemEx", "").strip())
    system_ex_trusted = _has_trusted_phi_system_signature(fields.get("SystemEx", "").strip())

    if not header_ok:
        if has_system_ex and not system_ex_trusted:
            warnings.append(
                "PHI RAW header signature is untrusted; metadata has been defaulted."
            )
        else:
            warnings.append("PHI RAW header is empty or missing required fields.")
        warnings.append("PHI RAW metadata was defaulted due to header trust issue.")
    if file_size < HEADER_SIZE:
        warnings.append("PHI RAW file is smaller than expected PHI RAW header size.")
        header_ok = False
        header_trusted = False

    if not header_ok:
        metadata_defaulted = True
        header_trusted = False
        metadata = _fallback_metadata(raw_path, fields)
    else:
        try:
            metadata = DatasetMetadata.from_phi_raw(fields)
        except Exception as exc:
            warnings.append(f"Failed to parse PHI RAW metadata: {exc}")
            warnings.append("PHI RAW metadata was defaulted due to parse failure.")
            metadata = _fallback_metadata(raw_path, fields)
            metadata_defaulted = True
            header_ok = False
            header_trusted = False

    if not metadata_defaulted and not phi_header_states_polarity(fields):
        # Formula assignment is polarity-dependent, so an unstated ion mode must
        # not pass as a measured one: the fallback would put anion formulas on
        # cation peaks with full confidence.
        warnings.append(
            f"Header states no ion polarity; assuming {metadata.polarity}. "
            "Formula assignments are polarity-dependent and may be wrong."
        )

    if not metadata_defaulted and not metadata.is_depth_profile:
        # PHI headers carry an interleaved-profiling flag ("Interleaved Phase
        # Active" / "InterleavedProfile"), but depth classification keys only off
        # Acquire Type == "Phased Profile". An interleaved acquisition would then
        # be read by _read_single_cycle, summing every frame into one spectrum with
        # no warning -- silent loss of the depth axis. No interleaved file exists in
        # Examples/, so the classification is deliberately left alone (AGENTS.md
        # requires comparison evidence before changing depth logic); this only makes
        # the collapse visible instead of silent.
        interleaved = any(
            fields.get(key, "").strip().lower() in {"true", "yes", "1"}
            for key in ("Interleaved Phase Active", "InterleavedProfile")
        )
        if interleaved:
            warnings.append(
                "Header reports interleaved profiling but Acquire Type is "
                f"{fields.get('Acquire Type', fields.get('AcquisitionType', 'unknown'))!r}; "
                "the file is being read as a single spectrum and any depth axis "
                "will be collapsed."
            )
            header_trusted = False

    if not metadata_defaulted and metadata.calibration is None:
        # No mass calibration means no mass axis. The readers refuse such a file,
        # so QC must not hand it to auto-analysis as a trusted header -- otherwise
        # the run reaches the reader and dies there instead of being declined here.
        warnings.append(
            "PHI RAW header carries no mass calibration "
            "(needs Mass/Time + MassOffset, or MassCalSlopeInUSecPerSqrtAMU + "
            "MassCalInterceptInUSec)."
        )
        header_trusted = False

    data_type = "unknown" if metadata_defaulted else (
        "depth_profile" if metadata.is_depth_profile else "spectrum"
    )

    max_sampled_bytes = sample_records * RECORD_SIZE
    sampled_bytes = min(data_size, max_sampled_bytes)
    sampled_bytes -= sampled_bytes % RECORD_SIZE

    sampled_records = sampled_bytes // RECORD_SIZE
    if sampled_records > 0:
        require_modules_approved_for_new_pipeline(("event_parser",))
        with raw_path.open("rb") as fh:
            fh.seek(HEADER_SIZE)
            raw_data = fh.read(sampled_bytes)
        ticks, xs, ys = parse_events_numpy(raw_data)
        valid_event_fraction = float(ticks.size) / sampled_records
    else:
        ticks = np.array([], dtype=np.uint32)
        valid_event_fraction = 0.0
        xs = np.array([], dtype=np.uint16)
        ys = np.array([], dtype=np.uint16)

    height, width = metadata.image_shape
    if width > 0 and height > 0 and xs.size > 0 and (
        np.any(xs >= width) or np.any(ys >= height)
    ):
        warnings.append("Event coordinates exceed declared image shape.")

    summary_metadata: dict[str, object] = {
        "instrument": metadata.instrument,
        "polarity": metadata.polarity,
        "image_shape": [metadata.image_shape[0], metadata.image_shape[1]],
        "mass_range_amu": [
            float(metadata.mass_range_amu[0]),
            float(metadata.mass_range_amu[1]),
        ],
        "n_cycles": int(metadata.n_cycles),
        "is_depth_profile": bool(metadata.is_depth_profile),
        "ion_species": metadata.ion_species,
        "metadata_defaulted": bool(metadata_defaulted),
        "header_trusted": bool(header_trusted),
        "raw_header": raw_header,
    }

    return QCSummary(
        file_path=str(raw_path),
        file_size_bytes=int(file_size),
        data_type=data_type,
        header_ok=header_ok,
        record_alignment_ok=record_alignment_ok,
        sampled_records=sampled_records,
        valid_event_fraction=valid_event_fraction,
        metadata=summary_metadata,
        warnings=warnings,
    )
