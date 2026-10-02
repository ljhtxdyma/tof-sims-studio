import csv
import json
import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tof_sims_studio.pipeline import run_auto_analysis
import tof_sims_studio.pipeline.auto_analyze as auto_analyze
from tof_sims_studio.pipeline.depth_profile import DepthProfileSummary
from tof_sims_studio.qc.models import QCSummary


def _qc_summary(
    *,
    data_type="spectrum",
    header_ok=True,
    record_alignment_ok=True,
    metadata_defaulted=False,
    header_trusted=True,
):
    return QCSummary(
        file_path="sample.raw",
        file_size_bytes=3,
        data_type=data_type,
        header_ok=header_ok,
        record_alignment_ok=record_alignment_ok,
        sampled_records=1,
        valid_event_fraction=1.0,
        metadata={
            "mass_range_amu": [1.0, 3.0],
            "metadata_defaulted": metadata_defaulted,
            "header_trusted": header_trusted,
        },
        warnings=[],
    )


class _FakeDataset:
    # This is a synthetic histogram, not a PHI event source.
    raw_event_compatible = False

    def __init__(self):
        self.mass_axis = np.array([1.0, 2.0, 3.0], dtype=np.float64)
        self.spectra_cube = np.ones((1, 2, 2, 3), dtype=np.uint32)

    def get_tic_image(self, cycle=0):
        return np.ones((2, 2), dtype=np.uint32)

    def get_ion_image(self, mass, tolerance=0.1, cycle=0):
        return np.ones((2, 2), dtype=np.uint32) * int(round(mass))


def _patch_lightweight_pipeline(monkeypatch, raw_path):
    monkeypatch.setattr(auto_analyze, "run_phi_raw_qc", lambda path: _qc_summary())

    class FakeReader:
        def read(self, path, *, n_mass_bins=1000):
            return _FakeDataset()

    def fake_figure(*args, **_kwargs):
        path = Path(args[-1])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x89PNG\r\n\x1a\n")
        return path

    def fake_report(output_path, **_kwargs):
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("<html></html>", encoding="utf-8")
        return path

    def fake_export(output_path, **_kwargs):
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"export")
        return path

    monkeypatch.setattr(auto_analyze, "PhiRawReader", FakeReader)
    monkeypatch.setattr(auto_analyze, "write_image_figure", fake_figure)
    monkeypatch.setattr(auto_analyze, "write_spectrum_figure", fake_figure)
    monkeypatch.setattr(
        auto_analyze,
        "find_peaks",
        lambda *_args, **_kwargs: [
            {"mass": 2.0, "intensity": 9.0, "index": 1},
        ],
    )
    monkeypatch.setattr(
        auto_analyze,
        "run_pca",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("pca unavailable")),
    )
    monkeypatch.setattr(
        auto_analyze,
        "run_kmeans",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("kmeans unavailable")),
    )
    monkeypatch.setattr(auto_analyze, "render_html_report", fake_report)
    monkeypatch.setattr(auto_analyze, "export_static_report_pdf", fake_export)
    monkeypatch.setattr(auto_analyze, "export_static_report_pptx", fake_export)
    raw_path.write_bytes(b"raw")


