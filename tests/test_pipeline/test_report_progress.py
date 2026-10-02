"""Report stages describe actual work without changing scientific samples."""
import hashlib
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.peaklist import PeakList
from tof_sims_studio.pipeline import auto_analyze as auto
from tof_sims_studio.pipeline import calibrated_report as saved
from tof_sims_studio.pipeline.peak_annotation import InteractiveAnnotation
from tof_sims_studio.qc.models import QCSummary


def _qc(source, data_type="spectrum"):
    return QCSummary(
        file_path=str(source), file_size_bytes=source.stat().st_size, data_type=data_type,
        header_ok=True, record_alignment_ok=True, sampled_records=1, valid_event_fraction=1.,
        metadata={"header_trusted": True, "metadata_defaulted": False,
                  "mass_range_amu": [1., 5.]}, warnings=[],
    )


def _artifact(path, **_kwargs):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"Synthetic exporter output")
    return path


@pytest.mark.parametrize("route,cancel_at", [("spectrum", None), ("depth_profile", None),
                                          ("spectrum", "report.pdf")])
def test_auto_report_forwards_stages_through_exports_without_changing_evidence(
    monkeypatch, tmp_path, route, cancel_at,
):
    source = tmp_path / "synthetic.raw"
    source.write_bytes(b"Synthetic source; QC and scientific work injected")
    monkeypatch.setattr(auto, "run_phi_raw_qc", lambda *_a: _qc(source, route))
    monkeypatch.setattr(auto, "require_modules_approved_for_new_pipeline", lambda *_a: None)
    monkeypatch.setattr("tof_sims_studio.plugins.plugin_health_report", lambda **_k: {})
    monkeypatch.setattr(auto, "write_raw_test_info_artifacts", lambda *_a: {})
    monkeypatch.setattr(auto, "_compare_reference_exports", lambda *_a, **_k: None)
    observed = []

    def outputs(*_args, progress_cb=None, **_kwargs):
        observed.append(progress_cb)
        auto._report_progress(progress_cb, .08, "report.spectrum")
        auto._report_progress(progress_cb, .28, "report.spectrum")
        auto._report_progress(progress_cb, .30, "report.annotation")
        auto._report_progress(progress_cb, .64, "report.ion_images")
        return {}

    monkeypatch.setattr(auto, "_run_spectrum_outputs", outputs)
    monkeypatch.setattr(auto, "_run_depth_profile_outputs", outputs)
    for name in ("export_static_report_pdf", "export_static_report_pptx", "render_html_report"):
        monkeypatch.setattr(auto, name, _artifact)
    baseline = auto.run_auto_analysis(source, output_root=tmp_path / "baseline")
    events = []
    cancel = Event()

    def callback(*event):
        events.append(event)
        if event[1] == cancel_at:
            cancel.set()

    if cancel_at:
        with pytest.raises(AnalysisCancelled):
            auto.run_auto_analysis(source, output_root=tmp_path / "with-progress",
                                   progress_cb=callback, should_cancel=cancel.is_set)
        roots = list((tmp_path / "with-progress").iterdir())
        assert len(roots) == 1 and (roots[0] / "report.pdf").exists()
        assert not any((roots[0] / name).exists() for name in ("manifest.json", "report.html", "report.pptx"))
        assert events[-1] == (.90, "report.pdf")
        return
    with_progress = auto.run_auto_analysis(
        source, output_root=tmp_path / "with-progress", progress_cb=callback,
    )
    assert observed[0] is None and callable(observed[1])
    assert [fraction for fraction, _ in events] == sorted(fraction for fraction, _ in events)
    assert [stage for _, stage in events] == [
        "report.qc", "report.preparing", "report.spectrum", "report.spectrum",
        "report.annotation", "report.ion_images", "report.metadata", "report.reference",
        "report.provenance", "report.pdf", "report.pptx", "report.html",
    ]
    assert events[-1][0] == .97  # Publication belongs to the caller, not this pipeline.
    for relative in ("parameters.json", "provenance.json", "qc/qc_summary.json", "warnings.json"):
        assert (baseline.package.root / relative).read_bytes() == (with_progress.package.root / relative).read_bytes()
    provenance = json.loads((with_progress.package.root / "provenance.json").read_text(encoding="utf-8"))
    assert provenance["input_file_hash"] == hashlib.sha256(source.read_bytes()).hexdigest()


