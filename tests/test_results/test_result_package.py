import json
from datetime import date, datetime
import os
import subprocess
from pathlib import Path
import numpy as np

import pytest

from tof_sims_studio import APP_AUTHOR, APP_COPYRIGHT, __version__
from tof_sims_studio.results import (
    PackageStatus,
    Provenance,
    ResultPackage,
    ResultPackageWriter,
)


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


def test_result_package_writer_creates_expected_tree(tmp_path):
    package = ResultPackage.create(
        root=tmp_path / "analysis_009",
        project_name="009_TOF_Pos_Sample_led-Sapphire",
        input_files=[Path("Examples/009_TOF_Pos_Sample_led-Sapphire.raw")],
        data_type="spectrum",
        pipeline_version="auto_default_v1",
    )
    writer = ResultPackageWriter(package)
    writer.initialize()

    for rel in [
        "qc",
        "figures/overview",
        "figures/ion_images",
        "figures/depth",
        "figures/pca",
        "figures/clustering",
        "figures/mcr",
        "tables",
        "datasets/summary_arrays",
        "cache",
        "logs/plugin_logs",
    ]:
        assert (package.root / rel).is_dir()


def test_result_package_writer_writes_json_files(tmp_path):
    package = ResultPackage.create(
        root=tmp_path / "analysis_009",
        project_name="009",
        input_files=[Path("Examples/009.raw")],
        data_type="spectrum",
        pipeline_version="auto_default_v1",
    )
    writer = ResultPackageWriter(package)
    writer.initialize()
    writer.write_parameters({"mass_binning": {"n_bins": 500}})
    writer.write_provenance(Provenance(parser="phi_raw_v1"))
    writer.write_warnings([{"level": "warning", "message": "example"}])
    writer.write_manifest(status=PackageStatus.COMPLETED_WITH_WARNINGS)

    manifest = json.loads((package.root / "manifest.json").read_text(encoding="utf-8"))
    assert isinstance(manifest["created_at"], str) and manifest["created_at"]
    assert manifest["project_name"] == "009"
    assert manifest["input_files"] == [str(Path("Examples/009.raw"))]
    assert manifest["status"] == "completed_with_warnings"
    assert manifest["data_type"] == "spectrum"
    assert manifest["software_version"] == __version__
    assert manifest["software_author"] == APP_AUTHOR
    assert manifest["copyright"] == APP_COPYRIGHT
    assert manifest["pipeline_version"] == "auto_default_v1"
    assert manifest["report"] == "report.html"

    params = json.loads((package.root / "parameters.json").read_text(encoding="utf-8"))
    assert params["mass_binning"]["n_bins"] == 500

    provenance = json.loads((package.root / "provenance.json").read_text(encoding="utf-8"))
    assert provenance["parser"] == "phi_raw_v1"
    assert provenance["input_file_hash"] is None
    assert provenance["kernels"] == {}
    assert provenance["plugins"] == []
    assert provenance["runtime"] == {}

    warnings = json.loads((package.root / "warnings.json").read_text(encoding="utf-8"))
    assert warnings == [{"level": "warning", "message": "example"}]


