"""Completed optional fits publish their actual figures and tables in reports."""
import csv
from importlib import import_module
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from threadpoolctl import threadpool_limits

from tof_sims_studio.core.analysis import clustering, pca
from tof_sims_studio.pipeline import auto_analyze as auto
from tof_sims_studio.pipeline import multivariate
from tof_sims_studio.reporting import export_static_report_pdf, export_static_report_pptx
from tof_sims_studio.reporting.static_exports import _collect_figure_artifacts
from tof_sims_studio.results import ResultPackage, ResultPackageWriter


def _outputs(monkeypatch, tmp_path, *, fit_error=None, budget=None):
    source = tmp_path / "synthetic.raw"
    source.write_bytes(b"Synthetic source: acquisition is injected, fits and reports are real.")
    root = tmp_path / "package"
    package = ResultPackage.create(root=root, project_name="visible fits", input_files=[source],
                                   data_type="spectrum", pipeline_version="test")
    writer = ResultPackageWriter(package)
    writer.initialize()
    cube = np.array([
        [40, 1, 3, 2, 4], [3, 45, 2, 4, 1], [3, 4, 41, 1, 3],
        [1, 2, 5, 43, 3], [2, 4, 3, 5, 47], [35, 7, 4, 2, 3],
        [8, 36, 3, 4, 5], [6, 4, 32, 9, 5], [3, 8, 6, 30, 7],
    ], dtype=np.uint32).reshape(1, 3, 3, 5)
    dataset = SimpleNamespace(
        spectra_cube=cube, mass_axis=np.arange(1., 6.), raw_event_compatible=False,
        metadata=SimpleNamespace(polarity="Positive", is_depth_profile=False),
        get_tic_image=lambda **_k: cube[0].sum(axis=-1),
        get_ion_image=lambda **_k: cube[0, :, :, 1],
    )
    peak = {"mass": 2., "intensity": int(cube[0, :, :, 1].sum()), "index": 1}
    monkeypatch.setattr(auto, "PhiRawReader", lambda: SimpleNamespace(read=lambda *_a, **_k: dataset))
    monkeypatch.setattr(auto, "find_peaks", lambda *_a, **_k: [dict(peak)])
    monkeypatch.setattr(auto, "_write_annotation_outputs", lambda *_a, **_k: (
        {"_canonical_peaks": [dict(peak)]}, []))
    monkeypatch.setattr(pca, "is_xpu_available", lambda: False)
    monkeypatch.setattr(clustering, "is_xpu_available", lambda: False)
    if fit_error:
        def fail(*_a, **_k):
            raise ValueError("Synthetic fit failure")
        monkeypatch.setattr(auto, f"run_{fit_error}", fail)
    if budget is not None:
        monkeypatch.setattr(multivariate, "MAX_INPUT_VALUES", budget)
        monkeypatch.setattr(auto, "MAX_INPUT_VALUES", budget)
    observed = {}
    image_writer, spectrum_writer = auto.write_image_figure, auto.write_spectrum_figure

    def image(values, path, **kwargs):
        observed[Path(path).name] = (np.array(values), dict(kwargs))
        return image_writer(values, path, **kwargs)

    def spectrum(axis, values, path, **kwargs):
        observed[Path(path).name] = (np.array(values), dict(kwargs))
        return spectrum_writer(axis, values, path, **kwargs)

    monkeypatch.setattr(auto, "write_image_figure", image)
    monkeypatch.setattr(auto, "write_spectrum_figure", spectrum)
    warnings = []
    with threadpool_limits(limits=1):
        artifacts = auto._run_spectrum_outputs(
            writer, root, source, n_mass_bins=5, top_n_peaks=1, warnings=warnings)
    return root, artifacts, warnings, observed, dataset