class _StopAfterRead(Exception):
    pass


@pytest.mark.parametrize("route", ["dense", "depth"])
@pytest.mark.parametrize("cancel_mid_read", [False, True])
def test_actual_reader_progress_and_cancellation_share_the_existing_callback(
    monkeypatch, tmp_path, route, cancel_mid_read,
):
    mass, counts = np.arange(5.), np.array([1., 3., 5., 3., 1.])
    events, chunks, spectra = [], [], []
    cancel = Event()

    def callback(fraction, stage):
        events.append((fraction, stage))
        if cancel_mid_read and stage == "report.spectrum" and fraction >= .18:
            cancel.set()

    def read(*_args, progress_cb=None, **_kwargs):
        assert callable(progress_cb)
        for fraction in (.25, .5, .75, 1.):
            chunks.append(fraction)
            progress_cb(fraction)
        if route == "depth":
            return SimpleNamespace(mass_axis=mass, spectra_by_cycle=np.array([counts]), top_peaks=[])
        return SimpleNamespace(mass_axis=mass, spectra_cube=counts.reshape(1, 1, 1, 5),
                               get_tic_image=lambda **_k: np.array([[counts.sum()]]))

    monkeypatch.setattr(auto, "PhiRawReader", lambda: SimpleNamespace(read=read))
    monkeypatch.setattr(auto, "summarize_depth_profile", read)
    monkeypatch.setattr(auto, "write_image_figure", lambda *_a, **_k: None)
    monkeypatch.setattr(auto, "write_spectrum_figure", lambda axis, intensity, *_a, **kwargs:
                        spectra.append((axis.copy(), intensity.copy(), kwargs)))
    monkeypatch.setattr(auto, "find_peaks", lambda *_a, **_k: [])
    monkeypatch.setattr(auto, "_read_raw_polarity", lambda *_a: "Positive")

    def stop(*_a, **_k):
        raise _StopAfterRead

    monkeypatch.setattr(auto, "_write_annotation_outputs", stop)
    (tmp_path / "tables").mkdir()
    target = auto._run_spectrum_outputs if route == "dense" else auto._run_depth_profile_outputs
    kwargs = {"warnings": []} if route == "dense" else {}
    with pytest.raises(AnalysisCancelled if cancel_mid_read else _StopAfterRead):
        target(None, tmp_path, tmp_path / "synthetic.raw", n_mass_bins=5, top_n_peaks=1,
               should_cancel=cancel.is_set, progress_cb=callback, **kwargs)
    if cancel_mid_read:
        assert chunks == [.25, .5, .75]  # The next real checkpoint unwinds the reader.
        assert not spectra and not (tmp_path / "tables/total_spectrum.csv").exists()
    else:
        assert chunks == [.25, .5, .75, 1.]
        assert [fraction for fraction, stage in events if stage == "report.spectrum"] == pytest.approx(
            [.08, .13, .18, .23, .28])
        np.testing.assert_array_equal(spectra[0][0], mass)
        np.testing.assert_array_equal(spectra[0][1], counts)
        assert spectra[0][2]["ylabel"] == ("Counts per bin (all cycles)"
                                          if route == "depth" else "Counts per bin")
        assert events[-1] == (.30, "report.annotation")


