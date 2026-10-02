"""Reports must show the same calibrated RAW windows as interactive ion images."""
from __future__ import annotations

import hashlib
import json
import struct
from types import SimpleNamespace

import numpy as np
import pytest

from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
from tof_sims_studio.pipeline import auto_analyze


def _calibration(root, payload):
    (root / "qc").mkdir(parents=True, exist_ok=True)
    (root / "qc/peak_annotation.json").write_text(json.dumps({"mass_calibration": payload}))


def _surface_raw(path):
    header = "\n".join([
        "SystemEx=nanoTOF3+", "Acquire Type=Spectrum", "AcquisitionType: Spectral",
        "Polarity=Positive", "Raster Resolution=4", "NoSputCycles: 0",
        "Start Mass (amu)=1.0", "End Mass (amu)=200.0",
        "MassCalSlopeInUSecPerSqrtAMU=1.0", "MassCalInterceptInUSec=0.0",
        "Time Per Channel (pSec)=1", "Ion Species=Bi",
    ]).encode()
    # Four events at raw mass 25, three at raw mass 100, one outside the image.
    records = []
    for tick, x, y in [(5_000_000, 0, 1)] * 2 + [(5_000_000, 3, 2)] * 2 + [
        (10_000_000, 1, 1), (10_000_000, 1, 1), (10_000_000, 1, 1), (5_000_000, 5, 0),
    ]:
        records.append(struct.pack("<II", (32 << 26) + tick, (y << 11) + x))
    path.write_bytes(header.ljust(20_000, b"\x00") + b"".join(records))
    return path


def _peak(**overrides):
    return {"mass": 121., "lo_mass": 120., "hi_mass": 122., "intensity": 5.,
            "index": 7, "best_ion_label": "candidate A", **overrides}


def _capture_images(monkeypatch):
    captured = []

    def figure(image, path, **kwargs):
        captured.append((np.array(image, copy=True), kwargs))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"rendered")

    monkeypatch.setattr(auto_analyze, "write_image_figure", figure)
    return captured


def test_report_inverse_maps_calibration_and_counts_exact_events(tmp_path, monkeypatch):
    path = _surface_raw(tmp_path / "source.raw")
    root = tmp_path / "report"
    fit = {"status": "applied", "sqrt_slope": 2., "sqrt_intercept": 1.}
    _calibration(root, fit)
    captured = _capture_images(monkeypatch)
    dataset = SimpleNamespace(raw_event_compatible=True)
    rows = auto_analyze._write_ion_image_artifacts(root, dataset, [_peak()], raw_path=path)
    row = rows[0]
    expected = np.zeros((4, 4), dtype=np.uint64)
    expected[1, 0] = expected[2, 3] = 2
    np.testing.assert_array_equal(captured[0][0], expected)
    assert row["ion_label"] == "candidate A" and row["index"] == 7
    assert row["total_counts"] == 4 and row["raw_selected_counts"] == 5
    assert row["invalid_spatial_events"] == 1 and row["counts_by_cycle"] == [5]
    assert row["display_window"] == [120., 122.]
    np.testing.assert_allclose(row["source_window"], ((np.sqrt([120., 122.]) - 1.) / 2.) ** 2)
    assert row["integration_method"] == "inclusive_raw_event_mass_bounds"
    assert row["all_cycles"] and not row["sampled"] and row["n_cycles"] == 1
    assert row["provenance"]["integration"]["calibration"] == fit
    assert (root / row["path"]).read_bytes() == b"rendered"
    assert not list(root.glob(".ion-images-*"))
    json.dumps(rows, allow_nan=False)


def test_report_batches_windows_preserving_peak_identity(tmp_path, monkeypatch):
    path = _surface_raw(tmp_path / "source.raw")
    _calibration(tmp_path, {"status": "not_applied"})
    _capture_images(monkeypatch)
    calls = []
    original = auto_analyze.integrate_depth_images

    def integrate(path, windows, **kwargs):
        calls.append(list(windows))
        return original(path, windows, **kwargs)

    monkeypatch.setattr(auto_analyze, "integrate_depth_images", integrate)
    peaks = [_peak(mass=25., lo_mass=24., hi_mass=26., index=i, best_ion_label=f"peak {i}")
             for i in range(17)]
    rows = auto_analyze._write_ion_image_artifacts(tmp_path, None, peaks, raw_path=path)
    assert list(map(len, calls)) == [8, 8, 1]
    assert [row["ion_label"] for row in rows] == [f"peak {i}" for i in range(17)]
    assert [row["index"] for row in rows] == list(range(17))
    assert all(row["total_counts"] == 4 for row in rows)


