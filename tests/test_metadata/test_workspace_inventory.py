from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import stat

import pytest


SPEC = importlib.util.spec_from_file_location(
    "workspace_inventory", Path(__file__).resolve().parents[2] / "scripts/workspace_inventory.py")
inventory_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(inventory_module)


@pytest.mark.parametrize("name", [".gitattributes", ".editorconfig"])
def test_git_and_editor_policy_files_are_maintained_governance(name):
    assert inventory_module.category_for(Path(name)) == "governance"


def test_complete_metadata_inventory_preserves_protected_files(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    content = {
        "tof_sims_studio/core/example.py": b"print('source')\n",
        "Examples/sample.raw": b"do not open or modify",
        "reference/Database/private.bin": b"vendor data",
        ".venv/Lib/example.py": b"dependency",
        ".git/objects/abc": b"git object",
        ".validation/old/report.json": b"{}",
        "tof_sims_studio/__pycache__/example.pyc": b"cache",
        ".env": b"secret should not be opened",
    }
    for relative, data in content.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (root / "empty").mkdir()
    hashed = []
    original_digest = inventory_module.file_digest

    def tracked_digest(path):
        hashed.append(path.relative_to(root).as_posix())
        return original_digest(path)

    monkeypatch.setattr(inventory_module, "file_digest", tracked_digest)
    output = root / ".validation" / "new_inventory"
    summary = inventory_module.write_inventory(root, output, hash_owned=True)
    assert summary["complete"]
    assert summary["totals"]["file"] == len(content)
    assert summary["totals"]["bytes"] == sum(map(len, content.values()))
    assert hashed == ["tof_sims_studio/core/example.py"]
    with (output / "files.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = {row["path"]: row for row in csv.DictReader(stream)}
    assert set(content) <= rows.keys()
    assert rows["empty"]["kind"] == "directory"
    assert rows[".env"]["category"] == "unclassified"
    assert not any(name.startswith(".validation/new_inventory") for name in rows)
    assert json.loads((output / "summary.json").read_text(encoding="utf-8")) == summary
    for relative, data in content.items():
        assert (root / relative).read_bytes() == data
    with pytest.raises(FileExistsError):
        inventory_module.write_inventory(root, output)


def test_reparse_points_include_windows_junctions():
    assert inventory_module.is_reparse(SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400))
    assert inventory_module.is_reparse(SimpleNamespace(st_mode=stat.S_IFLNK))
    assert not inventory_module.is_reparse(SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0))


def test_scan_errors_are_reported_not_silently_omitted(tmp_path, monkeypatch):
    denied = tmp_path / "denied"
    denied.mkdir()
    original = inventory_module.os.scandir

    def controlled_scan(path):
        if path == denied:
            raise PermissionError("test denied")
        return original(path)

    monkeypatch.setattr(inventory_module.os, "scandir", controlled_scan)
    summary = inventory_module.write_inventory(tmp_path, tmp_path / "report")
    assert not summary["complete"]
    assert summary["totals"]["errors"] == 1
    assert summary["totals"]["scan_error"] == 1


def test_directory_link_is_not_traversed(tmp_path, monkeypatch):
    directory = tmp_path / "junction"
    directory.mkdir()
    (directory / "outside.txt").write_text("must not enumerate", encoding="utf-8")
    # Windows DirEntry.stat can expose st_ino=0; emulate the reparse attribute,
    # not an inode comparison, so this guard also runs without symlink privilege.
    monkeypatch.setattr(inventory_module, "is_reparse", lambda info: True)
    rows = list(inventory_module.inventory(tmp_path))
    assert [row["path"] for row in rows] == ["junction"]
    assert rows[0]["kind"] == "link_not_followed"