@pytest.mark.parametrize("cancel_after_batch", [False, True])
def test_ion_image_progress_counts_completed_batches_and_cannot_publish_cancelled_set(
    monkeypatch, tmp_path, cancel_after_batch,
):
    peaks = [{"mass": float(index + 1), "intensity": 5., "index": index} for index in range(9)]
    cancel, events, batches = Event(), [], []

    def integrate(_source, windows, **_kwargs):
        batches.append(len(windows))
        return {"provenance": {"n_cycles": 2}, "images": {
            label: {"height": 2, "width": 2, "counts": [1, 2, 3, 4],
                    "integration_method": "inclusive_raw_event_mass_bounds", "source_window": [lo, hi],
                    "stats": {"sum": 10, "max": 4}, "raw_selected_counts": 10,
                    "invalid_spatial_events": 0, "counts_by_cycle": [4, 6]}
            for label, lo, hi in windows}}

    def figure(_counts, path, **_kwargs):
        Image.new("RGB", (2, 2)).save(path)

    def callback(fraction, stage):
        events.append((fraction, stage))
        if cancel_after_batch and fraction > .5:
            cancel.set()

    monkeypatch.setattr(auto, "integrate_depth_images", integrate)
    monkeypatch.setattr(auto, "load_report_calibration", lambda *_a: None)
    monkeypatch.setattr(auto, "write_image_figure", figure)
    if cancel_after_batch:
        with pytest.raises(AnalysisCancelled):
            auto._write_ion_image_artifacts(tmp_path, None, peaks, raw_path=tmp_path / "synthetic.raw",
                                           should_cancel=cancel.is_set, progress_cb=callback)
        assert batches == [8] and not (tmp_path / "figures/ion_images").exists()
    else:
        rows = auto._write_ion_image_artifacts(tmp_path, None, peaks, raw_path=tmp_path / "synthetic.raw",
                                              should_cancel=cancel.is_set, progress_cb=callback)
        assert batches == [8, 1] and len(rows) == 9
        assert all(row["total_counts"] == 10 and row["counts_by_cycle"] == [4, 6] for row in rows)
        assert [fraction for fraction, _ in events] == pytest.approx([.5, .5 + .14 * 8 / 9, .64])
    assert all(stage == "report.ion_images" for _, stage in events)