def _create_directory_link(link: Path, target: Path) -> bool:
    try:
        link.symlink_to(target, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        pass

    if os.name != "nt":
        return False

    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def test_report_formats_share_volume_figures_without_duplicate_napari(monkeypatch, tmp_path):
    raw_path = tmp_path / "sample.raw"
    _patch_lightweight_pipeline(monkeypatch, raw_path)
    monkeypatch.setattr(auto_analyze, "run_phi_raw_qc", lambda _: _qc_summary(data_type="depth_profile"))
    napari = {"path": "figures/volumes3d/ion.png", "render": "napari", "mass": 51.0}
    montage = {"path": "figures/volumes/ion.png", "mass": 51.0}

    def depth_outputs(writer, package_root, *_args, **_kwargs):
        writer.write_json("tables/ion_volumes_napari.json", [napari])
        return {"ion_volume_renders": [napari, montage]}

    captured = {}

    def export(path, **kwargs):
        captured[Path(path).suffix] = list(kwargs["artifacts"]["ion_volume_renders"])
        Path(path).write_text("report", encoding="utf-8")

    monkeypatch.setattr(auto_analyze, "_run_depth_profile_outputs", depth_outputs)
    monkeypatch.setattr(auto_analyze, "render_html_report", export)
    monkeypatch.setattr(auto_analyze, "export_static_report_pdf", export)
    monkeypatch.setattr(auto_analyze, "export_static_report_pptx", export)
    run_auto_analysis(raw_path, output_root=tmp_path / "out")

    assert captured == {suffix: [napari, montage] for suffix in (".html", ".pdf", ".pptx")}


def test_spectrum_outputs_use_streaming_fallback_when_dense_cube_is_too_large(
    monkeypatch, tmp_path
):
    raw_path = tmp_path / "large.raw"
    raw_path.write_bytes(b"raw")

    class MemoryLimitedReader:
        def read(self, *_args, **_kwargs):
            raise ValueError(
                "Full spectrum cube would exceed the in-memory reader limit; "
                "use the streaming total-spectrum pipeline instead."
            )

    captured = {}
    monkeypatch.setattr(auto_analyze, "PhiRawReader", MemoryLimitedReader)
    monkeypatch.setattr(
        auto_analyze,
        "_run_streaming_spectrum_outputs",
        lambda writer, package_root, path, **kwargs: captured.update(
            writer=writer,
            package_root=package_root,
            path=path,
            kwargs=kwargs,
        ) or {"total_spectrum": "figures/overview/total_spectrum.png"},
    )
    writer = SimpleNamespace()
    warnings = []

    artifacts = auto_analyze._run_spectrum_outputs(
        writer,
        tmp_path,
        raw_path,
        n_mass_bins=10_000,
        top_n_peaks=7,
        warnings=warnings,
    )

    assert captured["path"] == raw_path
    assert captured["kwargs"]["top_n_peaks"] == 7
    assert artifacts["total_spectrum"].endswith("total_spectrum.png")


def test_streaming_fallback_provenance_does_not_claim_skipped_sklearn(
    monkeypatch, tmp_path
):
    raw_path = tmp_path / "large.raw"
    _patch_lightweight_pipeline(monkeypatch, raw_path)

    class MemoryLimitedReader:
        def read(self, *_args, **_kwargs):
            raise ValueError(
                "Full spectrum cube would exceed the in-memory reader limit; "
                "use the streaming total-spectrum pipeline instead."
            )

    monkeypatch.setattr(auto_analyze, "PhiRawReader", MemoryLimitedReader)
    monkeypatch.setattr(
        auto_analyze,
        "_run_streaming_spectrum_outputs",
        lambda *_args, **_kwargs: {
            "total_spectrum": "figures/overview/total_spectrum.png",
            "peaks": "tables/peaks.csv",
            "_executed_plugins": [],
        },
    )

    result = run_auto_analysis(raw_path, output_root=tmp_path / "out")
    provenance = json.loads(
        (result.package.root / "provenance.json").read_text(encoding="utf-8")
    )
    plugin_ids = {entry["id"] for entry in provenance["plugins"]}

    assert "sklearn.decomposition.PCA" not in plugin_ids
    assert "sklearn.cluster.KMeans" not in plugin_ids


def test_run_auto_analysis_creates_result_package(sample_raw_small, tmp_path):
    result = run_auto_analysis(
        sample_raw_small,
        output_root=tmp_path,
        n_mass_bins=200,
        top_n_peaks=3,
    )

    root = result.package.root
    assert root.exists()
    assert (root / "manifest.json").exists()
    assert (root / "parameters.json").exists()
    assert (root / "provenance.json").exists()
    assert (root / "qc/qc_summary.json").exists()
    assert (root / "qc/plugin_health.json").exists()
    assert (root / "metadata/raw_test_info.json").exists()
    assert (root / "metadata/raw_test_info.txt").exists()
    assert (root / "figures/overview/tic.png").exists()
    assert (root / "figures/overview/total_spectrum.png").exists()
    assert (root / "tables/total_spectrum.csv").exists()
    assert (root / "tables/peaks.csv").exists()
    assert (root / "tables/annotated_peaks.csv").exists()
    assert (root / "tables/formula_candidates.csv").exists()
    assert (root / "qc/peak_annotation.json").exists()
    assert (root / "report.html").exists()
    assert (root / "report.pdf").exists()
    assert (root / "report.pptx").exists()
    assert (root / "tables/ion_images.json").exists()

    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["data_type"] == "spectrum"
    assert manifest["status"] in {"completed", "completed_with_warnings"}

    provenance = json.loads((root / "provenance.json").read_text(encoding="utf-8"))
    assert provenance["parser"] == "phi_raw_v1"
    assert provenance["input_file_hash"]
    assert provenance["kernels"]
    assert provenance["plugins"]
    plugin_ids = {entry["id"] for entry in provenance["plugins"]}
    assert "sklearn.decomposition.PCA" in plugin_ids
    assert "sklearn.cluster.KMeans" in plugin_ids

    plugin_health = json.loads((root / "qc/plugin_health.json").read_text(encoding="utf-8"))
    assert any(entry["plugin_id"] == "format.pyimzml" for entry in plugin_health)

    raw_test_info = json.loads((root / "metadata/raw_test_info.json").read_text(encoding="utf-8"))
    assert raw_test_info["summary"]["instrument"] == "nanoTOF3+"
    assert raw_test_info["fields_by_key"]["Sputter Gun Type"]
    assert any(section["name"] == "GCIB" for section in raw_test_info["sections"])

    with (root / "tables/peaks.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows
    assert "." not in rows[0]["index"]
    assert int(rows[0]["index"]) >= 0

    assert (root / "tables/total_spectrum.csv").read_text(encoding="utf-8").startswith(
        "mass,intensity"
    )
    with (root / "tables/annotated_peaks.csv").open(encoding="utf-8", newline="") as handle:
        annotated_rows = list(csv.DictReader(handle))
    assert annotated_rows
    assert "best_formula" in annotated_rows[0]
    assert result.status.value in {"completed", "completed_with_warnings"}


def test_unmatched_peak_annotation_candidates_are_qc_notes_not_package_warnings(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(
        auto_analyze,
        "build_total_spectrum_summary",
        lambda _raw_path, **_kwargs: SimpleNamespace(
            mass_axis=np.array([1.0, 2.0, 3.0], dtype=np.float64),
            intensity=np.array([1.0, 8.0, 2.0], dtype=np.float64),
        ),
    )
    monkeypatch.setattr(
        auto_analyze,
        "detect_peaks",
        lambda *_args, **_kwargs: [
            SimpleNamespace(
                mass=2.0, apex_mass=2.0, intensity=8.0, area=8.0, fwhm_da=0.01,
                resolution=200.0, snr=9.0, index=1, left_idx=0, right_idx=2,
            )
        ],
    )
    monkeypatch.setattr(
        auto_analyze,
        "write_peak_annotation_artifacts",
        lambda *_args, **_kwargs: {
            "annotated_peak_count": 10,
            "unmatched_peak_count": 1,
        },
    )

    artifacts, warnings = auto_analyze._write_annotation_outputs(
        tmp_path / "sample.raw",
        tmp_path,
        fallback_mass_axis=np.array([1.0, 2.0, 3.0], dtype=np.float64),
        fallback_spectrum=np.array([1.0, 8.0, 2.0], dtype=np.float64),
        fallback_peaks=[{"mass": 2.0, "intensity": 8.0, "index": 1}],
        top_n_peaks=10,
        polarity="Positive",
    )

    assert artifacts["unmatched_peak_count"] == 1
    assert warnings == []


@pytest.mark.parametrize(
    "qc_kwargs",
    [
        {"data_type": "unknown"},
        {"header_ok": False},
        {"record_alignment_ok": False},
        {"metadata_defaulted": True},
        {"header_trusted": False},
    ],
)
def test_run_auto_analysis_rejects_untrusted_qc_before_reader(
    monkeypatch, tmp_path, qc_kwargs
):
    raw_path = tmp_path / "sample.raw"
    raw_path.write_bytes(b"raw")
    monkeypatch.setattr(
        auto_analyze, "run_phi_raw_qc", lambda path: _qc_summary(**qc_kwargs)
    )

    class ReaderShouldNotRun:
        def read(self, *_args, **_kwargs):
            raise AssertionError("reader should not run")

    monkeypatch.setattr(auto_analyze, "PhiRawReader", ReaderShouldNotRun)

    with pytest.raises(ValueError, match="trusted PHI RAW spectrum"):
        run_auto_analysis(raw_path, output_root=tmp_path / "out")

    assert not (tmp_path / "out" / "analysis_sample" / "manifest.json").exists()
    assert not (tmp_path / "out" / "analysis_sample" / "report.html").exists()


def test_run_auto_analysis_handles_depth_profile_without_full_reader(monkeypatch, tmp_path):
    raw_path = tmp_path / "depth.raw"
    raw_path.write_bytes(b"raw")
    monkeypatch.setattr(
        auto_analyze,
        "run_phi_raw_qc",
        lambda path: _qc_summary(data_type="depth_profile"),
    )

    class ReaderShouldNotRun:
        def read(self, *_args, **_kwargs):
            raise AssertionError("reader should not run")

    monkeypatch.setattr(auto_analyze, "PhiRawReader", ReaderShouldNotRun)

    def fake_summary(*_args, **_kwargs):
        return DepthProfileSummary(
            mass_axis=np.array([1.0, 2.0, 3.0], dtype=np.float64),
            tic_by_cycle=np.array([4, 6], dtype=np.uint64),
            spectra_by_cycle=np.array([[1, 3, 0], [0, 3, 3]], dtype=np.uint64),
            top_peaks=[{"mass": 2.0, "intensity": 6.0, "index": 1}],
            representative_cycle_images={0: np.ones((2, 2), dtype=np.uint32)},
            segmentation={"status": "estimated", "strategy": "test"},
            warnings=["depth segmentation is estimated"],
        )

    def fake_depth_artifacts(_root, _summary):
        return {
            "depth_tic": "figures/depth/tic_by_cycle.png",
            "depth_peak_curves": [
                {"mass": 2.0, "index": 1, "intensity": 6.0, "path": "figures/depth/peak_01_depth_curve.png"}
            ],
            "depth_representative_images": [
                {"cycle": 0, "path": "figures/depth/cycle_000_tic.png"}
            ],
            "depth_segmentation": {"status": "estimated"},
        }

    def fake_figure(*args, **_kwargs):
        path = Path(args[-1])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x89PNG\r\n\x1a\n")
        return path

    def fake_report(output_path, **_kwargs):
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("<html></html>", encoding="utf-8")
        return path

    def fake_export(output_path, **_kwargs):
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"export")
        return path

    monkeypatch.setattr(auto_analyze, "summarize_depth_profile", fake_summary)
    monkeypatch.setattr(auto_analyze, "_write_ion_image_artifacts", lambda *args, **kwargs: [])
    monkeypatch.setattr(auto_analyze, "write_depth_profile_artifacts", fake_depth_artifacts)
    monkeypatch.setattr(auto_analyze, "write_spectrum_figure", fake_figure)
    monkeypatch.setattr(auto_analyze, "render_html_report", fake_report)
    monkeypatch.setattr(auto_analyze, "export_static_report_pdf", fake_export)
    monkeypatch.setattr(auto_analyze, "export_static_report_pptx", fake_export)

    result = run_auto_analysis(raw_path, output_root=tmp_path / "out")

    root = result.package.root
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["data_type"] == "depth_profile"
    assert (root / "tables/total_spectrum.csv").exists()
    assert (root / "tables/peaks.csv").exists()
    assert (root / "tables/annotated_peaks.csv").exists()
    assert (root / "tables/formula_candidates.csv").exists()
    assert (root / "qc/peak_annotation.json").exists()
    assert (root / "tables/depth_summary.json").exists()
    assert (root / "report.pdf").exists()
    assert (root / "report.pptx").exists()
    assert result.status is auto_analyze.PackageStatus.COMPLETED_WITH_WARNINGS


def test_run_auto_analysis_writes_reference_comparison(monkeypatch, tmp_path):
    raw_path = tmp_path / "sample.raw"
    _patch_lightweight_pipeline(monkeypatch, raw_path)
    reference_root = tmp_path / "reference_exports"
    reference_table = reference_root / "sample" / "total_spectrum" / "total_spectrum.csv"
    reference_table.parent.mkdir(parents=True)
    reference_table.write_text(
        "mass,intensity\n1,4\n2,4\n3,4\n",
        encoding="utf-8",
    )

    result = run_auto_analysis(
        raw_path,
        output_root=tmp_path / "out",
        reference_root=reference_root,
    )

    comparison = json.loads(
        (result.package.root / "qc/reference_comparison.json").read_text(encoding="utf-8")
    )
    assert comparison["status"] == "passed"
    assert comparison["metrics"][0]["name"] == "total_spectrum"


def test_report_failure_does_not_write_completed_manifest(monkeypatch, tmp_path):
    raw_path = tmp_path / "sample.raw"
    _patch_lightweight_pipeline(monkeypatch, raw_path)

    def fail_report(output_path, **_kwargs):
        raise RuntimeError("render failed")

    monkeypatch.setattr(auto_analyze, "render_html_report", fail_report)

    with pytest.raises(RuntimeError, match="render failed"):
        run_auto_analysis(raw_path, output_root=tmp_path / "out")

    root = tmp_path / "out" / "analysis_sample"
    assert (root / "provenance.json").exists()
    assert (root / "warnings.json").exists()
    assert not (root / "manifest.json").exists()


def test_run_auto_analysis_uses_unique_package_roots(monkeypatch, tmp_path):
    raw_path = tmp_path / "sample.raw"
    _patch_lightweight_pipeline(monkeypatch, raw_path)

    first = run_auto_analysis(raw_path, output_root=tmp_path / "out")
    second = run_auto_analysis(raw_path, output_root=tmp_path / "out")

    assert first.package.root != second.package.root
    assert first.package.root.name == "analysis_sample"
    assert second.package.root.name == "analysis_sample_001"
    assert (first.package.root / "manifest.json").exists()
    assert (second.package.root / "manifest.json").exists()


def test_run_auto_analysis_reserves_unique_package_roots_concurrently(
    monkeypatch, tmp_path
):
    raw_path = tmp_path / "sample.raw"
    _patch_lightweight_pipeline(monkeypatch, raw_path)
    barrier = threading.Barrier(2)

    def synchronized_qc(path):
        barrier.wait(timeout=10)
        return _qc_summary()

    monkeypatch.setattr(auto_analyze, "run_phi_raw_qc", synchronized_qc)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(run_auto_analysis, raw_path, output_root=tmp_path / "out")
            for _ in range(2)
        ]
        results = [future.result(timeout=20) for future in futures]

    roots = {result.package.root for result in results}
    root_names = {root.name for root in roots}

    assert len(roots) == 2
    assert root_names == {"analysis_sample", "analysis_sample_001"}
    assert all((root / "manifest.json").exists() for root in roots)


def test_peaks_csv_writes_integer_index(monkeypatch, tmp_path):
    raw_path = tmp_path / "sample.raw"
    _patch_lightweight_pipeline(monkeypatch, raw_path)

    result = run_auto_analysis(raw_path, output_root=tmp_path / "out")

    with (result.package.root / "tables/peaks.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        rows = list(csv.DictReader(handle))

    assert rows[0]["index"] == "1"
    assert "." not in rows[0]["index"]
    assert int(rows[0]["index"]) == 1


def test_run_auto_analysis_rejects_symlinked_output_parent_before_qc(
    monkeypatch, tmp_path
):
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "linked_parent"
    if not _create_directory_link(link, target):
        pytest.skip("Directory symlink or junction creation unavailable")

    qc_called = False

    def fail_if_called(path):
        nonlocal qc_called
        qc_called = True
        raise AssertionError("qc should not run")

    monkeypatch.setattr(auto_analyze, "run_phi_raw_qc", fail_if_called)

    with pytest.raises(ValueError, match="symlinks or junctions"):
        run_auto_analysis(tmp_path / "sample.raw", output_root=link / "out")

    assert qc_called is False


def test_run_auto_analysis_fails_when_module_gate_denies_parser_or_builder(monkeypatch, tmp_path):
    raw_path = tmp_path / "sample.raw"
    raw_path.write_bytes(b"raw")
    qc_called = False

    def blocked_gate(module_names, *, modules=None):
        raise ValueError("module gate blocked")

    def fail_if_called(path):
        nonlocal qc_called
        qc_called = True
        raise AssertionError("qc should not run")

    class ReaderShouldNotRun:
        def read(self, *_args, **_kwargs):
            raise AssertionError("reader should not run")

    monkeypatch.setattr(auto_analyze, "require_modules_approved_for_new_pipeline", blocked_gate)
    monkeypatch.setattr(auto_analyze, "run_phi_raw_qc", fail_if_called)
    monkeypatch.setattr(auto_analyze, "PhiRawReader", ReaderShouldNotRun)

    with pytest.raises(ValueError, match="module gate blocked"):
        run_auto_analysis(raw_path, output_root=tmp_path / "out")

    assert qc_called is False


def test_auto_report_long_legal_filename_preserves_source_and_unique_packages(monkeypatch, tmp_path):
    # NTFS permits 255 UTF-16 units per source filename. The extended prefix
    # isolates that component boundary from the machine's MAX_PATH setting.
    source_parent = Path("\\\\?\\" + str(tmp_path.resolve())) if os.name == "nt" else tmp_path
    source = source_parent / ("a" * 251 + ".raw")
    _patch_lightweight_pipeline(monkeypatch, source)
    original = source.read_bytes()
    first = run_auto_analysis(source, output_root=source_parent / "reports")
    saved_manifest = (first.package.root / "manifest.json").read_bytes()
    second = run_auto_analysis(source, output_root=source_parent / "reports")
    assert first.package.root != second.package.root
    assert len(first.package.root.name.encode("utf-8")) <= 120
    assert len(second.package.root.name.encode("utf-8")) <= 124
    assert (first.package.root / "manifest.json").read_bytes() == saved_manifest
    manifest = json.loads(saved_manifest)
    assert manifest["project_name"] == source.stem
    assert manifest["input_files"] == [str(source)]
    assert first.package.project_name == source.stem
    assert first.package.input_files == [source]
    assert (first.package.root / "report.html").is_file()
    assert (first.package.root / "tables/total_spectrum.csv").is_file()
    assert source.read_bytes() == original
