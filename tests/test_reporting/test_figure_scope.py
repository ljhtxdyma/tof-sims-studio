"""Readers can distinguish exact-event images from bin and sampled-volume evidence."""
import json

import numpy as np
import pytest
from PIL import Image

from tof_sims_studio.pipeline.depth_profile import DepthProfileSummary, write_depth_profile_artifacts
from tof_sims_studio.reporting import export_static_report_pdf, export_static_report_pptx, render_html_report
from tof_sims_studio.reporting.figure_captions import depth_curve_caption, volume_caption


def test_depth_plot_records_actual_header_histogram_bin_without_changing_counts(tmp_path, monkeypatch):
    import tof_sims_studio.pipeline.depth_profile as depth

    calls = []
    monkeypatch.setattr(depth, "write_line_figure", lambda x, y, path, **kw: calls.append((np.array(y), kw)))
    counts = np.array([[1, 8, 4], [2, 9, 5]], dtype=np.uint64)
    summary = DepthProfileSummary(
        mass_axis=np.array([2.5, 3.5, 4.5]), tic_by_cycle=counts.sum(axis=1),
        spectra_by_cycle=counts, top_peaks=[{"index": 1, "mass": 3.5, "intensity": 17}],
        mass_range_amu=(2.0, 5.0),
    )
    artifacts = write_depth_profile_artifacts(tmp_path, summary)
    curve = artifacts["depth_peak_curves"][0]
    assert curve["mass_window"] == [3.0, 4.0]
    assert curve["upper_bound_inclusive"] is False
    assert curve["mass_axis_source"] == "raw_header_linear_histogram"
    np.testing.assert_array_equal(calls[1][0], [8, 9])
    assert calls[1][1]["ylabel"] == "Counts per bin per cycle"
    assert "Bin [3, 4) amu" in calls[1][1]["title"]
    assert "[3.0, 4.0) amu" in depth_curve_caption(curve)
    assert "calibrated exact-event" in depth_curve_caption(curve)


def test_depth_last_bin_and_unknown_source_do_not_invent_window(tmp_path, monkeypatch):
    import tof_sims_studio.pipeline.depth_profile as depth
    monkeypatch.setattr(depth, "write_line_figure", lambda *args, **kwargs: None)
    def summary(**kwargs):
        return DepthProfileSummary(mass_axis=np.array([2.5]), tic_by_cycle=np.array([4]),
            spectra_by_cycle=np.array([[4]]), top_peaks=[{"index": 0, "mass": 2.5, "intensity": 4}], **kwargs)
    known = write_depth_profile_artifacts(tmp_path / "known", summary(mass_range_amu=(2, 3)))
    record = known["depth_peak_curves"][0]
    assert "[2.0, 3.0] amu" in depth_curve_caption(record)
    unknown = write_depth_profile_artifacts(tmp_path / "unknown", summary())
    assert "bin window unavailable" in depth_curve_caption(unknown["depth_peak_curves"][0])
    assert "endpoint inclusion unavailable" in depth_curve_caption({"mass": 3, "mass_window": [2, 4]})


def test_volume_scope_uses_acquisition_total_and_never_guesses_missing_evidence():
    record = {"mass": 27, "cycles_sampled": 80, "cycles_total": 409,
        "segmentation": {"declared_cycles": 410}, "total_counts": 120,
        "integration": {"display_window": [26.75, 27.25], "window_source": "fallback_tolerance"}}
    caption = volume_caption(record)
    assert "80/410 sampled cycles" in caption
    assert "[26.75, 27.25] amu" in caption
    assert "fallback tolerance window" in caption and "sampled counts 120" in caption
    unknown = volume_caption({"mass": 27})
    assert "cycle sampling unavailable" in unknown and "displayed window unavailable" in unknown
    assert "fallback" not in unknown
    assert "139.788" in depth_curve_caption({"mass": 139.78799999999998})
    assert "139.78799999999998" not in depth_curve_caption({"mass": 139.78799999999998})


