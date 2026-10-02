"""Filesystem writer for analysis result packages."""
from __future__ import annotations

from datetime import date, datetime
import json
from enum import Enum
from pathlib import Path, PureWindowsPath, PurePosixPath
from typing import Any

from tof_sims_studio.results.models import PackageStatus, Provenance, ResultPackage


class ResultPackageWriter:
    """Creates and writes the standard analysis result package structure."""

    DIRECTORIES = [
        "qc",
        "figures/overview",
        "figures/ion_images",
        "figures/depth",
        "figures/pca",
        "figures/clustering",
        "figures/mcr",
        "tables",
        "metadata",
        "datasets/summary_arrays",
        "cache",
        "logs/plugin_logs",
    ]

    def __init__(self, package: ResultPackage):
        self.package = package

    def initialize(self) -> None:
        _ensure_package_root_is_real(self.package.root)
        self.package.root.mkdir(parents=True, exist_ok=True)
        for rel in self.DIRECTORIES:
            dir_path = self.package.root / _safe_relative_path(rel)
            _ensure_parent_dirs_inside_root(dir_path, self.package.root)
            if dir_path.exists():
                _ensure_inside_root(dir_path, self.package.root)
                if not dir_path.is_dir():
                    raise ValueError("relative_path must be a relative path within package root")
            else:
                dir_path.mkdir()

    def write_manifest(self, status: PackageStatus) -> Path:
        return self.write_json("manifest.json", self.package.manifest_dict(status))

    def write_parameters(self, parameters: dict[str, Any]) -> Path:
        return self.write_json("parameters.json", parameters)

    def write_provenance(self, provenance: Provenance) -> Path:
        return self.write_json("provenance.json", provenance.to_dict())

    def write_warnings(self, warnings: list[dict[str, Any]]) -> Path:
        return self.write_json("warnings.json", warnings)

    def write_json(self, relative_path: str, data: Any) -> Path:
        _ensure_package_root_is_real(self.package.root)
        path = self.package.root / _safe_relative_path(relative_path)
        _ensure_parent_dirs_inside_root(path, self.package.root)
        _ensure_inside_root(path, self.package.root)
        path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False, default=_normalize_json_value),
            encoding="utf-8",
        )
        return path


def _normalize_json_value(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    try:
        import numpy as np
    except Exception:
        raise TypeError(f"Object of type {type(value)} is not JSON serializable")
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"Object of type {type(value)} is not JSON serializable")


def _safe_relative_path(relative_path: str) -> Path:
    if relative_path == "":
        raise ValueError("relative_path must be a relative path within package root")

    raw_posix_path = PurePosixPath(relative_path)
    raw_windows_path = PureWindowsPath(relative_path)
    if (
        raw_posix_path.is_absolute()
        or raw_windows_path.is_absolute()
        or raw_posix_path.anchor
        or raw_windows_path.anchor
        or raw_windows_path.drive
        or any(part == ".." for part in raw_posix_path.parts)
        or any(part == ".." for part in raw_windows_path.parts)
    ):
        raise ValueError("relative_path must be a relative path within package root")

    if _contains_windows_reserved_name(raw_windows_path.parts) or _contains_windows_ads(raw_windows_path):
        raise ValueError("relative_path must be a relative path within package root")

    if not raw_posix_path.parts:
        raise ValueError("relative_path must be a relative path within package root")

    return Path(relative_path)

def _contains_windows_reserved_name(parts: tuple[str, ...]) -> bool:
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }

    for part in parts:
        cleaned = part.rstrip(" .")
        if not cleaned:
            continue
        base = cleaned.split(":", 1)[0].split(".", 1)[0]
        if base.upper() in reserved:
            return True

    return False

def _contains_windows_ads(path: PureWindowsPath) -> bool:
    drive = path.drive
    for part in path.parts:
        if part == drive:
            continue
        if ":" in part:
            return True

    return False

def _ensure_package_root_is_real(package_root: Path) -> None:
    is_root_symlink = package_root.is_symlink()
    try:
        is_root_junction = getattr(package_root, "is_junction", lambda: False)()
    except OSError:
        is_root_junction = False

    if is_root_symlink or is_root_junction:
        raise ValueError("relative_path must be a relative path within package root")


def _ensure_inside_root(target: Path, package_root: Path) -> None:
    _ensure_package_root_is_real(package_root)
    resolved_root = package_root.resolve()
    if target.parent.exists():
        resolved_parent = target.parent.resolve()
        try:
            resolved_parent.relative_to(resolved_root)
        except ValueError as exc:
            raise ValueError("relative_path must be a relative path within package root") from exc

    if target.exists() or target.is_symlink():
        resolved_target = target.resolve()
        try:
            resolved_target.relative_to(resolved_root)
        except ValueError as exc:
            raise ValueError("relative_path must be a relative path within package root") from exc


def _ensure_parent_dirs_inside_root(target: Path, package_root: Path) -> None:
    _ensure_package_root_is_real(package_root)
    resolved_root = package_root.resolve()
    if not package_root.exists():
        package_root.mkdir(parents=True, exist_ok=True)

    relative_parent = target.parent.relative_to(package_root)
    current = package_root

    for part in relative_parent.parts:
        current = current / part
        if current.exists():
            if not current.is_dir():
                raise ValueError("relative_path must be a relative path within package root")
            try:
                resolved_current = current.resolve()
            except FileNotFoundError as exc:
                raise ValueError("relative_path must be a relative path within package root") from exc
            try:
                resolved_current.relative_to(resolved_root)
            except ValueError as exc:
                raise ValueError("relative_path must be a relative path within package root") from exc
        else:
            if not current.parent.exists():
                raise ValueError("relative_path must be a relative path within package root")
            current.mkdir()