def test_actual_fits_are_in_html_and_static_exports_with_matching_evidence(monkeypatch, tmp_path):
    from matplotlib.backends.backend_pdf import PdfPages

    root, artifacts, warnings, observed, dataset = _outputs(monkeypatch, tmp_path)
    assert not warnings
    pcs = artifacts["pca_renders"]
    assert [row["component"] for row in pcs] == [1, 2, 3]
    assert [row["cycle"] for row in pcs] == [0, 0, 0]
    with (root / artifacts["pca_explained_variance"]).open(encoding="utf-8", newline="") as stream:
        variance = list(csv.DictReader(stream))
    assert [float(row["explained_variance_ratio"]) for row in variance] == [
        row["explained_variance_ratio"] for row in pcs]
    assert all(0 <= row["explained_variance_ratio"] <= 1 for row in pcs)
    cluster = artifacts["kmeans_render"]
    assert cluster == {"path": "figures/clustering/labels.png", "n_clusters": 5, "cycle": 0}
    with (root / artifacts["kmeans_labels_csv"]).open(encoding="utf-8", newline="") as stream:
        labels = [int(row["label"]) for row in csv.DictReader(stream)]
    np.testing.assert_array_equal(labels, observed["labels.png"][0].ravel())
    assert len(set(labels)) == 5
    np.testing.assert_array_equal(observed["tic.png"][0], dataset.spectra_cube[0].sum(axis=-1))
    np.testing.assert_array_equal(observed["total_spectrum.png"][0], dataset.spectra_cube[0].sum(axis=(0, 1)))
    assert observed["tic.png"][1]["colorbar_label"] == "Counts per pixel"
    assert observed["total_spectrum.png"][1]["ylabel"] == "Counts per bin"
    assert observed["peak_01_2p0000.png"][1]["colorbar_label"] == "Intensity"
    assert all(observed[f"pc{i}.png"][1]["colorbar_label"] == "Score" for i in (1, 2, 3))
    assert observed["labels.png"][1]["colorbar_label"] == "Cluster label"
    collected = _collect_figure_artifacts(root, artifacts)
    assert {path.relative_to(root).as_posix() for _, path in collected} == {
        artifacts["tic"], artifacts["total_spectrum"], artifacts["ion_image_renders"][0]["path"],
        *(row["path"] for row in pcs), cluster["path"],
    }
    captions = {path.name: caption for caption, path in collected}
    assert "explained variance" in captions["pc1.png"] and "cycle 0" in captions["pc1.png"]
    assert "categorical labels" in captions["labels.png"]
    auto.render_html_report(root / "report.html", title="fits", manifest={}, qc_summary={},
                            artifacts=artifacts, warnings=[])
    html = (root / "report.html").read_text(encoding="utf-8")
    for row in [*pcs, cluster]:
        assert f'src="{row["path"]}"' in html
    assert f'href="{artifacts["pca_explained_variance"]}"' in html
    assert f'href="{artifacts["kmeans_labels_csv"]}"' in html
    assert "Multivariate analysis:" in html and "PCA and K-Means" in html and "MCR" not in html

    page_images = []
    original_savefig = PdfPages.savefig

    def observe(pdf, figure=None, **kwargs):
        page_images.append(sum(len(axis.images) for axis in figure.axes))
        return original_savefig(pdf, figure, **kwargs)

    monkeypatch.setattr(PdfPages, "savefig", observe)
    export_static_report_pdf(root / "report.pdf", title="fits", manifest={}, artifacts=artifacts,
                             warnings=[], package_root=root)
    export_static_report_pptx(root / "report.pptx", title="fits", manifest={}, artifacts=artifacts,
                              warnings=[], package_root=root)
    assert sum(page_images) == len(collected) == 7
    slides = Presentation(root / "report.pptx").slides
    pictures = [shape for slide in slides for shape in slide.shapes
                if shape.shape_type == MSO_SHAPE_TYPE.PICTURE]
    assert len(pictures) == 7
    assert (root / "report.pdf").read_bytes().startswith(b"%PDF")


