"""Filesystem browsing survives entry races while retaining usable entries."""
from __future__ import annotations

import errno
import stat
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.server.app import create_app


@pytest.fixture
def client():
    with TestClient(create_app()) as test_client:
        yield test_client


def test_listing_preserves_fields_sorting_and_uses_one_stat_per_entry(
    client, tmp_path, monkeypatch,
):
    for name in ["ZDir", "aDir", ".hidden-dir"]:
        (tmp_path / name).mkdir()
    for name in ["A.RAW", "c.imzML", ".hidden.raw", "b.txt", "sample.ibd"]:
        (tmp_path / name).write_bytes(b"abc")
    calls = Counter()
    original_stat = Path.stat

    def tracked_stat(path, *args, **kwargs):
        if path.parent == tmp_path:
            calls[path.name] += 1
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", tracked_stat)
    response = client.get("/api/fs", params={"path": str(tmp_path)})
    assert response.status_code == 200
    payload = response.json()
    assert payload["path"] == str(tmp_path)
    assert payload["parent"] == str(tmp_path.parent)
    assert payload["dirs"] == [
        {"name": name, "path": str(tmp_path / name)} for name in ["aDir", "ZDir"]
    ]
    assert [entry["name"] for entry in payload["files"]] == [
        ".hidden.raw", "A.RAW", "b.txt", "c.imzML", "sample.ibd",
    ]
    for entry in payload["files"]:
        assert entry == {
            "name": entry["name"], "path": str(tmp_path / entry["name"]), "size": 3,
            "supported": Path(entry["name"]).suffix.lower() in {".raw", ".imzml"},
        }
    assert set(calls) == {
        "ZDir", "aDir", ".hidden-dir", "A.RAW", "c.imzML",
        ".hidden.raw", "b.txt", "sample.ibd",
    }
    assert set(calls.values()) == {1}
    assert payload["skipped_count"] == 0
    assert payload["warnings"] == []


@pytest.mark.parametrize("failure,code", [
    ("vanished", "not_found"),
    (PermissionError(errno.EACCES, "Metadata denied"), "permission_denied"),
    (OSError(errno.EIO, "Metadata unavailable"), "metadata_unavailable"),
])
def test_entry_metadata_error_preserves_healthy_entries(
    client, tmp_path, monkeypatch, failure, code,
):
    unavailable = tmp_path / "gone.raw"
    unavailable.write_bytes(b"bad")
    (tmp_path / "healthy.RAW").write_bytes(b"12345")
    (tmp_path / ".hidden.txt").write_bytes(b"12")
    (tmp_path / "healthy-dir").mkdir()
    (tmp_path / ".hidden-dir").mkdir()
    original_stat = Path.stat
    calls = Counter()

    def changed_stat(path, *args, **kwargs):
        if path.parent == tmp_path:
            calls[path.name] += 1
        if path == unavailable:
            if failure == "vanished":
                path.unlink()
            else:
                raise failure
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", changed_stat)
    response = client.get("/api/fs", params={"path": str(tmp_path)})
    assert response.status_code == 200
    payload = response.json()
    assert [entry["name"] for entry in payload["dirs"]] == ["healthy-dir"]
    assert payload["files"] == [
        {"name": ".hidden.txt", "path": str(tmp_path / ".hidden.txt"),
         "size": 2, "supported": False},
        {"name": "healthy.RAW", "path": str(tmp_path / "healthy.RAW"),
         "size": 5, "supported": True},
    ]
    assert payload["skipped_count"] == 1
    assert len(payload["warnings"]) == 1
    warning = payload["warnings"][0]
    assert warning["name"] == unavailable.name
    assert warning["code"] == code
    assert isinstance(warning["message"], str) and warning["message"]
    assert set(calls.values()) == {1}


def test_multiple_entry_failures_have_sorted_warnings(client, tmp_path, monkeypatch):
    (tmp_path / "Z.raw").write_bytes(b"")
    (tmp_path / "a.raw").write_bytes(b"")
    original_stat = Path.stat

    def denied_stat(path, *args, **kwargs):
        if path.parent == tmp_path:
            raise PermissionError(errno.EACCES, "Metadata denied", str(path))
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", denied_stat)
    response = client.get("/api/fs", params={"path": str(tmp_path)})
    assert response.status_code == 200
    payload = response.json()
    assert payload["dirs"] == payload["files"] == []
    assert payload["skipped_count"] == 2
    assert [warning["name"] for warning in payload["warnings"]] == ["a.raw", "Z.raw"]
    assert {warning["code"] for warning in payload["warnings"]} == {"permission_denied"}


def test_non_regular_entries_remain_unlisted(client, tmp_path, monkeypatch):
    special = tmp_path / "special.raw"
    special.touch()
    original_stat = Path.stat

    def special_stat(path, *args, **kwargs):
        if path == special:
            return SimpleNamespace(st_mode=stat.S_IFIFO, st_size=0)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", special_stat)
    response = client.get("/api/fs", params={"path": str(tmp_path)})
    assert response.status_code == 200
    assert response.json()["dirs"] == response.json()["files"] == []
    assert response.json()["skipped_count"] == 0
    assert response.json()["warnings"] == []


@pytest.mark.parametrize("error", [
    PermissionError(errno.EACCES, "Directory denied"),
    OSError(errno.EIO, "Directory unavailable"),
])
def test_directory_enumeration_failure_keeps_403(client, tmp_path, monkeypatch, error):
    original_iterdir = Path.iterdir

    def failed_iterdir(path):
        if path == tmp_path:
            raise error
        return original_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", failed_iterdir)
    response = client.get("/api/fs", params={"path": str(tmp_path)})
    assert response.status_code == 403
    assert response.json() == {"detail": str(error)}


@pytest.mark.parametrize("relative", [".", "child", "./child/..", ".."])
def test_relative_directory_has_absolute_paths_and_real_parent(
    client, tmp_path, monkeypatch, relative,
):
    child = tmp_path / "child"
    child.mkdir()
    target = child if relative == "child" else tmp_path
    (target / "sample.raw").write_bytes(b"x")
    monkeypatch.chdir(child if relative == ".." else tmp_path)
    original_resolve = Path.resolve

    def no_alias_resolution(path, *args, **kwargs):
        if path == Path(relative) or path == target:
            pytest.fail("Browsing must not resolve directory aliases")
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", no_alias_resolution)
    response = client.get("/api/fs", params={"path": relative})
    assert response.status_code == 200
    payload = response.json()
    assert payload["path"] == str(target)
    assert payload["parent"] == str(target.parent)
    assert payload["files"] == [
        {"name": "sample.raw", "path": str(target / "sample.raw"),
         "size": 1, "supported": True},
    ]


def test_root_directory_has_no_parent_without_drive_enumeration(client, tmp_path, monkeypatch):
    root = Path(tmp_path.anchor)
    enumerated = []
    original_iterdir = Path.iterdir

    def empty_root(path):
        if path == root:
            enumerated.append(path)
            return iter(())
        return original_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", empty_root)
    response = client.get("/api/fs", params={"path": str(root)})
    assert response.status_code == 200
    assert enumerated == [root]
    assert response.json() == {
        "path": str(root), "parent": None, "dirs": [], "files": [],
        "skipped_count": 0, "warnings": [],
    }
