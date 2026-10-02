"""IO module for multi-format data readers."""
from __future__ import annotations

from pathlib import Path

from tof_sims_studio.core.io.base_reader import BaseReader as BaseReader
from tof_sims_studio.core.data_model import SpectrumDataset
from tof_sims_studio.core.io.registry import get_readers, register_reader as register_reader

__all__ = [
    "BaseReader",
    "SpectrumDataset",
    "get_readers",
    "open_file",
    "register_reader",
]


def open_file(path: str | Path, **kwargs) -> SpectrumDataset:
    """Auto-detect format and open a TOF-SIMS data file."""
    path = Path(path)
    readers = get_readers()
    for reader_cls in readers:
        reader = reader_cls()
        if reader.supports(path):
            return reader.read(path, **kwargs)
    raise ValueError(f"No reader found for: {path}")