@pytest.mark.parametrize("missing_key", ["pca_renders", "kmeans_render"])
@pytest.mark.parametrize("exporter,extension", [(export_static_report_pdf, "pdf"),
                                             (export_static_report_pptx, "pptx")])
def test_generated_multivariate_figure_missing_cannot_publish_partial_export(
    monkeypatch, tmp_path, missing_key, exporter, extension,
):
    root, artifacts, warnings, _, _ = _outputs(monkeypatch, tmp_path)
    record = artifacts[missing_key][0] if missing_key == "pca_renders" else artifacts[missing_key]
    (root / record["path"]).unlink()
    output = root / f"report.{extension}"
    with pytest.raises(FileNotFoundError, match=record["path"]):
        exporter(output, title="fits", manifest={}, artifacts=artifacts,
                 warnings=warnings, package_root=root)
    assert not output.exists() and not output.with_name(output.name + ".tmp").exists()


@pytest.mark.parametrize("fit_error,budget", [(None, 44), ("pca", None), ("kmeans", None)])
def test_skipped_or_failed_fit_never_declares_an_image_or_method(monkeypatch, tmp_path, fit_error, budget):
    root, artifacts, warnings, _, _ = _outputs(monkeypatch, tmp_path, fit_error=fit_error, budget=budget)
    audit = json.loads((root / artifacts["optional_analysis_json"]).read_text(encoding="utf-8"))
    auto.render_html_report(root / "report.html", title="fits", manifest={}, qc_summary={},
                            artifacts=artifacts, warnings=warnings)
    html = (root / "report.html").read_text(encoding="utf-8")
    marker = "<strong>Multivariate analysis:</strong>"
    methods = html.split(marker)[1].split("</li>")[0] if marker in html else ""
    for algorithm, render_key, link_key, name in (
        ("pca", "pca_renders", "pca_explained_variance", "PCA"),
        ("kmeans", "kmeans_render", "kmeans_labels_csv", "K-Means"),
    ):
        skipped = budget is not None or fit_error == algorithm
        assert audit["analyses"][algorithm]["status"] == ("skipped" if skipped else "completed")
        assert (render_key in artifacts) is not skipped
        assert (link_key in artifacts) is not skipped
        if skipped:
            assert name not in methods
    assert warnings and (root / artifacts["total_spectrum"]).is_file()
    assert (root / artifacts["ion_image_renders"][0]["path"]).is_file()


@pytest.mark.parametrize("declared,source", [(410, "fallback_tolerance"),
                                         (410, "explicit_peak_window"), (None, "explicit_peak_window")])
def test_volume_title_and_units_describe_actual_sampling_without_changing_counts(
    monkeypatch, tmp_path, declared, source,
):
    volume = np.array([[[2, 0]], [[0, 3]]], dtype=np.uint32)
    cycle_indices = np.array([0, 8])
    evidence = {"segmentation": {"declared_cycles": declared} if declared is not None else {},
                "integration": {"display_window": [26.75, 27.25], "window_source": source}}
    monkeypatch.setattr(auto, "build_report_ion_volume", lambda *_a, **_k: (
        SimpleNamespace(volume=volume, cycle_indices=cycle_indices), evidence))
    observed = []
    # Import-safety tests deliberately replace this sys.modules entry. The
    # helper also imports at call time, so patch its current module, not an
    # obsolete object retained by test collection.
    figures = import_module("tof_sims_studio.pipeline.figures")
    monkeypatch.setattr(figures, "write_volume_figure", lambda values, path, **kwargs:
                        observed.append((np.array(values), kwargs)))
    records = auto._write_ion_volume_artifacts(
        tmp_path, tmp_path / "synthetic.raw", [{"mass": 27., "intensity": 5., "best_ion_label": "Al+"}])
    expected = f"2/{declared if declared is not None else 9} sampled cycles; window [26.75, 27.25] amu"
    expected += " (fallback)" if source == "fallback_tolerance" else ""
    assert len(records) == 1 and records[0]["status"] == "rendered"
    assert len(observed) == 1
    assert observed[0][1]["title"].splitlines() == ["Al+  27.0000 amu — 3D ion volume", expected]
    assert observed[0][1]["colorbar_label"] == "Counts per voxel"
    np.testing.assert_array_equal(observed[0][0], volume)
    assert records[0]["total_counts"] == 5
    assert records[0]["cycles_sampled"] == 2 and records[0]["cycles_total"] == 9
    assert records[0]["segmentation"] == evidence["segmentation"]
    assert records[0]["render"] == "volume projections and slices"


