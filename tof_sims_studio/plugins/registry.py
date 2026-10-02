"""Lightweight plugin registry and environment health checks."""
from __future__ import annotations

from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
from typing import Literal

from tof_sims_studio.plugins.r_runtime import (
    RPackageNotInstalledError,
    RRuntimeError,
    RScriptNotFoundError,
    find_rscript,
    r_package_version,
    r_package_versions,
)

PluginRuntime = Literal["python", "r", "external"]


@dataclass(frozen=True)
class PluginCandidate:
    plugin_id: str
    name: str
    runtime: PluginRuntime
    module_name: str | None
    package_name: str | None
    category: str
    status: str
    purpose: str
    risk: str

    def to_dict(self) -> dict[str, str | None]:
        return {
            "plugin_id": self.plugin_id,
            "name": self.name,
            "runtime": self.runtime,
            "module_name": self.module_name,
            "package_name": self.package_name,
            "category": self.category,
            "status": self.status,
            "purpose": self.purpose,
            "risk": self.risk,
        }


@dataclass(frozen=True)
class PluginHealth:
    candidate: PluginCandidate
    available: bool
    version: str
    message: str

    def to_dict(self) -> dict[str, object]:
        data = self.candidate.to_dict()
        data.update(
            {
                "available": self.available,
                "version": self.version,
                "message": self.message,
            }
        )
        return data


def default_plugin_candidates() -> list[PluginCandidate]:
    """Return curated plugin candidates without importing heavy libraries."""
    return [
        PluginCandidate(
            plugin_id="format.pyimzml",
            name="pyimzML",
            runtime="python",
            module_name="pyimzml",
            package_name="pyimzML",
            category="format",
            status="candidate",
            purpose="Read/write standard imzML MSI interchange datasets.",
            risk="Narrow I/O scope; does not validate vendor RAW correctness.",
        ),
        PluginCandidate(
            plugin_id="format.pyspm",
            name="pySPM",
            runtime="python",
            module_name="pySPM",
            package_name="pySPM",
            category="format",
            status="candidate",
            purpose="Candidate IONTOF/SPM importer and ToF-SIMS image helper.",
            risk="Vendor formats are reverse-engineered and require file-level validation.",
        ),
        PluginCandidate(
            plugin_id="analysis.matchms",
            name="matchms",
            runtime="python",
            module_name="matchms",
            package_name="matchms",
            category="analysis",
            status="candidate",
            purpose="Spectrum cleaning, similarity scoring, and library matching.",
            risk="Mostly MS/MS spectrum-oriented; not an MSI image engine.",
        ),
        PluginCandidate(
            plugin_id="analysis.pyopenms",
            name="pyOpenMS",
            runtime="python",
            module_name="pyopenms",
            package_name="pyopenms",
            category="analysis",
            status="candidate",
            purpose="General mass-spectrometry processing backend.",
            risk="Large dependency surface and not ToF-SIMS/MSI-first.",
        ),
        PluginCandidate(
            plugin_id="r.cardinal",
            name="Cardinal",
            runtime="r",
            module_name=None,
            package_name="Cardinal",
            category="analysis",
            status="candidate",
            purpose="MSI preprocessing, segmentation, statistics, and visualization.",
            risk="Requires reproducible R/Bioconductor bridge before adoption.",
        ),
        PluginCandidate(
            plugin_id="r.maldiquant",
            name="MALDIquant",
            runtime="r",
            module_name=None,
            package_name="MALDIquant",
            category="analysis",
            status="candidate",
            purpose="MALDI-style spectrum preprocessing and peak workflows.",
            risk="Not MSI-first; useful only for specific spectrum steps.",
        ),
        PluginCandidate(
            plugin_id="r.msnbase",
            name="MSnbase",
            runtime="r",
            module_name=None,
            package_name="MSnbase",
            category="analysis",
            status="candidate",
            purpose="Bioconductor mass-spectrometry data infrastructure.",
            risk="General/proteomics orientation; requires R bridge validation.",
        ),
    ]


def check_plugin_environment(
    candidates: list[PluginCandidate] | None = None,
) -> list[PluginHealth]:
    """Check candidate availability without importing heavy plugin packages."""
    resolved = default_plugin_candidates() if candidates is None else candidates
    r_versions = _probe_r_versions(resolved)
    return [_check_candidate(candidate, r_versions=r_versions) for candidate in resolved]


def _check_candidate(
    candidate: PluginCandidate,
    *,
    r_versions: dict[str, str] | None = None,
) -> PluginHealth:
    if candidate.runtime == "python":
        available = bool(candidate.module_name and find_spec(candidate.module_name))
        pkg_version = _package_version(candidate.package_name) if available else "not_installed"
        message = "available" if available else "Python package is not installed"
        return PluginHealth(candidate, available, pkg_version, message)

    if candidate.runtime == "r":
        rscript = find_rscript()
        if not rscript:
            return PluginHealth(
                candidate,
                False,
                "not_checked",
                "Rscript was not found; set TOF_SIMS_RSCRIPT or install the tof-sims-r runtime",
            )
        if not candidate.package_name:
            return PluginHealth(candidate, True, "unknown", f"Rscript available via {rscript}")
        if r_versions is not None and candidate.package_name in r_versions:
            package_version = r_versions[candidate.package_name]
            if package_version == "__NOT_INSTALLED__":
                return PluginHealth(
                    candidate,
                    False,
                    "not_installed",
                    f"R package {candidate.package_name} is not installed",
                )
            return PluginHealth(
                candidate,
                True,
                package_version,
                f"available via {rscript}",
            )
        try:
            package_version = r_package_version(candidate.package_name, timeout_s=30)
        except RPackageNotInstalledError as exc:
            return PluginHealth(candidate, False, "not_installed", str(exc))
        except RScriptNotFoundError as exc:
            return PluginHealth(candidate, False, "not_checked", str(exc))
        except RRuntimeError as exc:
            return PluginHealth(candidate, False, "not_checked", str(exc))
        return PluginHealth(
            candidate,
            True,
            package_version,
            f"available via {rscript}",
        )

    return PluginHealth(candidate, False, "not_checked", "Unsupported plugin runtime")


def _probe_r_versions(candidates: list[PluginCandidate]) -> dict[str, str] | None:
    packages = tuple(
        candidate.package_name
        for candidate in candidates
        if candidate.runtime == "r" and candidate.package_name
    )
    if len(packages) <= 1:
        return None
    rscript = find_rscript()
    if not rscript:
        return None
    try:
        return r_package_versions(packages, timeout_s=30, rscript=rscript)
    except (RScriptNotFoundError, RRuntimeError):
        return None


def _package_version(package_name: str | None) -> str:
    if not package_name:
        return "unknown"
    try:
        return version(package_name)
    except PackageNotFoundError:
        return "unknown"