@pytest.mark.parametrize("reviewed", [False, True])
def test_saved_spectrum_reports_actual_hash_bytes_and_csv_chunks_without_modifying_samples(
    monkeypatch, tmp_path, reviewed,
):
    source = tmp_path / "synthetic.raw"
    source.write_bytes(b"Synthetic identity only" * 110_000)
    monkeypatch.setattr(saved, "run_phi_raw_qc", lambda *_a: _qc(source))
    for name in ("export_static_report_pdf", "export_static_report_pptx"):
        monkeypatch.setattr(saved, name, _artifact)
    monkeypatch.setattr(saved, "write_spectrum_figure", lambda _m, _i, path, **_k: _artifact(path))
    peaks = PeakList()
    peaks.add_manual_peak(2., intensity=5.)
    mass, counts = np.linspace(1., 10., 9_000), np.arange(9_000, dtype=float)
    calibration = {"status": "applied", "source": "manual", "sqrt_slope": 1., "sqrt_intercept": 0.,
                   "matched_locks": [{"label": "first"}, {"label": "second"}],
                   "provenance": {"source": str(source)}}
    annotation = InteractiveAnnotation(mass_axis=mass, intensity=counts, peaks=[],
                                       calibration=calibration, polarity="Positive", peak_list=peaks)
    events = []
    target = saved.run_reviewed_report if reviewed else saved.run_calibrated_report
    result = target(source, annotation=annotation, output_root=tmp_path / "reports",
                    progress_cb=lambda *event: events.append(event))
    assert [fraction for fraction, _ in events] == sorted(fraction for fraction, _ in events)
    assert len([stage for _, stage in events if stage == "report.source_hash"]) >= 4
    assert [fraction for fraction, stage in events if stage == "report.spectrum"] == pytest.approx(
        [.20, .20 + .45 * 4096 / 9000, .20 + .45 * 8192 / 9000, .65])
    table = np.loadtxt(result.package.root / "tables/total_spectrum.csv", delimiter=",", skiprows=1)
    np.testing.assert_array_equal(table[:, 0], mass)
    np.testing.assert_array_equal(table[:, 1], counts)
    np.testing.assert_array_equal(annotation.mass_axis, mass)
    np.testing.assert_array_equal(annotation.intensity, counts)
    provenance = json.loads((result.package.root / "provenance.json").read_text(encoding="utf-8"))
    assert provenance["input_file_hash"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert [stage for _, stage in events][-3:] == ["report.pdf", "report.pptx", "report.html"]


def test_export_progress_and_exporter_cancellation_cannot_become_success(monkeypatch, tmp_path):
    events, cancel, calls = [], Event(), []

    def pdf(*_a, **_k):
        calls.append("pdf")
        cancel.set()

    monkeypatch.setattr(auto, "export_static_report_pdf", pdf)
    monkeypatch.setattr(auto, "export_static_report_pptx", lambda *_a, **_k: calls.append("pptx"))
    warnings = []
    with pytest.raises(AnalysisCancelled):
        auto._write_static_report_exports(tmp_path, "synthetic", {}, {}, warnings,
                                          should_cancel=cancel.is_set, progress_cb=lambda *event: events.append(event))
    assert calls == ["pdf"] and events == [(.90, "report.pdf")] and warnings == []

    def cancelled(*_a, **_k):
        raise AnalysisCancelled("cancelled exporter")

    monkeypatch.setattr(auto, "export_static_report_pdf", cancelled)
    with pytest.raises(AnalysisCancelled, match="cancelled exporter"):
        auto._write_static_report_exports(tmp_path, "synthetic", {}, {}, warnings)
    assert warnings == []


def test_streaming_fallback_keeps_the_same_report_progress_and_cancel_callbacks(monkeypatch, tmp_path):
    cancel, events, captured = Event(), [], {}

    def read(*_a, **_k):
        raise ValueError("use the streaming total-spectrum pipeline instead")

    def streaming(*_a, **kwargs):
        captured.update(kwargs)
        auto._report_progress(kwargs["progress_cb"], .30, "report.annotation")
        return {"synthetic": "unchanged"}

    monkeypatch.setattr(auto, "PhiRawReader", lambda: SimpleNamespace(read=read))
    monkeypatch.setattr(auto, "_run_streaming_spectrum_outputs", streaming)
    def callback(*event):
        events.append(event)
    result = auto._run_spectrum_outputs(None, tmp_path, tmp_path / "synthetic.raw", n_mass_bins=5,
                                        top_n_peaks=1, warnings=[], should_cancel=cancel.is_set,
                                        progress_cb=callback)
    assert result == {"synthetic": "unchanged"} and captured["progress_cb"] is callback
    assert callable(captured["should_cancel"]) and not captured["should_cancel"]()
    assert events == [(.08, "report.spectrum"), (.30, "report.annotation")]


def test_missing_declared_figure_is_reported_by_real_static_collectors_without_partial_exports(
    monkeypatch, tmp_path,
):
    source = tmp_path / "synthetic.raw"
    source.write_bytes(b"Synthetic identity; no RAW parser used")
    monkeypatch.setattr(auto, "run_phi_raw_qc", lambda *_a: _qc(source))
    monkeypatch.setattr(auto, "require_modules_approved_for_new_pipeline", lambda *_a: None)
    monkeypatch.setattr("tof_sims_studio.plugins.plugin_health_report", lambda **_k: {})
    monkeypatch.setattr(auto, "write_raw_test_info_artifacts", lambda *_a: {})
    monkeypatch.setattr(auto, "_compare_reference_exports", lambda *_a, **_k: None)

    def outputs(_writer, root, _source, **_kwargs):
        Image.new("RGB", (4, 4)).save(root / "figures/overview/tic.png")
        total = root / "figures/overview/total_spectrum.png"
        Image.new("RGB", (4, 4)).save(total)
        total.unlink()  # A declared product vanishes before either static export.
        return {"tic": "figures/overview/tic.png", "total_spectrum": "figures/overview/total_spectrum.png"}

    monkeypatch.setattr(auto, "_run_spectrum_outputs", outputs)
    # Exporters/collector and HTML remain real; only scientific acquisition is injected.
    result = auto.run_auto_analysis(source, output_root=tmp_path / "reports")
    assert result.status.value == "completed_with_warnings"
    assert any("PDF export skipped:" in warning["message"] and "total_spectrum.png" in warning["message"]
               for warning in result.warnings)
    assert any("PPTX export skipped:" in warning["message"] and "total_spectrum.png" in warning["message"]
               for warning in result.warnings)
    root = result.package.root
    assert not any((root / name).exists() for name in ("report.pdf", "report.pptx", "report.pdf.tmp", "report.pptx.tmp"))
    html = (root / "report.html").read_text(encoding="utf-8")
    assert "PDF export skipped:" in html and "PPTX export skipped:" in html
    assert json.loads((root / "manifest.json").read_text(encoding="utf-8"))["status"] == "completed_with_warnings"
