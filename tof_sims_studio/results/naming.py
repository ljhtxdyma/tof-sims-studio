"""Portable, bounded directory names for generated report packages."""
from __future__ import annotations

import hashlib
import string


_MAX_BASENAME_BYTES = 120
_MAX_BASENAME_UTF16_UNITS = 120
_UNSAFE_CHARACTERS = frozenset('<>:"/\\|?*')


def report_package_name(source_stem: str, *, prefix: str) -> str:
    """Preserve short names; bound long/unsafe names with a stable digest.

    This changes only the generated directory component. The report's project
    name, source filename/path and audit evidence retain the original values.
    Budget in both UTF-8 bytes and UTF-16 units, leaving room for the allocator's
    numeric suffix and the report's nested artifact paths on typical systems.
    Atomic package allocation still handles repeated runs and name collisions.
    """
    if (not prefix or len(prefix) > 32
            or any(char not in string.ascii_letters + string.digits + "_-" for char in prefix)):
        raise ValueError("report prefix must be 1-32 ASCII letters, digits, underscores or hyphens")
    if not isinstance(source_stem, str):
        raise TypeError("source_stem must be a string")
    safe_stem = "".join(
        "_" if char in _UNSAFE_CHARACTERS or ord(char) < 32 else char
        for char in source_stem
    ).rstrip(" .") or "sample"
    candidate = f"{prefix}_{safe_stem}"
    if (safe_stem == source_stem
            and len(candidate.encode("utf-8")) <= _MAX_BASENAME_BYTES
            and len(candidate.encode("utf-16-le")) // 2 <= _MAX_BASENAME_UTF16_UNITS):
        return candidate

    digest = hashlib.sha256(source_stem.encode("utf-8")).hexdigest()[:12]
    head, tail = f"{prefix}_", f"_{digest}"
    bytes_left = _MAX_BASENAME_BYTES - len((head + tail).encode("utf-8"))
    units_left = _MAX_BASENAME_UTF16_UNITS - len(head + tail)
    retained = []
    for char in safe_stem:
        char_bytes = len(char.encode("utf-8"))
        char_units = len(char.encode("utf-16-le")) // 2
        if char_bytes > bytes_left or char_units > units_left:
            break
        retained.append(char)
        bytes_left -= char_bytes
        units_left -= char_units
    return head + "".join(retained) + tail
