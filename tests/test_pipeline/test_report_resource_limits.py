"""Optional report fits obey the shared budget without altering exact images."""
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from tof_sims_studio.core.cancellation import AnalysisCancelled
import tof_sims_studio.pipeline.auto_analyze as auto_analyze
from tof_sims_studio.pipeline.multivariate import MAX_INPUT_VALUES, MAX_IMAGE_VALUES
from tof_sims_studio.results import ResultPackage, ResultPackageWriter


def _run_outputs(monkeypatch, tmp_path, shape, *, pca_error=None):
    raw_path = tmp_path / "source.raw"
    raw_path.write_bytes(b"test source")
    root = tmp_path / "package"
    package = ResultPackage.create(root=root, project_name="budget", input_files=[raw_path],
                                   data_type="spectrum", pipeline_version="test")
    writer = ResultPackageWriter(package)
    writer.initialize()
    # Broadcast views exercise real shape validation and spectrum summation
    # without allocating a 500-MiB fixture merely to test a resource gate.
    dataset = SimpleNamespace(
        raw_event_compatible=True,
        spectra_cube=np.broadcast_to(np.array(1, dtype=np.uint32), shape),
        mass_axis=np.arange(shape[-1], dtype=np.float64),
        metadata=SimpleNamespace(polarity="Positive", is_depth_profile=False),
        get_tic_image=lambda cycle: np.full(shape[1:3], shape[-1], dtype=np.uint32),
    )
    calls, rendered = [], {}

    def figure(*args, **kwargs):
        path = Path(args[-1])
        rendered[path.name] = np.array(args[0])
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (16, 16), "blue").save(path)

    def pca(*args, **kwargs):
        calls.append(("pca", args[0], kwargs))
        if pca_error is not None:
            raise pca_error
        return SimpleNamespace(scores=np.ones((*shape[:3], 3)),
                               explained_variance_ratio=np.array([.5, .3, .2]))

    def kmeans(*args, **kwargs):
        calls.append(("kmeans", args[0], kwargs))
        return SimpleNamespace(labels=np.zeros(shape[:3], dtype=np.uint8), n_clusters=5)

    def integrate(path, windows, **kwargs):
        calls.append(("events", path, windows, kwargs))
        image = np.zeros(shape[1:3], dtype=np.uint32)
        image[0, 0], image[-1, -1] = 1, 25
        return {"provenance": {"n_cycles": 2}, "images": {
            label: {"height": shape[1], "width": shape[2], "counts": image.ravel().tolist(),
                    "integration_method": "inclusive_raw_events", "source_window": [lo, hi],
                    "stats": {"sum": 26, "max": 25}, "raw_selected_counts": 26,
                    "invalid_spatial_events": 0, "counts_by_cycle": [1, 25]}
            for label, lo, hi in windows}}

    peak = {"mass": 2., "intensity": 9., "index": 2,
            "integration_lo_mass": 1.9, "integration_hi_mass": 2.1}
    monkeypatch.setattr(auto_analyze, "PhiRawReader", lambda: SimpleNamespace(read=lambda *a, **k: dataset))
    monkeypatch.setattr(auto_analyze, "find_peaks", lambda *a, **k: [peak])
    monkeypatch.setattr(auto_analyze, "write_image_figure", figure)
    monkeypatch.setattr(auto_analyze, "write_spectrum_figure", figure)
    monkeypatch.setattr(auto_analyze, "_write_annotation_outputs", lambda *a, **k: (
        {"_canonical_peaks": [dict(peak)]}, []))
    monkeypatch.setattr(auto_analyze, "load_report_calibration", lambda _: {"status": "applied"})
    monkeypatch.setattr(auto_analyze, "integrate_depth_images", integrate)
    monkeypatch.setattr(auto_analyze, "run_pca", pca)
    monkeypatch.setattr(auto_analyze, "run_kmeans", kmeans)
    warnings = []
    artifacts = auto_analyze._run_spectrum_outputs(
        writer, root, raw_path, n_mass_bins=shape[-1], top_n_peaks=1, warnings=warnings)
    audit = json.loads((root / artifacts["optional_analysis_json"]).read_text())
    return root, dataset, calls, rendered, artifacts, warnings, audit


def test_small_report_retains_pca_and_kmeans_exact_parameters(monkeypatch, tmp_path):
    root, dataset, calls, _, artifacts, warnings, audit = _run_outputs(
        monkeypatch, tmp_path, (1, 3, 3, 5))
    fits = [entry for entry in calls if entry[0] != "events"]
    assert [(entry[0], entry[2]) for entry in fits] == [
        ("pca", {"n_components": 3}), ("kmeans", {"n_clusters": 5})]
    assert all(entry[1] is dataset for entry in fits)
    assert warnings == []
    assert audit["analyses"] == {"pca": {"status": "completed", "count": 3},
                                 "kmeans": {"status": "completed", "count": 5}}
    assert [entry["id"] for entry in artifacts["_executed_plugins"]] == [
        "sklearn.decomposition.PCA", "sklearn.cluster.KMeans"]
    assert (root / "tables/pca_explained_variance.csv").is_file()
    assert (root / "tables/kmeans_labels.csv").is_file()