@pytest.mark.parametrize("format", ["html", "pdf", "pptx"])
def test_scope_and_completed_multivariate_results_reach_actual_reports(tmp_path, format):
    for filename in ["depth.png", "volume.png", "pc1.png", "labels.png"]:
        Image.new("RGB", (8, 8), "red").save(tmp_path / filename)
    artifacts = {
        "depth_peak_curves": [{"mass": 3.5, "path": "depth.png", "mass_window": [3, 4]}],
        "ion_volume_renders": [{"mass": 27, "path": "volume.png", "cycles_sampled": 80,
            "cycles_total": 410, "integration": {"display_window": [26.75, 27.25],
                "window_source": "fallback_tolerance"}}],
        "pca_renders": [{"path": "pc1.png", "component": 1, "cycle": 0, "explained_variance_ratio": 0.42}],
        "kmeans_render": {"path": "labels.png", "n_clusters": 5, "cycle": 0},
        "pca_explained_variance": "tables/pca_explained_variance.csv",
        "kmeans_labels_csv": "tables/kmeans_labels.csv",
    }
    before = json.dumps(artifacts, sort_keys=True)
    output = tmp_path / f"report.{format}"
    kwargs = dict(title="scope", manifest={}, artifacts=artifacts, warnings=[])
    if format == "html":
        render_html_report(output, qc_summary={}, **kwargs)
        text = output.read_text(encoding="utf-8")
        assert "PCA and K-Means performed" in text and "MCR performed" not in text
        assert "Download PCA explained variance" in text
    elif format == "pdf":
        import fitz
        export_static_report_pdf(output, package_root=tmp_path, **kwargs)
        with fitz.open(output) as pdf:
            text = "\n".join(page.get_text() for page in pdf)
            # PDF resources may share identical PNG bytes across pages. Count
            # displayed placements, not the page's inherited resource table.
            assert sum(len(page.get_image_info()) for page in pdf) == 4
    else:
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE
        export_static_report_pptx(output, package_root=tmp_path, **kwargs)
        deck = Presentation(output)
        text = "\n".join(shape.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame)
        assert sum(shape.shape_type == MSO_SHAPE_TYPE.PICTURE for slide in deck.slides for shape in slide.shapes) == 4
    text = text.replace("\n", "")
    assert "80/410 sampled cycles" in text
    assert "fallback tolerance window" in text
    assert "counts per bin per cycle" in text
    assert "PCA component 1" in text and "42.00%" in text
    assert "categorical labels" in text
    assert json.dumps(artifacts, sort_keys=True) == before


def test_methods_never_claims_skipped_or_unrecorded_multivariate_analysis(tmp_path):
    output = render_html_report(tmp_path / "report.html", title="skipped", manifest={},
        artifacts={"optional_analysis_json": "qc/optional_analysis.json"}, qc_summary={}, warnings=[])
    assert "Multivariate analysis:" not in output.read_text(encoding="utf-8")


@pytest.mark.parametrize("all_cycles", [None, False])
def test_exact_event_image_without_complete_scope_does_not_claim_all_cycles(tmp_path, all_cycles):
    output = render_html_report(tmp_path / "report.html", title="scope", manifest={},
        qc_summary={}, warnings=[], artifacts={"ion_image_renders": [{"path": "image.png", "mass": 27,
            "n_cycles": 410, "all_cycles": all_cycles, "integration_method": "inclusive_raw_event_mass_bounds"}]})
    text = output.read_text(encoding="utf-8")
    assert "cycle scope unavailable" in text
    assert "all 410 cycles" not in text


def test_explicit_figure_units_preserve_arrays_and_do_not_call_scores_counts(tmp_path, monkeypatch):
    from matplotlib.figure import Figure
    from tof_sims_studio.pipeline import figures
    saved = []
    def capture(figure, *args, **kwargs):
        saved.append([(ax.get_ylabel(), [np.array(im.get_array()) for im in ax.images],
                       [np.array(line.get_ydata()) for line in ax.lines]) for ax in figure.axes])
    monkeypatch.setattr(Figure, "savefig", capture)
    counts = np.arange(12).reshape(3, 4)
    scores = counts.astype(float) - 5
    figures.write_image_figure(counts, tmp_path / "counts.png", title="counts", colorbar_label="Counts per pixel")
    figures.write_image_figure(scores, tmp_path / "scores.png", title="PCA", colorbar_label="Scores")
    figures.write_spectrum_figure([1, 2], [3, 4], tmp_path / "spectrum.png", title="spectrum", ylabel="Counts per bin")
    assert saved[0][1][0] == "Counts per pixel"
    assert saved[1][1][0] == "Scores"
    np.testing.assert_array_equal(saved[0][0][1][0], counts)
    np.testing.assert_array_equal(saved[1][0][1][0], scores)
    assert saved[2][0][0] == "Counts per bin"
    np.testing.assert_array_equal(saved[2][0][2][0], [3, 4])


def test_methods_rejects_an_artifact_resolving_outside_the_package(tmp_path, monkeypatch):
    from pathlib import Path
    package = tmp_path / "package"
    package.mkdir()
    external = tmp_path / "outside.json"
    external.write_text(json.dumps({"mass_calibration": {"status": "applied", "matched_lock_count": 999}}),
                        encoding="utf-8")
    original_resolve = Path.resolve
    reads = []
    original_read = Path.read_text
    def resolve(path, *args, **kwargs):
        # Model both native Windows junction and POSIX symbolic-link resolution
        # without requiring Windows link privileges or leaving a real link.
        if path == package / "qc.json":
            return external
        return original_resolve(path, *args, **kwargs)
    def read(path, *args, **kwargs):
        reads.append(path)
        return original_read(path, *args, **kwargs)
    monkeypatch.setattr(Path, "resolve", resolve)
    monkeypatch.setattr(Path, "read_text", read)
    output = render_html_report(package / "report.html", title="scope", manifest={},
        artifacts={"peak_annotation_qc": "qc.json"}, qc_summary={}, warnings=[])
    html = output.read_text(encoding="utf-8")
    assert external not in reads
    assert "Calibration record unavailable" in html and "999 anchor" not in html