def test_result_package_create_allows_explicit_empty_software_version(tmp_path):
    package = ResultPackage.create(
        root=tmp_path / "analysis_empty_version",
        project_name="009",
        input_files=[Path("Examples/009.raw")],
        data_type="spectrum",
        pipeline_version="auto_default_v1",
        software_version="",
    )
    writer = ResultPackageWriter(package)
    writer.initialize()
    writer.write_manifest(status=PackageStatus.COMPLETED)

    manifest = json.loads((package.root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["software_version"] == ""


def test_result_package_writer_rejects_invalid_json_paths(tmp_path):
    package = ResultPackage.create(
        root=tmp_path / "analysis_009",
        project_name="009",
        input_files=[Path("Examples/009.raw")],
        data_type="spectrum",
        pipeline_version="auto_default_v1",
    )
    writer = ResultPackageWriter(package)
    writer.initialize()

    invalid_relative_paths = [
        "../escaped.json",
        str((tmp_path / "absolute_result_package_writer_probe.json").resolve()),
        "/temp/result_package_writer_probe.json",
        r"\\temp\\result_package_writer_probe.json",
        r"C:temp\\result_package_writer_probe.json",
        "NUL",
        "NUL.json",
        "manifest.json:ads",
        "COM1.txt",
        "nested/AUX",
    ]
    pre_write_exists = [
        (pkg_path, (package.root / pkg_path).exists())
        for pkg_path in invalid_relative_paths
    ]
    filesystem_like_paths = {
        "../escaped.json",
        str((tmp_path / "absolute_result_package_writer_probe.json").resolve()),
        "/temp/result_package_writer_probe.json",
        r"\\temp\\result_package_writer_probe.json",
        r"C:temp\\result_package_writer_probe.json",
    }
    windows_special_paths = {"NUL", "NUL.json", "manifest.json:ads", "COM1.txt", "nested/AUX"}

    for relative_path in invalid_relative_paths:
        with pytest.raises(ValueError, match="relative_path must be a relative path within package root"):
            writer.write_json(relative_path, {"value": 1})
        if relative_path in windows_special_paths:
            continue
        expected_path = package.root / relative_path
        if relative_path in filesystem_like_paths or expected_path.is_absolute():
            assert not expected_path.exists()

    for pkg_path, had_entry in pre_write_exists:
        if pkg_path in windows_special_paths:
            continue
        expected_path = package.root / pkg_path
        if expected_path.exists() and pkg_path in filesystem_like_paths:
            assert had_entry


def test_result_package_writer_normalizes_json_values(tmp_path):
    package = ResultPackage.create(
        root=tmp_path / "analysis_009",
        project_name="009",
        input_files=[Path("Examples/009.raw")],
        data_type="spectrum",
        pipeline_version="auto_default_v1",
    )
    writer = ResultPackageWriter(package)
    writer.initialize()

    parameters = {
        "path": Path("cache/some_file.txt"),
        "timestamp": datetime(2020, 1, 2, 3, 4, 5),
        "status": PackageStatus.COMPLETED,
        "date": date(2026, 6, 12),
    }
    writer.write_parameters(parameters)

    data = json.loads((package.root / "parameters.json").read_text(encoding="utf-8"))
    assert data["path"] == str(Path("cache/some_file.txt"))
    assert data["timestamp"] == "2020-01-02T03:04:05"
    assert data["date"] == "2026-06-12"
    assert data["status"] == PackageStatus.COMPLETED.value
    parameters["np_scalar"] = np.int64(7)
    writer.write_parameters(parameters)
    data = json.loads((package.root / "parameters.json").read_text(encoding="utf-8"))
    assert data["np_scalar"] == 7


def test_result_package_writer_rejects_directory_symlink_escape(tmp_path):
    package = ResultPackage.create(
        root=tmp_path / "pkg",
        project_name="009",
        input_files=[Path("Examples/009.raw")],
        data_type="spectrum",
        pipeline_version="auto_default_v1",
    )
    writer = ResultPackageWriter(package)
    writer.initialize()

    outside = tmp_path / "outside"
    outside.mkdir()
    escape_link = package.root / "escape"
    if not _create_directory_link(escape_link, outside):
        pytest.skip("Symlink creation unavailable")

    with pytest.raises(ValueError, match="relative_path must be a relative path within package root"):
        writer.write_json("escape/payload.json", {"ok": True})
    assert not (outside / "payload.json").exists()


def test_result_package_initialize_rejects_directory_link_escape(tmp_path):
    package = ResultPackage.create(
        root=tmp_path / "pkg_init_escape",
        project_name="009",
        input_files=[Path("Examples/009.raw")],
        data_type="spectrum",
        pipeline_version="auto_default_v1",
    )
    package.root.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside_initialize"
    outside.mkdir()
    escape_link = package.root / "figures"
    if not _create_directory_link(escape_link, outside):
        pytest.skip("Symlink creation unavailable")

    writer = ResultPackageWriter(package)
    with pytest.raises(ValueError, match="relative_path must be a relative path within package root"):
        writer.initialize()

    assert not (outside / "overview").exists()


def test_result_package_writer_rejects_nested_directory_symlink_escape(tmp_path):
    package = ResultPackage.create(
        root=tmp_path / "pkg_nested",
        project_name="009",
        input_files=[Path("Examples/009.raw")],
        data_type="spectrum",
        pipeline_version="auto_default_v1",
    )
    writer = ResultPackageWriter(package)
    writer.initialize()

    outside = tmp_path / "outside_nested"
    outside.mkdir()
    escape_link = package.root / "escape"
    if not _create_directory_link(escape_link, outside):
        pytest.skip("Symlink creation unavailable")

    with pytest.raises(ValueError, match="relative_path must be a relative path within package root"):
        writer.write_json("escape/newdir/payload.json", {"ok": True})

    assert not (outside / "newdir").exists()
    assert not (outside / "newdir" / "payload.json").exists()


def test_result_package_writer_rejects_existing_file_symlink_escape(tmp_path):
    package = ResultPackage.create(
        root=tmp_path / "pkg_symlink_file",
        project_name="009",
        input_files=[Path("Examples/009.raw")],
        data_type="spectrum",
        pipeline_version="auto_default_v1",
    )
    writer = ResultPackageWriter(package)
    writer.initialize()

    outside = tmp_path / "outside_file"
    outside.mkdir()
    escaped_target = outside / "payload.json"
    escaped_payload = package.root / "payload.json"
    try:
        escaped_payload.symlink_to(escaped_target)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation unavailable")

    with pytest.raises(ValueError, match="relative_path must be a relative path within package root"):
        writer.write_json("payload.json", {"ok": True})
    assert not escaped_target.exists()

def test_result_package_writer_rejects_root_directory_link(tmp_path):
    package = ResultPackage.create(
        root=tmp_path / "pkg_root_link",
        project_name="009",
        input_files=[Path("Examples/009.raw")],
        data_type="spectrum",
        pipeline_version="auto_default_v1",
    )

    outside_root = tmp_path / "outside_root"
    outside_root.mkdir()
    if not _create_directory_link(package.root, outside_root):
        pytest.skip("Symlink creation unavailable")

    writer = ResultPackageWriter(package)
    with pytest.raises(ValueError, match="relative_path must be a relative path within package root"):
        writer.initialize()

    assert not (outside_root / "manifest.json").exists()
    assert not (outside_root / "qc").exists()


def test_result_package_writer_rejects_dangling_root_directory_link(tmp_path):
    package = ResultPackage.create(
        root=tmp_path / "pkg_root_dangling_link",
        project_name="009",
        input_files=[Path("Examples/009.raw")],
        data_type="spectrum",
        pipeline_version="auto_default_v1",
    )

    dangling_target = tmp_path / "outside_root_missing"
    if dangling_target.exists():
        pytest.skip("Symlink target unexpectedly exists")
    if not _create_directory_link(package.root, dangling_target):
        pytest.skip("Symlink creation unavailable")

    writer = ResultPackageWriter(package)
    with pytest.raises(ValueError, match="relative_path must be a relative path within package root"):
        writer.initialize()

    assert not package.root.exists()
