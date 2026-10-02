"""Abstract base class for all data format readers."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from tof_sims_studio.core.data_model import SpectrumDataset


class BaseReader(ABC):
    """Interface all format readers must implement."""

    @abstractmethod
    def read(self, path: Path, **kwargs) -> SpectrumDataset:
        """Read a data file and return a SpectrumDataset."""
        ...

    @abstractmethod
    def supports(self, path: Path) -> bool:
        """Return True if this reader can handle the given file."""
        ...

    @staticmethod
    @abstractmethod
    def file_extensions() -> list[str]:
        """Return supported file extensions, e.g. ['.raw']."""
        ...
