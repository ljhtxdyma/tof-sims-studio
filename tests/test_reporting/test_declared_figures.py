"""Declared report figures must not silently disappear from static exports."""
from pathlib import Path

import pytest
from PIL import Image

from tof_sims_studio.reporting import export_static_report_pdf, export_static_report_pptx


EXPORTERS = [("pdf", export_static_report_pdf), ("pptx", export_static_report_pptx)]
MISSING_FIGURES = [
    {"tic": "figures/missing.png"},
    {"total_spectrum": "figures/missing.png"},
    {"depth_tic": "figures/missing.png"},
    {"ion_image_renders": [{"path": "figures/missing.png", "mass": 27}]},
    {"depth_peak_curves": [{"path": "figures/missing.png", "mass": 27}]},
    {"depth_representative_images": [{"path": "figures/missing.png", "cycle": 0}]},
    {"ion_volume_renders": [{"png": "figures/missing.png", "mass": 27}]},
    {"ion_volume_renders": [{"path": "figures/missing.png", "mass": 27}]},
    {"pca_renders": [{"path": "figures/missing.png", "component": 1}]},
    {"kmeans_render": {"path": "figures/missing.png", "n_clusters": 5}},
]


@pytest.mark.parametrize("extension,exporter", EXPORTERS)
@pytest.mark.parametrize("missing", MISSING_FIGURES)
@pytest.mark.parametrize("existing_output", [False, True])
def test_missing_declared_figure_rejects_incomplete_export(
    tmp_path, extension, exporter, missing, existing_output,
):
    # A good figure beside a missing one reproduces the formerly plausible,
    # successful partial report, rather than only testing an empty package.
    Image.new("RGB", (8, 8), "blue").save(tmp_path / "good.png")
    artifacts = {"tic": "good.png", **missing}
    output = tmp_path / f"report.{extension}"
    prior = b"previous user export"
    if existing_output:
        output.write_bytes(prior)

    with pytest.raises(FileNotFoundError, match="figures/missing.png") as error:
        exporter(output, title="test", manifest={"status": "completed"},
                 artifacts=artifacts, warnings=[], package_root=tmp_path)

    assert str(tmp_path) not in str(error.value), "diagnostics use package-relative paths"
    assert output.read_bytes() == prior if existing_output else not output.exists()
    assert not output.with_name(output.name + ".tmp").exists()


@pytest.mark.parametrize("extension,exporter", EXPORTERS)
def test_declared_figure_directory_is_not_a_finished_image(tmp_path, extension, exporter):
    (tmp_path / "figures").mkdir()
    output = tmp_path / f"report.{extension}"
    with pytest.raises(FileNotFoundError, match="figures"):
        exporter(output, title="test", manifest={}, artifacts={"tic": "figures"},
                 warnings=[], package_root=tmp_path)
    assert not output.exists()


@pytest.mark.parametrize("extension,exporter", EXPORTERS)
def test_optional_absent_figures_and_nonfigure_artifacts_are_allowed(tmp_path, extension, exporter):
    output = tmp_path / f"report.{extension}"
    result = exporter(
        output, title="spectrum-only report", manifest={},
        artifacts={"tic": None, "ion_volume_renders": [{}], "peaks": "tables/peaks.csv"},
        warnings=[], package_root=tmp_path,
    )
    assert result == Path(output)
    assert output.is_file()
