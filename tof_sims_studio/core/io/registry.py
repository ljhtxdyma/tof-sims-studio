"""Reader registry for available format readers."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tof_sims_studio.core.io.base_reader import BaseReader

_READERS: list[type[BaseReader]] = []


def register_reader(reader_cls: type[BaseReader]) -> type[BaseReader]:
    """Decorator to register a reader."""
    if reader_cls not in _READERS:
        _READERS.append(reader_cls)
    return reader_cls


def get_readers() -> list[type[BaseReader]]:
    """Return all registered reader classes, importing modules as needed."""
    # QC and other modules can import a single reader before this registry is
    # queried. A nonempty list therefore does not mean all builtins are loaded.
    # Python caches these imports; third-party plugins remain opt-in/lazy.
    from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
    from tof_sims_studio.core.io.imzml_reader import ImzMLReader

    register_reader(PhiRawReader)
    register_reader(ImzMLReader)
    return list(_READERS)