def test_depth_report_image_sums_all_cycles_instead_of_volume_subsample(tmp_path, monkeypatch):
    from tests.test_pipeline.test_depth_images import write_projection_raw

    path = write_projection_raw(tmp_path / "depth.raw", cycles=123)
    _calibration(tmp_path, {"status": "not_applied"})
    captured = _capture_images(monkeypatch)
    row = auto_analyze._write_ion_image_artifacts(
        tmp_path, None, [_peak(mass=27., lo_mass=26.5, hi_mass=27.5, peak_id=901)], raw_path=path,
    )[0]
    assert row["total_counts"] == int(captured[0][0].sum()) == 249
    assert row["counts_by_cycle"] == [2] * 122 + [5]
    assert row["n_cycles"] == 123 and row["all_cycles"] and not row["sampled"]
    assert row["peak_id"] == 901
    assert row["provenance"]["cycle_indices"] == list(range(123))


@pytest.mark.parametrize("cancel_during", ["integration", "render"])
def test_cancel_cleans_staging_and_publishes_no_new_images(tmp_path, monkeypatch, cancel_during):
    path = _surface_raw(tmp_path / "source.raw")
    _calibration(tmp_path, {"status": "not_applied"})
    _capture_images(monkeypatch)
    cancel = False
    function_name = "integrate_depth_images" if cancel_during == "integration" else "write_image_figure"
    original = getattr(auto_analyze, function_name)

    def wrapper(*args, **kwargs):
        nonlocal cancel
        result = original(*args, **kwargs)
        cancel = True
        return result

    monkeypatch.setattr(auto_analyze, function_name, wrapper)
    with pytest.raises(AnalysisCancelled):
        auto_analyze._write_ion_image_artifacts(
            tmp_path, None, [_peak(mass=25., lo_mass=24., hi_mass=26.)],
            raw_path=path, should_cancel=lambda: cancel,
        )
    assert not (tmp_path / "figures/ion_images").exists()
    assert not list(tmp_path.glob(".ion-images-*"))


def test_exact_raw_failure_is_not_silently_replaced_with_histogram(tmp_path, monkeypatch):
    _calibration(tmp_path, {"status": "not_applied"})
    _capture_images(monkeypatch)
    dataset = SimpleNamespace(raw_event_compatible=True, get_ion_image=lambda **_: pytest.fail("fallback"))
    with pytest.raises(FileNotFoundError):
        auto_analyze._write_ion_image_artifacts(
            tmp_path, dataset, [_peak()], raw_path=tmp_path / "missing.raw",
        )
    assert not list(tmp_path.glob(".ion-images-*"))


def test_modified_cube_fallback_truthfully_identifies_histogram(tmp_path, monkeypatch):
    captured = _capture_images(monkeypatch)
    calls = []
    image = np.array([[.5, 1.25], [0., 2.]], dtype=np.float64)

    def histogram(**kwargs):
        calls.append(kwargs)
        return image

    dataset = SimpleNamespace(raw_event_compatible=False, get_ion_image=histogram)
    row = auto_analyze._write_ion_image_artifacts(
        tmp_path, dataset, [_peak()], raw_path=tmp_path / "original.raw",
    )[0]
    assert row["integration_method"] == "dataset_histogram_mass_bins"
    assert row["total_counts"] == 3.75 and row["source_window"] is None
    assert row["all_cycles"] is False and row["cycle"] == 0
    assert row["provenance"]["warnings"]
    assert calls == [{"mass": 121., "tolerance": 1., "cycle": 0}]
    np.testing.assert_array_equal(captured[0][0], image)


