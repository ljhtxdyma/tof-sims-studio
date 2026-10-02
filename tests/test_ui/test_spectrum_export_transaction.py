"""CSV and provenance publication preserve matching output pairs on failure."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pytest
from qtpy.QtWidgets import QFileDialog

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.ui.main_window import MainWindow


def _dataset(path: Path) -> SpectrumDataset:
    path.write_bytes(b"Synthetic source identity; not a parsed RAW")
    return SpectrumDataset(
        metadata=DatasetMetadata(
            source_path=str(path), instrument="Synthetic test", polarity="Positive",
            pixel_size_um=1., image_shape=(1, 2), mass_range_amu=(1., 2.), n_cycles=1,
            is_depth_profile=False, raw_metadata={},
        ),
        mass_axis=np.array([1., 2.]), spectra_cube=np.ones((1, 1, 2, 2)),
    )


def _setup(monkeypatch, tmp_path, existing=False):
    folder = tmp_path / "exports"
    folder.mkdir()
    target = folder / "spectrum.csv"
    sidecar = target.with_suffix(".csv.provenance.json")
    old_csv = b"m_z,intensity_counts\n1.000000,99.000000\n"
    old_sidecar = json.dumps({
        "mass_calibration": {"title": "Old calibration"},
        "exported_csv": {"sha256": hashlib.sha256(old_csv).hexdigest()},
    }).encode()
    if existing:
        target.write_bytes(old_csv)
        sidecar.write_bytes(old_sidecar)
    window = MainWindow()
    window.controller._dataset = _dataset(tmp_path / "source.raw")
    window._spec_mass_axis = np.array([1., 2.])
    window._spec_intensity = np.array([3., 4.])
    window._last_calibration_report = {"title": "New calibration", "anchors": [{"mass": 1.}]}
    window._update_action_states()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(target), "CSV"))
    return window, target, sidecar, old_csv, old_sidecar


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("failure", ["csv_stage", "sidecar_stage", "csv_publish", "sidecar_publish"])
def test_pair_failure_preserves_existing_outputs_or_leaves_fresh_paths_absent(
    qapp, monkeypatch, tmp_path, existing, failure,
):
    window, target, sidecar, old_csv, old_sidecar = _setup(monkeypatch, tmp_path, existing)
    open_file, replace_file = Path.open, Path.replace
    failed = []

    def controlled_open(path, mode="r", *args, **kwargs):
        destination = sidecar if failure == "sidecar_stage" else target
        if failure.endswith("stage") and mode == "x" and path.name.startswith(f".{destination.name}."):
            failed.append(failure)
            raise PermissionError(f"Injected {failure}")
        return open_file(path, mode, *args, **kwargs)

    def controlled_replace(path, destination):
        wanted = sidecar if failure == "sidecar_publish" else target
        if failure.endswith("publish") and path.name.endswith(".tmp") and Path(destination) == wanted:
            failed.append(failure)
            raise PermissionError(f"Injected {failure}")
        return replace_file(path, destination)

    monkeypatch.setattr(Path, "open", controlled_open)
    monkeypatch.setattr(Path, "replace", controlled_replace)
    window._ui_actions["export_spectrum"].trigger()

    assert failed == [failure]
    if existing:
        assert target.read_bytes() == old_csv
        assert sidecar.read_bytes() == old_sidecar
    else:
        assert not target.exists() and not sidecar.exists()
    assert sorted(path.name for path in target.parent.iterdir()) == (
        sorted([target.name, sidecar.name]) if existing else []
    )
    record = window.properties_panel.current_record
    assert record.status == "error"
    assert dict(record.results)["Publication"] == "Not committed"
    assert failure in dict(record.results)["Error"]
    assert "Export failed" in window._status_bar.currentMessage()
    assert "Exported spectrum" not in window._status_bar.currentMessage()


@pytest.mark.parametrize("existing", [False, True])
def test_success_publishes_matching_hash_source_and_calibration(qapp, monkeypatch, tmp_path, existing):
    window, target, sidecar, _, _ = _setup(monkeypatch, tmp_path, existing)
    source = window.controller.dataset.metadata.source_path
    window._export_spectrum()

    contents = target.read_bytes()
    assert contents == b"m_z,intensity_counts\n1.000000,3.000000\n2.000000,4.000000\n"
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    digest = hashlib.sha256(contents).hexdigest()
    assert payload["schema"] == "tof-sims-studio-spectrum-export-v1"
    assert payload["exported_csv"] == {"path": str(target), "sha256": digest,
                                       "size_bytes": len(contents)}
    assert payload["mass_calibration"] == window._last_calibration_report
    assert payload["operation"]["dataset_source"] == source
    record = window.properties_panel.current_record
    assert record.status == "success" and record.dataset_source == source
    assert dict(record.results)["CSV SHA256"] == digest
    assert payload["operation"] == record.to_dict()
    assert sorted(path.name for path in target.parent.iterdir()) == sorted([target.name, sidecar.name])


def test_save_dialog_source_change_does_not_relabel_captured_export(qapp, monkeypatch, tmp_path):
    window, target, sidecar, _, _ = _setup(monkeypatch, tmp_path)
    original_source = window.controller.dataset.metadata.source_path

    def choose_file(*_args, **_kwargs):
        window._spec_mass_axis[:] = 100
        window._spec_intensity[:] = 200
        window._last_calibration_report["anchors"][0]["mass"] = 999
        window._last_calibration_report = {"title": "Replacement calibration"}
        window.controller._dataset = _dataset(tmp_path / "replacement.raw")
        return str(target), "CSV"

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose_file)
    window._export_spectrum()

    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    assert target.read_text() == "m_z,intensity_counts\n1.000000,3.000000\n2.000000,4.000000\n"
    assert payload["mass_calibration"] == {"title": "New calibration", "anchors": [{"mass": 1.}]}
    assert payload["operation"]["dataset_source"] == original_source
    assert window.properties_panel.current_record.dataset_source == original_source


@pytest.mark.parametrize("which", ["csv", "sidecar"])
def test_export_rejects_exact_captured_source_path_before_staging(qapp, monkeypatch, tmp_path, which):
    window, target, sidecar, _, _ = _setup(monkeypatch, tmp_path)
    source = Path(window.controller.dataset.metadata.source_path)
    original = source.read_bytes()
    if which == "csv":
        selected = source
        expected_sidecar = source.with_suffix(source.suffix + ".provenance.json")
    else:
        # A synthetic dataset can have any source extension; protect its identity
        # independently of the CSV filename and reader-format contracts.
        source.replace(sidecar)
        window.controller.dataset.metadata.source_path = str(sidecar)
        source = sidecar
        selected = target
        expected_sidecar = sidecar
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(selected), "All Files"))
    window._ui_actions["export_spectrum"].trigger()

    assert source.read_bytes() == original
    assert window.properties_panel.current_record.status == "error"
    assert "must not overwrite an input file" in window._status_bar.currentMessage()
    assert not target.exists()
    if which == "csv":
        assert not expected_sidecar.exists()
    assert not list(source.parent.glob(".*.tmp"))


@pytest.mark.parametrize("source_type", ["raw", "imzml", "ibd"])
@pytest.mark.parametrize("which", ["csv", "sidecar"])
def test_export_rejects_hard_link_alias_of_input_and_imzml_companion(
    qapp, monkeypatch, tmp_path, source_type, which,
):
    window, target, sidecar, _, _ = _setup(monkeypatch, tmp_path)
    if source_type == "raw":
        source = Path(window.controller.dataset.metadata.source_path)
        protected = [source]
    else:
        source = tmp_path / "source.imzML"
        window.controller._dataset = _dataset(source)
        companion = source.with_suffix(".ibd")
        companion.write_bytes(b"Synthetic binary companion: preserve original bytes")
        protected = [source, companion]
        source = source if source_type == "imzml" else companion
    original = {asset: asset.read_bytes() for asset in protected}
    alias = target if which == "csv" else sidecar
    os.link(source, alias)
    window._ui_actions["export_spectrum"].trigger()

    assert {asset: asset.read_bytes() for asset in protected} == original
    assert alias.read_bytes() == original[source]
    assert not (sidecar if which == "csv" else target).exists()
    assert window.properties_panel.current_record.status == "error"
    assert "must not overwrite an input file" in window._status_bar.currentMessage()
    assert sorted(path.name for path in target.parent.iterdir()) == [alias.name]


def test_source_identity_verification_failure_rejects_export(qapp, monkeypatch, tmp_path):
    window, target, sidecar, old_csv, old_sidecar = _setup(monkeypatch, tmp_path, True)
    source = Path(window.controller.dataset.metadata.source_path)
    original = source.read_bytes()
    same_file = Path.samefile

    def deny_identity(path, other):
        if path == target and Path(other) == source:
            raise PermissionError("Cannot verify source identity")
        return same_file(path, other)

    monkeypatch.setattr(Path, "samefile", deny_identity)
    window._ui_actions["export_spectrum"].trigger()

    assert source.read_bytes() == original
    assert target.read_bytes() == old_csv and sidecar.read_bytes() == old_sidecar
    assert window.properties_panel.current_record.status == "error"
    assert "Cannot verify source identity" in window._status_bar.currentMessage()


@pytest.mark.parametrize("source_type", ["raw", "ibd"])
@pytest.mark.parametrize("change", ["move", "replace"])
def test_captured_input_identity_remains_protected_after_save_dialog_path_change(
    qapp, monkeypatch, tmp_path, source_type, change,
):
    window, target, sidecar, _, _ = _setup(monkeypatch, tmp_path)
    if source_type == "raw":
        source = Path(window.controller.dataset.metadata.source_path)
    else:
        imzml = tmp_path / "source.imzML"
        window.controller._dataset = _dataset(imzml)
        source = imzml.with_suffix(".ibd")
        source.write_bytes(b"Synthetic companion must survive path changes")
    original = source.read_bytes()
    os.link(source, target)
    moved = source.with_name("relocated-input" + source.suffix)

    def choose_file(*_args, **_kwargs):
        source.replace(moved)
        if change == "replace":
            source.write_bytes(b"A later replacement asset must also remain unchanged")
        return str(target), "CSV"

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose_file)
    window._ui_actions["export_spectrum"].trigger()

    assert target.read_bytes() == original and moved.read_bytes() == original
    if change == "replace":
        assert source.read_bytes() == b"A later replacement asset must also remain unchanged"
    assert not sidecar.exists()
    assert window.properties_panel.current_record.status == "error"
    assert "must not overwrite an input file" in window._status_bar.currentMessage()


@pytest.mark.parametrize("known_source", [False, True])
def test_explicit_non_csv_suffix_is_rejected_for_every_source(qapp, monkeypatch, tmp_path, known_source):
    window, target, _, _, _ = _setup(monkeypatch, tmp_path)
    if not known_source:
        window.controller.dataset.metadata.source_path = ""
        window._active_path = None
    selected = target.with_suffix(".raw")
    original = b"An unrelated user asset must remain untouched"
    selected.write_bytes(original)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(selected), "All Files"))
    window._ui_actions["export_spectrum"].trigger()

    assert selected.read_bytes() == original
    assert sorted(path.name for path in target.parent.iterdir()) == [selected.name]
    assert window.properties_panel.current_record.status == "error"
    assert "requires a .csv filename" in window._status_bar.currentMessage()


def test_filename_without_suffix_gets_csv_extension(qapp, monkeypatch, tmp_path):
    window, target, sidecar, _, _ = _setup(monkeypatch, tmp_path)
    selected = target.with_suffix("")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(selected), "CSV"))
    window._export_spectrum()

    assert target.exists() and sidecar.exists() and not selected.exists()
    assert window.properties_panel.current_record.status == "success"


@pytest.mark.parametrize("language", ["en", "zh"])
def test_uncalibrated_imzml_export_captures_input_axis_and_grid_origin(
    qapp, monkeypatch, tmp_path, language,
):
    window, target, sidecar, _, _ = _setup(monkeypatch, tmp_path)
    source = tmp_path / "source.imzML"
    window.controller._dataset = _dataset(source)
    metadata = window.controller.dataset.metadata
    metadata.instrument = "imzML"
    metadata.raw_metadata = {"imzml_coordinate_origin": 1, "imzml_mode": "continuous",
                             "imzml_z_position": 2}
    window._last_calibration_report = None
    window._language = language

    def choose_file(*_args, **_kwargs):
        metadata.raw_metadata["imzml_coordinate_origin"] = 0
        window.controller._dataset = _dataset(tmp_path / "replacement.raw")
        return str(target), "CSV"

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose_file)
    window._export_spectrum()

    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    assert payload["source_grid_origin"] == 1
    assert payload["source_grid_metadata"] == {"imzml_coordinate_origin": 1,
                                              "imzml_mode": "continuous", "imzml_z_position": 2}
    assert payload["operation"]["dataset_source"] == str(source)
    assert payload["mass_calibration"] is None
    assert dict(window.properties_panel.current_record.provenance)["Input mass calibration"] == (
        "Original input mass axis"
    )
    assert window._tr("Original input mass axis") == (
        "原始输入质量轴" if language == "zh" else "Original input mass axis"
    )


def test_retiring_old_sidecar_failure_restores_original_pair(qapp, monkeypatch, tmp_path):
    window, target, sidecar, old_csv, old_sidecar = _setup(monkeypatch, tmp_path, True)
    replace_file = Path.replace

    def deny_backup(path, destination):
        if path == sidecar and Path(destination).suffix == ".bak":
            raise PermissionError("Old provenance is locked")
        return replace_file(path, destination)

    monkeypatch.setattr(Path, "replace", deny_backup)
    window._export_spectrum()

    assert target.read_bytes() == old_csv and sidecar.read_bytes() == old_sidecar
    assert sorted(path.name for path in target.parent.iterdir()) == sorted([target.name, sidecar.name])
    assert window.properties_panel.current_record.status == "error"


def test_blocked_rollback_retains_recoverable_old_pair_without_stale_sidecar(
    qapp, monkeypatch, tmp_path,
):
    window, target, sidecar, old_csv, old_sidecar = _setup(monkeypatch, tmp_path, True)
    replace_file = Path.replace

    def fail_publish_and_rollback(path, destination):
        destination = Path(destination)
        if path.name.endswith(".tmp") and destination == sidecar:
            raise PermissionError("New provenance publication denied")
        if path == target and destination.name.endswith(".tmp"):
            raise PermissionError("New CSV is temporarily locked")
        return replace_file(path, destination)

    monkeypatch.setattr(Path, "replace", fail_publish_and_rollback)
    window._export_spectrum()

    assert target.exists() and not sidecar.exists(), "Old provenance must not accompany new CSV"
    record = window.properties_panel.current_record
    results = dict(record.results)
    assert record.status == "error" and len(results["Recovery files"]) == 2
    recovery = {Path(path).read_bytes() for path in results["Recovery files"]}
    assert recovery == {old_csv, old_sidecar}
    assert results["Recovery errors"]
    assert "Recovery files retained" in window._status_bar.currentMessage()
    assert "Exported spectrum" not in window._status_bar.currentMessage()


@pytest.mark.parametrize("which", ["csv", "sidecar"])
def test_existing_directory_is_rejected_without_touching_other_output(qapp, monkeypatch, tmp_path, which):
    window, target, sidecar, old_csv, old_sidecar = _setup(monkeypatch, tmp_path, True)
    directory = target if which == "csv" else sidecar
    directory.unlink()
    directory.mkdir()
    sentinel = directory / "keep.txt"
    sentinel.write_bytes(b"Keep this user result")
    window._export_spectrum()

    assert sentinel.read_bytes() == b"Keep this user result"
    other = sidecar if which == "csv" else target
    assert other.read_bytes() == (old_sidecar if which == "csv" else old_csv)
    assert window.properties_panel.current_record.status == "error"


@pytest.mark.parametrize("which", ["csv", "sidecar", "parent"])
def test_link_metadata_is_rejected_before_output_changes(qapp, monkeypatch, tmp_path, which):
    window, target, sidecar, old_csv, old_sidecar = _setup(monkeypatch, tmp_path, True)
    linked = target if which == "csv" else sidecar if which == "sidecar" else target.parent
    is_link = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda path: path == linked or is_link(path))
    window._export_spectrum()

    assert target.read_bytes() == old_csv and sidecar.read_bytes() == old_sidecar
    assert sorted(path.name for path in target.parent.iterdir()) == sorted([target.name, sidecar.name])
    assert window.properties_panel.current_record.status == "error"
    assert "must not contain links" in window._status_bar.currentMessage()


def test_junction_metadata_is_rejected_without_python312_path_helper(qapp, monkeypatch, tmp_path):
    window, target, sidecar, old_csv, old_sidecar = _setup(monkeypatch, tmp_path, True)
    lstat = Path.lstat

    class TaggedStat:
        st_reparse_tag = 0xA0000003

        def __init__(self, original):
            self.original = original

        def __getattr__(self, key):
            return getattr(self.original, key)

    monkeypatch.setattr(Path, "is_junction", None, raising=False)
    monkeypatch.setattr(Path, "lstat", lambda path: TaggedStat(lstat(path))
                        if path == target.parent else lstat(path))
    window._export_spectrum()

    assert target.read_bytes() == old_csv and sidecar.read_bytes() == old_sidecar
    assert window.properties_panel.current_record.status == "error"
    assert "must not contain links" in window._status_bar.currentMessage()


@pytest.mark.parametrize("existing", [False, True])
def test_partial_csv_stage_write_failure_cleans_only_created_stage(qapp, monkeypatch, tmp_path, existing):
    window, target, sidecar, old_csv, old_sidecar = _setup(monkeypatch, tmp_path, existing)
    open_file = Path.open

    class PartialWrite:
        def __init__(self, handle):
            self.handle = handle
            self.writes = 0

        def __enter__(self):
            self.handle.__enter__()
            return self

        def __exit__(self, *args):
            return self.handle.__exit__(*args)

        def write(self, text):
            self.writes += 1
            if self.writes > 1:
                raise OSError("Disk full during CSV staging")
            return self.handle.write(text)

    def partial_open(path, mode="r", *args, **kwargs):
        handle = open_file(path, mode, *args, **kwargs)
        return PartialWrite(handle) if mode == "x" and path.name.startswith(f".{target.name}.") else handle

    monkeypatch.setattr(Path, "open", partial_open)
    window._ui_actions["export_spectrum"].trigger()

    if existing:
        assert target.read_bytes() == old_csv and sidecar.read_bytes() == old_sidecar
    else:
        assert not target.exists() and not sidecar.exists()
    assert not list(target.parent.glob("*.tmp"))
    assert window.properties_panel.current_record.status == "error"


def test_stage_name_collision_does_not_remove_unowned_file(qapp, monkeypatch, tmp_path):
    from types import SimpleNamespace
    import uuid

    window, target, sidecar, _, _ = _setup(monkeypatch, tmp_path)
    unowned = target.with_name(f".{target.name}.fixed.tmp")
    unowned.write_bytes(b"An unrelated temporary file")
    monkeypatch.setattr(uuid, "uuid4", lambda: SimpleNamespace(hex="fixed"))
    window._ui_actions["export_spectrum"].trigger()

    assert unowned.read_bytes() == b"An unrelated temporary file"
    assert not target.exists() and not sidecar.exists()
    assert window.properties_panel.current_record.status == "error"


def test_recovery_error_reporting_does_not_require_backup_metadata(qapp, monkeypatch, tmp_path):
    window, target, sidecar, old_csv, old_sidecar = _setup(monkeypatch, tmp_path, True)
    replace_file, exists = Path.replace, Path.exists
    failed = []

    def deny_publish_and_reclaim(path, destination):
        destination = Path(destination)
        if path.name.endswith(".tmp") and destination == sidecar:
            failed.append(True)
            raise PermissionError("Provenance publication denied")
        if path == target and destination.name.endswith(".tmp"):
            raise PermissionError("Published CSV is locked")
        return replace_file(path, destination)

    def deny_backup_probe(path):
        if failed and path.suffix == ".bak":
            raise PermissionError("Backup metadata unavailable")
        return exists(path)

    monkeypatch.setattr(Path, "replace", deny_publish_and_reclaim)
    monkeypatch.setattr(Path, "exists", deny_backup_probe)
    window._ui_actions["export_spectrum"].trigger()

    record = window.properties_panel.current_record
    assert record.status == "error"
    recovery = dict(record.results)["Recovery files"]
    assert {Path(path).read_bytes() for path in recovery} == {old_csv, old_sidecar}
    assert "Recovery files retained" in window._status_bar.currentMessage()
    assert not sidecar.exists(), "No old calibration may accompany the new counts"