def test_large_report_skips_optional_fits_preserves_exact_event_images_and_evidence(
    monkeypatch, tmp_path,
):
    root, _, calls, rendered, artifacts, warnings, audit = _run_outputs(
        monkeypatch, tmp_path, (1, 512, 512, 500))
    assert [entry[0] for entry in calls] == ["events"]
    assert audit["policy"]["max_input_values"] == MAX_INPUT_VALUES == 64_000_000
    assert audit["policy"]["max_image_values"] == MAX_IMAGE_VALUES
    assert audit["policy"]["sampling"] == "none"
    assert audit["input"]["spectral_values"] == 131_072_000
    assert audit["input"]["float64_matrix_bytes_estimate"] == 1_048_576_000
    for analysis in ("pca", "kmeans"):
        assert audit["analyses"][analysis]["status"] == "skipped"
        assert audit["analyses"][analysis]["stage"] == "input_validation"
        assert "64,000,000 spectral-value limit" in audit["analyses"][analysis]["reason"]
    assert artifacts["_executed_plugins"] == []
    assert not (root / "tables/pca_explained_variance.csv").exists()
    assert not (root / "tables/kmeans_labels.csv").exists()
    assert (root / "tables/total_spectrum.csv").is_file()
    assert (root / "tables/peaks.csv").is_file()
    assert (root / artifacts["tic"]).is_file()
    assert (root / artifacts["total_spectrum"]).is_file()
    row = artifacts["ion_image_renders"][0]
    assert row["total_counts"] == row["raw_selected_counts"] == 26
    assert row["counts_by_cycle"] == [1, 25]
    assert row["all_cycles"] is True and row["sampled"] is False
    assert row["display_window"] == row["source_window"] == [1.9, 2.1]
    image = rendered[Path(row["path"]).name]
    assert image.sum() == 26 and image[0, 0] == 1 and image[-1, -1] == 25
    assert calls[0][3]["include_tic"] is False
    assert calls[0][3]["calibration"] == {"status": "applied"}
    saved_images = json.loads((root / "tables/ion_images.json").read_text())
    assert saved_images == artifacts["ion_image_renders"]
    assert len(warnings) == 2


@pytest.mark.parametrize("bins,expected", [(1000, "completed"), (1001, "skipped")])
def test_report_uses_inclusive_existing_value_boundary(monkeypatch, tmp_path, bins, expected):
    _, _, calls, _, _, _, audit = _run_outputs(monkeypatch, tmp_path, (1, 200, 320, bins))
    assert {entry["status"] for entry in audit["analyses"].values()} == {expected}
    assert sum(entry[0] != "events" for entry in calls) == (2 if expected == "completed" else 0)


def test_budget_skip_reason_is_visible_in_html_pdf_and_pptx(monkeypatch, tmp_path):
    from matplotlib.backends.backend_pdf import PdfPages
    from pptx import Presentation

    root, _, _, _, artifacts, warnings, _ = _run_outputs(monkeypatch, tmp_path, (1, 512, 512, 500))
    text = []
    original_savefig = PdfPages.savefig

    def observe_page(pdf, figure=None, **kwargs):
        text.extend(item.get_text() for item in figure.texts)
        return original_savefig(pdf, figure, **kwargs)

    monkeypatch.setattr(PdfPages, "savefig", observe_page)
    auto_analyze.render_html_report(root / "report.html", title="budget", manifest={},
                                    qc_summary={}, artifacts=artifacts, warnings=warnings)
    auto_analyze.export_static_report_pdf(root / "report.pdf", title="budget", manifest={},
                                         artifacts=artifacts, warnings=warnings, package_root=root)
    auto_analyze.export_static_report_pptx(root / "report.pptx", title="budget", manifest={},
                                          artifacts=artifacts, warnings=warnings, package_root=root)
    pdf_text = "".join(text).replace("\n", "")
    pptx_text = "".join(shape.text for slide in Presentation(root / "report.pptx").slides
                        for shape in slide.shapes if shape.has_text_frame).replace("\n", "")
    for warning in warnings:
        assert warning["message"] in (root / "report.html").read_text(encoding="utf-8")
        assert warning["message"] in pdf_text
        assert warning["message"] in pptx_text
    assert (root / "report.pdf").read_bytes().startswith(b"%PDF")


def test_optional_fit_cancellation_does_not_publish_skip_audit(monkeypatch, tmp_path):
    with pytest.raises(AnalysisCancelled):
        _run_outputs(monkeypatch, tmp_path, (1, 3, 3, 5), pca_error=AnalysisCancelled())
    assert not (tmp_path / "package/qc/optional_analysis.json").exists()
