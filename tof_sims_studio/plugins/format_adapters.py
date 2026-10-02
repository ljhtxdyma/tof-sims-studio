"""Optional data-format plugin adapters."""
from __future__ import annotations

from dataclasses import dataclass
import importlib
from pathlib import Path
from typing import Any

import numpy as np

from tof_sims_studio.plugins.base import (
    BasePluginAdapter,
    PluginExecutionError,
)


@dataclass(frozen=True)
class FormatMetadata:
    plugin_id: str
    path: str
    format_name: str
    metadata: dict[str, object]

    def to_dict(self) -> dict[str, object]:
        return {
            "plugin_id": self.plugin_id,
            "path": self.path,
            "format_name": self.format_name,
            "metadata": self.metadata,
        }


class PyImzMLAdapter(BasePluginAdapter):
    """Lazy pyimzML bridge for standard MSI interchange data."""

    plugin_id = "format.pyimzml"
    display_name = "pyimzML"
    dependencies = ("pyimzml",)
    capabilities = (
        "format.detect.imzml",
        "format.read_metadata.imzml",
        "format.read_spectrum.imzml",
    )
    supported_extensions = (".imzml",)

    def is_supported_path(self, path: str | Path) -> bool:
        return Path(path).suffix.lower() in self.supported_extensions

    def read_metadata(self, path: str | Path, *, sample_spectrum: bool = True) -> FormatMetadata:
        self.ensure_available()
        parser = self._open_parser(path)
        coordinates = getattr(parser, "coordinates", ())
        coordinate_count = _safe_len(coordinates)
        metadata: dict[str, object] = {
            "coordinate_count": coordinate_count,
            "first_coordinate": _first_coordinate(coordinates),
        }

        if sample_spectrum and coordinate_count:
            mzs, intensities = parser.getspectrum(0)
            mz_array = np.asarray(mzs, dtype=np.float64)
            intensity_array = np.asarray(intensities, dtype=np.float64)
            metadata.update(
                {
                    "first_spectrum_points": int(mz_array.size),
                    "first_spectrum_total_intensity": float(intensity_array.sum()),
                    "first_mz_range": _numeric_range(mz_array),
                }
            )

        return FormatMetadata(
            plugin_id=self.plugin_id,
            path=str(path),
            format_name="imzML",
            metadata=metadata,
        )

    def read_spectrum(self, path: str | Path, index: int) -> tuple[np.ndarray, np.ndarray]:
        self.ensure_available()
        parser = self._open_parser(path)
        mzs, intensities = parser.getspectrum(index)
        return (
            np.asarray(mzs, dtype=np.float64),
            np.asarray(intensities, dtype=np.float64),
        )

    def _open_parser(self, path: str | Path):
        try:
            parser_module = importlib.import_module("pyimzml.ImzMLParser")
            parser_type = getattr(parser_module, "ImzMLParser")
            return parser_type(str(path))
        except Exception as exc:  # pragma: no cover - plugin-specific failures
            raise PluginExecutionError(f"pyimzML failed to open {path}: {exc}") from exc


class PySPMAdapter(BasePluginAdapter):
    """Lazy pySPM bridge for IONTOF/SPM family files."""

    plugin_id = "format.pyspm"
    display_name = "pySPM"
    dependencies = ("pySPM",)
    capabilities = (
        "format.detect.iontof",
        "format.read_metadata.iontof",
        "format.inspect_peak_lists.iontof",
    )
    supported_extensions = (".ita", ".itm", ".its", ".itax")

    def is_supported_path(self, path: str | Path) -> bool:
        return Path(path).suffix.lower() in self.supported_extensions

    def read_metadata(self, path: str | Path) -> FormatMetadata:
        self.ensure_available()
        obj = self._open_iontof_file(path)
        metadata = {
            "object_type": type(obj).__name__,
            "has_get_peak_list": callable(getattr(obj, "get_peak_list", None)),
            "has_show_spectrum": callable(getattr(obj, "show_spectrum", None)),
        }
        metadata.update(_collect_numeric_attrs(obj, ("sx", "sy", "sf", "k0", "scale")))
        return FormatMetadata(
            plugin_id=self.plugin_id,
            path=str(path),
            format_name=Path(path).suffix.lower().lstrip(".").upper(),
            metadata=metadata,
        )

    def _open_iontof_file(self, path: str | Path):
        try:
            module = importlib.import_module("pySPM")
            opener = getattr(module, "ITA", None) or getattr(module, "ITM", None)
            if opener is None:
                raise AttributeError("pySPM exposes neither ITA nor ITM")
            try:
                return opener(str(path), readonly=True)
            except TypeError:
                return opener(str(path))
        except Exception as exc:  # pragma: no cover - plugin-specific failures
            raise PluginExecutionError(f"pySPM failed to open {path}: {exc}") from exc


def detect_format_adapters(path: str | Path) -> list[BasePluginAdapter]:
    """Return format adapters whose extension filters match *path*."""
    adapters: list[BasePluginAdapter] = [PyImzMLAdapter(), PySPMAdapter()]
    return [
        adapter
        for adapter in adapters
        if getattr(adapter, "is_supported_path")(path)
    ]


def _safe_len(value: Any) -> int:
    try:
        return int(len(value))
    except TypeError:
        return -1


def _first_coordinate(coordinates: Any) -> list[int | float] | None:
    try:
        first = next(iter(coordinates))
    except StopIteration:
        return None
    except TypeError:
        return None
    if isinstance(first, tuple):
        return list(first)
    if isinstance(first, list):
        return first
    return [first]


def _numeric_range(values: np.ndarray) -> list[float] | None:
    if values.size == 0:
        return None
    return [float(np.min(values)), float(np.max(values))]


def _collect_numeric_attrs(obj: object, names: tuple[str, ...]) -> dict[str, object]:
    values: dict[str, object] = {}
    for name in names:
        value = getattr(obj, name, None)
        if isinstance(value, (int, float, str, bool)):
            values[name] = value
    return values