@pytest.mark.parametrize("route", ["dense", "streaming", "depth"])
def test_all_auto_report_routes_attach_image_rows_and_audit_link(tmp_path, monkeypatch, route):
    peak = _peak()
    rows = [{"path": "figures/ion_images/peak.png", "mass": 121., "total_counts": 4,
             "integration_method": "inclusive_raw_event_mass_bounds", "all_cycles": True}]
    metadata = SimpleNamespace(is_depth_profile=False, polarity="Positive")
    summary = SimpleNamespace(
        mass_axis=np.array([1., 2., 3.]), intensity=np.ones(3), metadata=metadata,
        spectra_by_cycle=np.ones((2, 3)), spectra_cube=np.ones((1, 2, 2, 3)),
        top_peaks=[peak], segmentation={}, warnings=[], representative_cycle_images={},
        get_tic_image=lambda cycle: np.ones((2, 2)),
    )
    monkeypatch.setattr(auto_analyze, "PhiRawReader", lambda: SimpleNamespace(read=lambda *a, **k: summary))
    for name in ("build_total_spectrum_summary", "summarize_depth_profile"):
        monkeypatch.setattr(auto_analyze, name, lambda *a, **k: summary)
    monkeypatch.setattr(auto_analyze, "_write_annotation_outputs",
                        lambda *a, **k: ({"_canonical_peaks": [peak]}, []))
    monkeypatch.setattr(auto_analyze, "find_peaks", lambda *a, **k: [peak])
    monkeypatch.setattr(auto_analyze, "_read_raw_polarity", lambda p: "Positive")
    for name in ("write_image_figure", "write_spectrum_figure", "_write_total_spectrum_csv",
                 "_write_peaks_csv", "_write_pca_results", "_write_kmeans_results", "run_pca", "run_kmeans"):
        monkeypatch.setattr(auto_analyze, name, lambda *a, **k: None)
    monkeypatch.setattr(auto_analyze, "_write_ion_image_artifacts", lambda *a, **k: rows)
    monkeypatch.setattr(auto_analyze, "write_depth_profile_artifacts", lambda *a, **k: {})
    monkeypatch.setattr(auto_analyze, "_write_ion_volume_artifacts", lambda *a, **k: [])
    from tof_sims_studio.reporting import volume_render
    monkeypatch.setattr(volume_render, "render_napari_volume_artifacts", lambda *a, **k: [])
    _calibration(tmp_path, {"status": "not_applied"})
    written = {}
    writer = SimpleNamespace(write_json=lambda path, data: written.update({path: data}))
    kwargs = {"top_n_peaks": 4}
    if route != "streaming":
        kwargs["n_mass_bins"] = 32
    if route != "depth":
        kwargs["warnings"] = []
    function = {"dense": auto_analyze._run_spectrum_outputs,
                "streaming": auto_analyze._run_streaming_spectrum_outputs,
                "depth": auto_analyze._run_depth_profile_outputs}[route]
    result = function(writer, tmp_path, tmp_path / "raw.raw", **kwargs)
    assert result["ion_image_renders"] is rows
    assert result["ion_images_json"] == "tables/ion_images.json"
    assert written["tables/ion_images.json"] is rows


@pytest.mark.slow
def test_real_pmma_report_85_window_matches_independent_event_oracle(project_root, tmp_path, monkeypatch):
    path = project_root / "Examples/data/20240814/TEST_010_Neg_#PMMA.raw"
    if not path.exists():
        pytest.skip("PMMA real RAW is unavailable")
    source = path.read_bytes()
    assert hashlib.sha256(source).hexdigest() == "98277dba556c597d9969dc3c0006371b168d7a2f7710c014b0703686c210e827"
    fit = {"status": "applied", "model": "linear_sqrt_mass",
           "sqrt_slope": .9991508124660091, "sqrt_intercept": .0001292913139561831}
    lo, hi = 84.89426182829953, 85.17183250408615
    _calibration(tmp_path, fit)
    captured = _capture_images(monkeypatch)
    dataset = PhiRawReader().read(path, n_mass_bins=32)
    rows = auto_analyze._write_ion_image_artifacts(
        tmp_path, dataset, [_peak(mass=(lo + hi) / 2, lo_mass=lo, hi_mass=hi)], raw_path=path,
    )
    # Arithmetic RAW word oracle; display calibration is evaluated forward, not
    # through the production inverse-window helper or image integrator.
    words = np.frombuffer(source[20_000:], dtype="<u4").reshape(-1, 2).astype(np.uint64)
    status = words[:, 0] // 2**26
    valid = ((status == 32) | (status == 33)) & (words[:, 1] < 2**25)
    words, status = words[valid], status[valid]
    ticks = words[:, 0] % 2**26 + (status - 32) * 2**26
    source_mass = dataset.metadata.calibration.time_to_mass(ticks)
    display_mass = (fit["sqrt_slope"] * np.sqrt(source_mass) + fit["sqrt_intercept"]) ** 2
    selected = (display_mass >= lo) & (display_mass <= hi)
    xs = words[selected, 1] % 2**11
    ys = (words[selected, 1] // 2**11) % 2**11
    oracle = np.zeros((256, 256), dtype=np.uint64)
    np.add.at(oracle, (ys.astype(np.intp), xs.astype(np.intp)), 1)
    assert int(oracle.sum()) == rows[0]["total_counts"] == 75_756
    np.testing.assert_array_equal(captured[0][0], oracle)
    assert hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(source).digest()
