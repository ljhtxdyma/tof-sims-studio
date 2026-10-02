"""Shared constants for TOF-SIMS Studio."""
from __future__ import annotations

# PHI RAW file format constants
HEADER_SIZE: int = 20_000
"""Size of the ASCII header in PHI RAW files (bytes)."""

CHUNK_SIZE: int = 32 * 1024 * 1024
"""Default I/O chunk size for streaming reads (32 MB)."""

RECORD_SIZE: int = 8
"""Size of a single event record in bytes (time_word + pixel_word)."""

TIME_STATUS_ION: int = 0x20
"""Bits 26-31 of time word for a valid ion event."""

TIME_STATUS_ION_MAX: int = 0x21
"""Highest observed ion status; 0x21 carries one 26-bit time tick overflow."""

TIME_TICK_MASK: int = 0x03FF_FFFF
"""Lower 26 bits of time word encoding the time-of-flight tick."""

TIME_TICK_WRAP: int = TIME_TICK_MASK + 1
"""Tick increment represented by an ion status overflow."""

PIXEL_WORD_LIMIT: int = 0x0200_0000
"""Pixel words at or above this value are invalid (not an image-size limit)."""

PIXEL_COORD_MASK: int = 0x07FF
"""Retain the 11-bit lateral coordinate fields; image bounds are checked later."""

PIXEL_Y_SHIFT: int = 11
"""Bit offset of Y in the pixel word; higher non-coordinate bits stay ignored."""

# Defaults
DEFAULT_N_MASS_BINS: int = 500
"""Default number of mass bins for spectra cube construction."""
