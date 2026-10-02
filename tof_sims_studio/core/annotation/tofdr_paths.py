"""Resolve optional PHI TOF-DR knowledge assets without copying vendor data.

Assets are searched independently so that a partial database at a higher
priority does not hide an available asset at a lower priority.  The search
order is intentionally stable:

1. ``TOF_DR_HOME``
2. ``TOFDR_HOME``
3. this repository's ``reference/Database`` directory
4. the conventional Windows ``C:/TOF-DR/Database`` installation
5. packaged ``tof_sims_studio/resources/tofdr`` fallbacks

The environment variables may point either at the TOF-DR installation root or
directly at its ``Database`` directory.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
import os
from pathlib import Path
from typing import Literal


TOFDR_PATH_PRECEDENCE = (
    "TOF_DR_HOME",
    "TOFDR_HOME",
    "repository",
    "windows_install",
    "packaged",
)
_ENVIRONMENT_VARIABLES = ("TOF_DR_HOME", "TOFDR_HOME")
_REPO_DATABASE_DIR = Path(__file__).resolve().parents[3] / "reference" / "Database"
_WINDOWS_DATABASE_DIR = Path("C:/TOF-DR/Database")
_PACKAGED_ROOT_PARTS = ("resources", "tofdr")

AssetKind = Literal["file", "directory"]


@dataclass(frozen=True)
class TofDrAssetLocation:
    """A resolved TOF-DR asset and the source that supplied it."""

    path: Path
    source: str


def tofdr_database_candidates() -> tuple[TofDrAssetLocation, ...]:
    """Return ordered database roots, including roots that may not exist.

    Keeping non-existent candidates makes the ordering inspectable while the
    asset resolver can still fall through to a lower-priority complete source.
    Environment values are part of the cache key, so changing either variable
    is observed without restarting the process.
    """
    environment = tuple((name, os.environ.get(name, "")) for name in _ENVIRONMENT_VARIABLES)
    return _cached_database_candidates(
        environment,
        str(_REPO_DATABASE_DIR),
        str(_WINDOWS_DATABASE_DIR),
    )


def locate_tofdr_asset(
    *database_parts: str,
    packaged_parts: tuple[str, ...] | None = None,
    kind: AssetKind = "file",
) -> TofDrAssetLocation | None:
    """Locate one optional TOF-DR asset according to the shared precedence.

    ``database_parts`` are relative to a TOF-DR ``Database`` directory.
    ``packaged_parts`` are relative to ``resources/tofdr`` and are checked only
    after every external database candidate.  Pass ``None`` when no packaged
    equivalent exists.
    """
    if kind not in {"file", "directory"}:
        raise ValueError(f"Unsupported TOF-DR asset kind: {kind}")
    relative_database_parts = _validated_parts(database_parts)
    relative_packaged_parts = (
        None if packaged_parts is None else _validated_parts(packaged_parts)
    )
    candidates = tuple((location.source, str(location.path)) for location in tofdr_database_candidates())
    return _cached_asset_location(
        relative_database_parts,
        relative_packaged_parts,
        kind,
        candidates,
    )


def clear_tofdr_path_caches() -> None:
    """Clear resolver caches after an installation is added or removed."""
    _cached_database_candidates.cache_clear()
    _cached_asset_location.cache_clear()
    _packaged_asset_path.cache_clear()


@lru_cache(maxsize=32)
def _cached_database_candidates(
    environment: tuple[tuple[str, str], ...],
    repository_database_dir: str,
    windows_database_dir: str,
) -> tuple[TofDrAssetLocation, ...]:
    candidates: list[TofDrAssetLocation] = []
    for variable, value in environment:
        if not value.strip():
            continue
        root = _normalized_path(_strip_matching_quotes(value.strip()))
        database = root if root.name.casefold() == "database" else root / "Database"
        candidates.append(TofDrAssetLocation(database, f"environment:{variable}"))
    candidates.extend(
        (
            TofDrAssetLocation(_normalized_path(repository_database_dir), "repository"),
            TofDrAssetLocation(_normalized_path(windows_database_dir), "windows_install"),
        )
    )

    unique: list[TofDrAssetLocation] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = os.path.normcase(str(candidate.path))
        if key in seen:
            continue
        seen.add(key)
        unique.append(candidate)
    return tuple(unique)


@lru_cache(maxsize=128)
def _cached_asset_location(
    database_parts: tuple[str, ...],
    packaged_parts: tuple[str, ...] | None,
    kind: AssetKind,
    candidates: tuple[tuple[str, str], ...],
) -> TofDrAssetLocation | None:
    for source, database_dir in candidates:
        candidate = Path(database_dir).joinpath(*database_parts)
        if _matches_kind(candidate, kind):
            return TofDrAssetLocation(candidate, source)

    if packaged_parts is None:
        return None
    packaged_path = _packaged_asset_path(packaged_parts)
    if packaged_path is not None and _matches_kind(packaged_path, kind):
        return TofDrAssetLocation(packaged_path, "packaged")
    return None


@lru_cache(maxsize=32)
def _packaged_asset_path(parts: tuple[str, ...]) -> Path | None:
    try:
        resource = resources.files("tof_sims_studio").joinpath(
            *_PACKAGED_ROOT_PARTS,
            *parts,
        )
        return Path(str(resource))
    except (AttributeError, ModuleNotFoundError, OSError, TypeError):
        return None


def _validated_parts(parts: tuple[str, ...]) -> tuple[str, ...]:
    validated: list[str] = []
    for part in parts:
        path = Path(part)
        if not part or path.is_absolute() or ".." in path.parts:
            raise ValueError(f"TOF-DR asset paths must be relative: {part!r}")
        validated.append(part)
    return tuple(validated)


def _matches_kind(path: Path, kind: AssetKind) -> bool:
    try:
        return path.is_file() if kind == "file" else path.is_dir()
    except OSError:
        return False


def _normalized_path(value: str | Path) -> Path:
    return Path(os.path.abspath(os.path.expanduser(str(value))))


def _strip_matching_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1]
    return value
