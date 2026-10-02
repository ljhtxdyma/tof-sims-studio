"""Optional analysis plugin adapters."""
from __future__ import annotations

from dataclasses import dataclass
import importlib
from pathlib import Path
from typing import Any

import numpy as np

from tof_sims_studio.plugins.base import (
    BasePluginAdapter,
    PluginAdapterHealth,
    PluginExecutionError,
    PluginUnavailableError,
)
from tof_sims_studio.plugins import r_runtime
from tof_sims_studio.plugins.r_runtime import (
    RPackageNotInstalledError,
    RRuntimeError,
    RScriptNotFoundError,
)


@dataclass(frozen=True)
class SpectrumSimilarity:
    plugin_id: str
    score: float
    matches: int | None
    method: str

    def to_dict(self) -> dict[str, object]:
        return {
            "plugin_id": self.plugin_id,
            "score": self.score,
            "matches": self.matches,
            "method": self.method,
        }


class MatchMSAdapter(BasePluginAdapter):
    """Lazy matchms bridge for spectral similarity and library-search steps."""

    plugin_id = "analysis.matchms"
    display_name = "matchms"
    dependencies = ("matchms",)
    capabilities = (
        "analysis.spectrum_container",
        "analysis.cosine_similarity",
        "analysis.library_matching_candidate",
    )

    def create_spectrum(
        self,
        mz: np.ndarray | list[float],
        intensities: np.ndarray | list[float],
        *,
        metadata: dict[str, object] | None = None,
    ):
        self.ensure_available()
        try:
            module = importlib.import_module("matchms")
            spectrum_type = getattr(module, "Spectrum")
            return spectrum_type(
                mz=np.asarray(mz, dtype=np.float64),
                intensities=np.asarray(intensities, dtype=np.float64),
                metadata={} if metadata is None else metadata,
            )
        except Exception as exc:  # pragma: no cover - plugin-specific failures
            raise PluginExecutionError(f"matchms failed to create Spectrum: {exc}") from exc

    def cosine_similarity(
        self,
        query_mz: np.ndarray | list[float],
        query_intensities: np.ndarray | list[float],
        reference_mz: np.ndarray | list[float],
        reference_intensities: np.ndarray | list[float],
        *,
        tolerance: float = 0.1,
    ) -> SpectrumSimilarity:
        self.ensure_available()
        try:
            similarity_module = importlib.import_module("matchms.similarity")
            cosine_type = getattr(similarity_module, "CosineGreedy")
            method = cosine_type(tolerance=tolerance)
            raw_score = method.pair(
                self.create_spectrum(query_mz, query_intensities),
                self.create_spectrum(reference_mz, reference_intensities),
            )
            score, matches = _coerce_matchms_score(raw_score)
            return SpectrumSimilarity(
                plugin_id=self.plugin_id,
                score=score,
                matches=matches,
                method="CosineGreedy",
            )
        except PluginExecutionError:
            raise
        except Exception as exc:  # pragma: no cover - plugin-specific failures
            raise PluginExecutionError(f"matchms cosine similarity failed: {exc}") from exc


class PyOpenMSAdapter(BasePluginAdapter):
    """Lazy pyOpenMS bridge for generic mass-spectrometry processing."""

    plugin_id = "analysis.pyopenms"
    display_name = "pyOpenMS"
    dependencies = ("pyopenms",)
    capabilities = (
        "analysis.runtime_metadata",
        "format.read_metadata.mzml",
        "analysis.openms_algorithm_candidate",
    )

    def runtime_metadata(self) -> dict[str, object]:
        self.ensure_available()
        try:
            module = importlib.import_module("pyopenms")
            return {
                "version": getattr(module, "__version__", "unknown"),
                "has_MSExperiment": hasattr(module, "MSExperiment"),
                "has_MzMLFile": hasattr(module, "MzMLFile"),
            }
        except Exception as exc:  # pragma: no cover - plugin-specific failures
            raise PluginExecutionError(f"pyOpenMS runtime probe failed: {exc}") from exc

    def read_mzml_metadata(self, path: str | Path) -> dict[str, object]:
        self.ensure_available()
        try:
            module = importlib.import_module("pyopenms")
            experiment = module.MSExperiment()
            loader = module.MzMLFile()
            loader.load(str(path), experiment)
            spectrum_count = _safe_size(experiment)
            chromatogram_count = _safe_chromatogram_count(experiment)
            return {
                "path": str(path),
                "spectrum_count": spectrum_count,
                "chromatogram_count": chromatogram_count,
            }
        except Exception as exc:  # pragma: no cover - plugin-specific failures
            raise PluginExecutionError(f"pyOpenMS failed to read {path}: {exc}") from exc


