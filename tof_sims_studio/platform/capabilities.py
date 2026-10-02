"""Declarative capability map for the TOF-SIMS Studio platform.

This registry is intentionally lightweight: it describes what the platform can
do, where the implementation lives, and which validation evidence is required
before the capability is treated as production-ready.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal


CapabilityStatus = Literal["verified", "candidate", "planned"]


@dataclass(frozen=True)
class PlatformCapability:
    """One product capability exposed by the analysis platform."""

    capability_id: str
    stage: str
    title: str
    owner_module: str
    status: CapabilityStatus
    ui_surface: str
    automation: str
    extension_points: tuple[str, ...]
    validation_refs: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def default_platform_capabilities() -> tuple[PlatformCapability, ...]:
    """Return the built-in capability matrix in workflow order."""

    return (
        PlatformCapability(
            capability_id="ingest.phi_raw",
            stage="01_ingest",
            title="PHI RAW reader and metadata extraction",
            owner_module="tof_sims_studio.core.io.phi_raw_reader",
            status="verified",
            ui_surface=(
                "Open / Workspace Sidebar / Spectrum / Images / Results & Activity"
            ),
            automation="Loads headers, calibration, image geometry, and RAW event streams.",
            extension_points=("BaseReader", "core.io.registry", "raw_test_info"),
            validation_refs=(
                "tests/test_phi_raw_reader.py",
                "docs/phi_raw_format_forensics.md",
            ),
        ),
        PlatformCapability(
            capability_id="qc.phi_raw",
            stage="02_qc",
            title="RAW integrity and acquisition QC",
            owner_module="tof_sims_studio.qc.phi_raw_qc",
            status="verified",
            ui_surface="QC / Results & Activity / result package qc/",
            automation="Checks header consistency, record alignment, dimensions, and cycle evidence.",
            extension_points=("qc.models", "results.package"),
            validation_refs=("tests/test_qc/test_phi_raw_qc.py",),
        ),
        PlatformCapability(
            capability_id="calibration.mass_axis",
            stage="03_calibration",
            title="PHI mass-axis reconstruction",
            owner_module="tof_sims_studio.core.data_model.MassCalibration",
            status="verified",
            ui_surface="Spectrum / Peaks / QC / Results & Activity",
            automation="Maps PHI time channels to uncalibrated or calibrated mass axes.",
            extension_points=("MassCalibration", "SpectrumBuilder"),
            validation_refs=(
                "tests/test_validation/test_tofdr_asc_compare.py",
                "docs/phi_raw_format_forensics.md",
            ),
        ),
        PlatformCapability(
            capability_id="profile.depth",
            stage="04_depth",
            title="Streaming depth-profile reconstruction",
            owner_module="tof_sims_studio.pipeline.depth_profile",
            status="verified",
            ui_surface="Profiles / 3D / QC / Results & Activity",
            automation="Builds per-cycle TIC, spectra, guard-record promotion, and log-scale curves.",
            extension_points=("DepthProfileSummary", "write_depth_profile_artifacts"),
            validation_refs=(
                "tests/test_pipeline/test_depth_profile.py",
                "tests/test_validation/test_tofdr_depth_profile_dat.py",
            ),
        ),
        PlatformCapability(
            capability_id="annotation.peak_formula",
            stage="05_annotation",
            title="Peak detection and formula candidates",
            owner_module="tof_sims_studio.pipeline.peak_annotation",
            status="candidate",
            ui_surface="Spectrum / Peaks / QC / Results & Activity",
            automation="Ranks formula and fragment candidates with explicit confidence gating.",
            extension_points=("core.annotation", "resources/tofdr", "plugins.analysis_adapters"),
            validation_refs=("tests/test_analysis/test_peak_annotation.py",),
        ),
        PlatformCapability(
            capability_id="analysis.multivariate",
            stage="06_statistics",
            title="PCA, K-Means, and MCR",
            owner_module="tof_sims_studio.core.analysis",
            status="candidate",
            ui_surface=(
                "Analyze > Multivariate analysis / Images / Results & Activity"
            ),
            automation="Runs exploratory multivariate models after QC passes.",
            extension_points=("core.analysis", "plugins.analysis_adapters"),
            validation_refs=(
                "tests/test_analysis/test_pca.py",
                "tests/test_analysis/test_mcr.py",
                "tests/test_analysis/test_clustering.py",
            ),
        ),
        PlatformCapability(
            capability_id="export.report_package",
            stage="07_reporting",
            title="Auditable result package and report export",
            owner_module="tof_sims_studio.results.package",
            status="verified",
            ui_surface=(
                "Analyze / File > Export / Results & Activity / result package"
            ),
            automation="Writes tables, figures, metadata, warnings, provenance, and HTML report.",
            extension_points=("results.package", "reporting.html_report", "reporting.static_exports"),
            validation_refs=(
                "tests/test_results/test_result_package.py",
                "tests/test_reporting/test_html_report.py",
            ),
        ),
        PlatformCapability(
            capability_id="plugins.open_platform",
            stage="08_plugins",
            title="Gated open-source plugin runtime",
            owner_module="tof_sims_studio.plugins.registry",
            status="candidate",
            ui_surface="Tools > System & Plugins",
            automation="Discovers optional Python and R runtimes without enabling unverified adapters.",
            extension_points=("plugins.registry", "plugins.format_adapters", "plugins.analysis_adapters"),
            validation_refs=("tests/test_plugins/test_registry.py",),
        ),
    )


def capability_matrix_by_stage() -> dict[str, tuple[PlatformCapability, ...]]:
    """Group capabilities by workflow stage."""

    grouped: dict[str, list[PlatformCapability]] = {}
    for capability in default_platform_capabilities():
        grouped.setdefault(capability.stage, []).append(capability)
    return {stage: tuple(items) for stage, items in grouped.items()}
