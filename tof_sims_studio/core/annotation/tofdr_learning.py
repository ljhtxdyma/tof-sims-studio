"""Metadata access for PHI TOF-DR machine-learning support files.

TOF-DR ships LightGBM-style text models and mass-window metadata used by its
AI-assisted calibration workflow. This module deliberately exposes verified
asset metadata first; model inference is added only after the feature mapping is
validated against TOF-DR exports.
"""
from __future__ import annotations

import ast
import csv
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re

from tof_sims_studio.core.annotation.tofdr_paths import locate_tofdr_asset


@dataclass(frozen=True)
class MassFeatureWindow:
    index: int
    low_mass: float
    high_mass: float


@dataclass(frozen=True)
class TofDrModelInfo:
    name: str
    objective: str
    max_feature_index: int
    feature_count: int
    tree_count: int
    used_feature_indices: tuple[int, ...]


def learning_asset_summary() -> dict[str, object]:
    """Return a compact, serializable summary of TOF-DR ML assets."""
    windows = load_mass_feature_windows()
    models = load_model_inventory()
    feature_counts = sorted({model.feature_count for model in models})
    return {
        "available": bool(windows and models),
        "status": "metadata_verified_feature_mapping_pending" if windows and models else "missing",
        "mass_window_count": len(windows),
        "model_count": len(models),
        "model_feature_counts": feature_counts,
        "model_tree_counts": sorted({model.tree_count for model in models}),
        "model_names": [model.name for model in models],
        "notes": [
            "TOF-DR model files are LightGBM-style binary classifiers.",
            "The 46 model features do not map one-to-one to the 717 mass windows; feature mapping must be validated before inference.",
        ],
    }


@lru_cache(maxsize=1)
def load_mass_feature_windows() -> tuple[MassFeatureWindow, ...]:
    path = _support_file("ML_NPZ_Ranges.csv")
    if path is None:
        return ()
    windows: list[MassFeatureWindow] = []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                try:
                    index = int(row.get("") or row.get("index") or len(windows))
                    low_mass, high_mass = ast.literal_eval(row["ranges"])
                except (KeyError, SyntaxError, ValueError, TypeError):
                    continue
                windows.append(
                    MassFeatureWindow(
                        index=index,
                        low_mass=float(low_mass),
                        high_mass=float(high_mass),
                    )
                )
    except OSError:
        return ()
    return tuple(windows)


@lru_cache(maxsize=1)
def load_model_inventory() -> tuple[TofDrModelInfo, ...]:
    support_dir = _support_dir()
    if support_dir is None:
        return ()
    models: list[TofDrModelInfo] = []
    for path in sorted(support_dir.glob("model#*.txt")):
        info = _read_model_info(path)
        if info is not None:
            models.append(info)
    return tuple(models)


def _read_model_info(path: Path) -> TofDrModelInfo | None:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None

    objective = _match_line(text, "objective") or ""
    max_feature_index_text = _match_line(text, "max_feature_idx")
    feature_names = (_match_line(text, "feature_names") or "").split()
    if max_feature_index_text is None:
        return None
    try:
        max_feature_index = int(max_feature_index_text)
    except ValueError:
        return None

    used_features = tuple(
        sorted(
            {
                int(feature_index)
                for chunk in re.findall(r"split_feature=([0-9 ]+)", text)
                for feature_index in chunk.split()
            }
        )
    )
    return TofDrModelInfo(
        name=path.name,
        objective=objective,
        max_feature_index=max_feature_index,
        feature_count=len(feature_names) or max_feature_index + 1,
        tree_count=len(re.findall(r"^Tree=", text, flags=re.MULTILINE)),
        used_feature_indices=used_features,
    )


def _match_line(text: str, key: str) -> str | None:
    match = re.search(rf"^{re.escape(key)}=(.*)$", text, flags=re.MULTILINE)
    return match.group(1).strip() if match else None


def _support_file(name: str) -> Path | None:
    support_dir = _support_dir()
    if support_dir is None:
        return None
    path = support_dir / name
    return path if path.exists() else None


def _support_dir() -> Path | None:
    location = locate_tofdr_asset(
        "Learning",
        "SupportFiles",
        packaged_parts=("learning",),
        kind="directory",
    )
    return location.path if location is not None else None