class RBioconductorAdapter(BasePluginAdapter):
    """Lazy R package bridge for Bioconductor/CRAN mass-spec plugins."""

    dependencies = ()
    capabilities = (
        "r.package_probe",
        "r.script_bridge_candidate",
    )

    def __init__(self, *, plugin_id: str, package_name: str, display_name: str | None = None):
        self.plugin_id = plugin_id
        self.package_name = package_name
        self.display_name = package_name if display_name is None else display_name

    def health(self) -> PluginAdapterHealth:
        try:
            version = self.package_version()
        except PluginUnavailableError as exc:
            return PluginAdapterHealth(
                plugin_id=self.plugin_id,
                adapter=type(self).__name__,
                available=False,
                capabilities=self.capabilities,
                message=str(exc),
            )
        except PluginExecutionError as exc:
            return PluginAdapterHealth(
                plugin_id=self.plugin_id,
                adapter=type(self).__name__,
                available=False,
                capabilities=self.capabilities,
                message=str(exc),
            )

        rscript = r_runtime.find_rscript() or "Rscript"
        return PluginAdapterHealth(
            plugin_id=self.plugin_id,
            adapter=type(self).__name__,
            available=True,
            capabilities=self.capabilities,
            message=f"{self.package_name} {version} available via {rscript}",
        )

    def ensure_available(self) -> None:
        self.package_version()

    def package_version(self, *, timeout_s: int = 30) -> str:
        try:
            return r_runtime.r_package_version(self.package_name, timeout_s=timeout_s)
        except RScriptNotFoundError as exc:
            raise PluginUnavailableError(f"{self.plugin_id} requires Rscript: {exc}") from exc
        except RPackageNotInstalledError as exc:
            raise PluginUnavailableError(str(exc)) from exc
        except RRuntimeError as exc:
            raise PluginExecutionError(str(exc)) from exc


def _coerce_matchms_score(raw_score: Any) -> tuple[float, int | None]:
    if isinstance(raw_score, dict):
        return float(raw_score.get("score", 0.0)), _optional_int(raw_score.get("matches"))

    if hasattr(raw_score, "dtype") and getattr(raw_score.dtype, "names", None):
        names = raw_score.dtype.names
        score = raw_score["score"] if "score" in names else raw_score[names[0]]
        matches = raw_score["matches"] if "matches" in names else None
        return float(score), _optional_int(matches)

    if isinstance(raw_score, (tuple, list)):
        score = raw_score[0] if raw_score else 0.0
        matches = raw_score[1] if len(raw_score) > 1 else None
        return float(score), _optional_int(matches)

    score_attr = getattr(raw_score, "score", None)
    matches_attr = getattr(raw_score, "matches", None)
    if score_attr is not None:
        return float(score_attr), _optional_int(matches_attr)

    return float(raw_score), None


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_size(experiment: object) -> int | None:
    for name in ("size", "__len__"):
        value = getattr(experiment, name, None)
        if callable(value):
            try:
                return int(value())
            except TypeError:
                continue
    return None


def _safe_chromatogram_count(experiment: object) -> int | None:
    value = getattr(experiment, "getNrChromatograms", None)
    if not callable(value):
        return None
    return int(value())
