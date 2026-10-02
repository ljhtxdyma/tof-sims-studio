from tof_sims_studio.platform import (
    capability_matrix_by_stage,
    default_platform_capabilities,
)


def test_platform_capability_ids_are_unique_and_ordered():
    capabilities = default_platform_capabilities()
    ids = [capability.capability_id for capability in capabilities]

    assert len(ids) == len(set(ids))
    assert ids[0] == "ingest.phi_raw"
    assert ids[-1] == "plugins.open_platform"


def test_platform_capabilities_have_handoff_metadata():
    for capability in default_platform_capabilities():
        assert capability.stage
        assert capability.title
        assert capability.owner_module.startswith("tof_sims_studio.")
        assert capability.status in {"verified", "candidate", "planned"}
        assert capability.ui_surface
        assert capability.automation
        assert capability.extension_points
        assert capability.validation_refs


def test_capability_matrix_groups_by_stage():
    grouped = capability_matrix_by_stage()

    assert "01_ingest" in grouped
    assert grouped["01_ingest"][0].capability_id == "ingest.phi_raw"
    assert grouped["08_plugins"][0].status == "candidate"


def test_platform_capability_ui_surfaces_match_current_workbench():
    surfaces = {
        capability.capability_id: capability.ui_surface
        for capability in default_platform_capabilities()
    }

    assert surfaces == {
        "ingest.phi_raw": (
            "Open / Workspace Sidebar / Spectrum / Images / Results & Activity"
        ),
        "qc.phi_raw": "QC / Results & Activity / result package qc/",
        "calibration.mass_axis": "Spectrum / Peaks / QC / Results & Activity",
        "profile.depth": "Profiles / 3D / QC / Results & Activity",
        "annotation.peak_formula": "Spectrum / Peaks / QC / Results & Activity",
        "analysis.multivariate": (
            "Analyze > Multivariate analysis / Images / Results & Activity"
        ),
        "export.report_package": (
            "Analyze / File > Export / Results & Activity / result package"
        ),
        "plugins.open_platform": "Tools > System & Plugins",
    }

    retired_surface_names = {
        "Run Inspector",
        "Depth tab",
        "Multivariate tab",
        "Report tab",
        "Plugin Health",
    }
    assert not any(
        retired_name in surface
        for retired_name in retired_surface_names
        for surface in surfaces.values()
    )