def test_streamed_spectrum_counts_label_and_skipped_fits_are_truthful(monkeypatch, tmp_path):
    mass, counts = np.arange(1., 6.), np.array([2, 4, 9, 5, 3], dtype=np.uint64)
    summary = SimpleNamespace(mass_axis=mass, intensity=counts,
                              metadata=SimpleNamespace(polarity="Positive"))
    monkeypatch.setattr(auto, "build_total_spectrum_summary", lambda *_a, **_k: summary)
    monkeypatch.setattr(auto, "_write_annotation_outputs", lambda *_a, **_k: ({}, []))
    observed = []
    monkeypatch.setattr(auto, "write_spectrum_figure", lambda axis, values, path, **kwargs:
                        observed.append((np.array(axis), np.array(values), kwargs)))
    package = ResultPackage.create(root=tmp_path, project_name="streamed", input_files=[],
                                   data_type="spectrum", pipeline_version="test")
    writer = ResultPackageWriter(package)
    writer.initialize()
    warnings = []
    artifacts = auto._run_streaming_spectrum_outputs(
        writer, tmp_path, tmp_path / "synthetic.raw", top_n_peaks=1, warnings=warnings)
    np.testing.assert_array_equal(observed[0][0], mass)
    np.testing.assert_array_equal(observed[0][1], counts)
    assert observed[0][2]["ylabel"] == "Counts per bin"
    assert "pca_renders" not in artifacts and "kmeans_render" not in artifacts
    assert any("PCA and KMeans were skipped" in warning["message"] for warning in warnings)


def test_exact_event_image_count_label_preserves_selected_counts(monkeypatch, tmp_path):
    counts = np.array([[1, 0], [0, 7]], dtype=np.uint32)
    monkeypatch.setattr(auto, "load_report_calibration", lambda *_a: {"status": "not_applied"})
    monkeypatch.setattr(auto, "integrate_depth_images", lambda *_a, **_k: {
        "provenance": {"n_cycles": 2}, "images": {"peak-1": {
            "counts": counts.ravel().tolist(), "height": 2, "width": 2,
            "integration_method": "inclusive_raw_event_mass_bounds", "source_window": [1.9, 2.1],
            "stats": {"sum": 8, "max": 7}, "raw_selected_counts": 8,
            "invalid_spatial_events": 0, "counts_by_cycle": [1, 7]}}})
    observed = []
    real_writer = auto.write_image_figure

    def record(values, path, **kwargs):
        observed.append((np.array(values), kwargs))
        return real_writer(values, path, **kwargs)

    monkeypatch.setattr(auto, "write_image_figure", record)
    records = auto._write_ion_image_artifacts(
        tmp_path, None, [{"mass": 2., "index": 1, "intensity": 8.}],
        raw_path=tmp_path / "synthetic.raw")
    np.testing.assert_array_equal(observed[0][0], counts)
    assert observed[0][1]["colorbar_label"] == "Counts per pixel"
    assert records[0]["total_counts"] == records[0]["raw_selected_counts"] == 8
    assert records[0]["counts_by_cycle"] == [1, 7]
    assert (tmp_path / records[0]["path"]).is_file()
