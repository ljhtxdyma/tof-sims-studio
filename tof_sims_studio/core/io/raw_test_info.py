"""Structured extraction of PHI RAW acquisition/test information."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tof_sims_studio.config import HEADER_SIZE

_PREAMBLE_SECTION = "__preamble__"


def read_phi_raw_test_info(raw_path: str | Path) -> dict[str, Any]:
    """Read the complete PHI RAW header as structured acquisition information.

    ``PhiRawReader.read_header`` intentionally returns a legacy flat dictionary
    for compatibility. This function preserves the original section structure
    and repeated keys, which matters for acquisition settings such as GCIB and
    Gas Gun values that share names like ``Beam Energy (V)``.
    """
    raw_path = Path(raw_path)
    raw_header_text = _read_raw_header_text(raw_path)
    sections: list[dict[str, Any]] = []
    current = _new_section(_PREAMBLE_SECTION, line_number=1)

    for line_number, raw_line in enumerate(raw_header_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            current["raw_lines"].append(raw_line)
            continue
        if line.startswith("[") and line.endswith("]"):
            sections.append(current)
            current = _new_section(line[1:-1].strip(), line_number=line_number)
            current["raw_lines"].append(raw_line)
            continue

        current["raw_lines"].append(raw_line)
        parsed = _parse_field_line(line)
        if parsed is None:
            current["unparsed_lines"].append(
                {"line_number": line_number, "raw": raw_line}
            )
            continue

        key, delimiter, value = parsed
        field = {
            "key": key,
            "value": value,
            "delimiter": delimiter,
            "line_number": line_number,
            "raw": raw_line,
        }
        current["fields"].append(field)
        current["fields_map"][key] = value

    sections.append(current)
    fields_by_key = _build_fields_by_key(sections)

    return {
        "format": "phi_raw_test_info_v1",
        "source_path": str(raw_path),
        "file_size_bytes": raw_path.stat().st_size,
        "header_size_bytes": HEADER_SIZE,
        "section_count": len(sections),
        "field_count": sum(len(section["fields"]) for section in sections),
        "summary": _build_summary(fields_by_key),
        "sections": sections,
        "fields_by_key": fields_by_key,
        "raw_header_text": raw_header_text,
    }


def write_raw_test_info_artifacts(
    package_root: str | Path,
    raw_path: str | Path,
) -> dict[str, str]:
    """Write complete RAW acquisition/test information into a result package."""
    package_root = Path(package_root)
    metadata_dir = package_root / "metadata"
    metadata_dir.mkdir(parents=True, exist_ok=True)

    info = read_phi_raw_test_info(raw_path)
    (metadata_dir / "raw_test_info.json").write_text(
        json.dumps(info, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (metadata_dir / "raw_test_info.txt").write_text(
        format_raw_test_info_text(info),
        encoding="utf-8",
    )
    return {
        "raw_test_info_json": "metadata/raw_test_info.json",
        "raw_test_info_txt": "metadata/raw_test_info.txt",
    }


def format_raw_test_info_text(info: dict[str, Any]) -> str:
    """Format structured RAW test information as a human-readable text file."""
    lines = [
        "TOF-SIMS Studio RAW Test Information",
        "",
        f"Source path: {info.get('source_path', '')}",
        f"File size bytes: {info.get('file_size_bytes', '')}",
        f"Header size bytes: {info.get('header_size_bytes', '')}",
        f"Section count: {info.get('section_count', '')}",
        f"Field count: {info.get('field_count', '')}",
        "",
        "Summary",
    ]
    summary = info.get("summary", {})
    if isinstance(summary, dict):
        for key, value in summary.items():
            lines.append(f"{key}: {'' if value is None else value}")

    lines.append("")
    lines.append("Sections")
    for section in info.get("sections", []):
        if not isinstance(section, dict):
            continue
        name = str(section.get("name", ""))
        lines.append("")
        lines.append(f"[{name}]")
        for field in section.get("fields", []):
            if not isinstance(field, dict):
                continue
            lines.append(str(field.get("raw", "")))

    return "\n".join(lines) + "\n"


def _read_raw_header_text(raw_path: Path) -> str:
    with raw_path.open("rb") as handle:
        raw = handle.read(HEADER_SIZE)
    return raw.split(b"\x00", 1)[0].decode("ascii", errors="replace")


def _new_section(name: str, *, line_number: int) -> dict[str, Any]:
    return {
        "name": name or _PREAMBLE_SECTION,
        "line_number": int(line_number),
        "fields": [],
        "fields_map": {},
        "raw_lines": [],
        "unparsed_lines": [],
    }


def _parse_field_line(line: str) -> tuple[str, str, str] | None:
    if "=" in line:
        key, _, value = line.partition("=")
        return key.strip(), "=", value.strip()
    if ":" in line:
        key, _, value = line.partition(":")
        return key.strip(), ":", value.strip()
    return None


def _build_fields_by_key(sections: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    fields_by_key: dict[str, list[dict[str, Any]]] = {}
    for section in sections:
        section_name = str(section.get("name", _PREAMBLE_SECTION))
        for field in section.get("fields", []):
            key = str(field["key"])
            fields_by_key.setdefault(key, []).append(
                {
                    "section": section_name,
                    "value": field["value"],
                    "line_number": field["line_number"],
                }
            )
    return fields_by_key


def _first_value(
    fields_by_key: dict[str, list[dict[str, Any]]],
    *keys: str,
) -> str | None:
    fallback: str | None = None
    for key in keys:
        entries = fields_by_key.get(key, [])
        for entry in entries:
            value = str(entry.get("value", ""))
            if fallback is None:
                fallback = value
            if value.strip():
                return value
    return fallback


def _build_summary(fields_by_key: dict[str, list[dict[str, Any]]]) -> dict[str, str | None]:
    return {
        "acquisition_type": _first_value(
            fields_by_key, "Acquire Type", "AcquisitionType"
        ),
        "acquisition_filename": _first_value(
            fields_by_key, "Acquisition Filename", "AcqFilename"
        ),
        "instrument": _first_value(fields_by_key, "SystemEx", "InstrumentModel"),
        "polarity": _first_value(fields_by_key, "Polarity", "SecIonPolarity"),
        "cycle_setting": _first_value(fields_by_key, "Cycles"),
        "no_frames": _first_value(fields_by_key, "NoFrames"),
        "no_sputter_cycles": _first_value(fields_by_key, "NoSputCycles"),
        "frames_per_cycle": _first_value(fields_by_key, "FramesPerCycle"),
        "sputter_gun_type": _first_value(fields_by_key, "Sputter Gun Type"),
        "sputter_gun_setting": _first_value(fields_by_key, "Sputter Gun Setting"),
        "sputter_time_s": _first_value(fields_by_key, "Sputter Time (s)"),
        "sputter_interval_s": _first_value(fields_by_key, "SputterInterval"),
        "primary_species": _first_value(fields_by_key, "AcqPrimSpecies"),
        "ion_species": _first_value(fields_by_key, "Ion Species"),
        "start_mass_amu": _first_value(fields_by_key, "Start Mass (amu)"),
        "end_mass_amu": _first_value(fields_by_key, "End Mass (amu)"),
    }
