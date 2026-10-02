"""Spatial co-location evidence for peak annotation.

Isotope satellites of one element must image identically: a detected 13C /
34S / 37Cl satellite peak that co-localises with its monoisotopic partner is
genuine, physically-grounded support for an assignment (the spatial analogue
of isotope-pattern spectral evidence). This module computes per-peak spatial
profiles from a spectra cube and their correlation; scoring consumes them via
``core.annotation.formula``.
"""
from __future__ import annotations

from typing import Sequence

import numpy as np


def peak_spatial_profiles(
    cube: np.ndarray,
    mass_axis: np.ndarray,
    peak_masses: Sequence[float],
    tolerance_da: float,
    *,
    cycle: int = 0,
) -> list[np.ndarray]:
    """Return one flattened, mean-centred spatial vector per peak mass.

    Each profile sums the cube bins within ``tolerance_da`` of the peak mass
    for the selected cycle. Masses outside the axis produce a zero vector, so
    downstream correlation degrades to 0 (no evidence), never an error.
    """
    axis = np.asarray(mass_axis, dtype=np.float64)
    volume = np.asarray(cube[cycle], dtype=np.float64)
    height, width, _bins = volume.shape
    profiles: list[np.ndarray] = []
    for mass in peak_masses:
        mask = np.abs(axis - float(mass)) <= tolerance_da
        if not bool(mask.any()):
            profiles.append(np.zeros(height * width, dtype=np.float64))
            continue
        image = volume[:, :, mask].sum(axis=-1)
        vector = image.reshape(-1).astype(np.float64)
        vector -= vector.mean()
        profiles.append(vector)
    return profiles


def peak_depth_profiles(
    cube: np.ndarray,
    mass_axis: np.ndarray,
    peak_masses: Sequence[float],
    tolerance_da: float,
) -> list[np.ndarray]:
    """Return one mean-centred depth curve per peak mass.

    Each curve sums the cube over (H, W) for every cycle within
    ``tolerance_da`` of the peak mass. Depth-profile datasets (n_cycles > 1)
    use these for isotope co-location exactly like image datasets use
    :func:`peak_spatial_profiles`: an isotope satellite must track the same
    depth evolution as its monoisotopic partner.
    """
    axis = np.asarray(mass_axis, dtype=np.float64)
    volume = np.asarray(cube, dtype=np.float64)
    n_cycles = volume.shape[0]
    profiles: list[np.ndarray] = []
    for mass in peak_masses:
        mask = np.abs(axis - float(mass)) <= tolerance_da
        if not bool(mask.any()):
            profiles.append(np.zeros(n_cycles, dtype=np.float64))
            continue
        curve = volume[:, :, :, mask].sum(axis=(1, 2, 3)).astype(np.float64)
        curve -= curve.mean()
        profiles.append(curve)
    return profiles


def spatial_correlation(a: np.ndarray, b: np.ndarray) -> float:
    """Pearson correlation of two mean-centred profiles, clipped to [0, 1].

    Zero-variance inputs carry no spatial information and score 0 (no
    evidence), never a penalty. Anti-correlation is clipped to 0: it is not
    support, but sparse noisy images must not demote a candidate either.
    """
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    if a.shape != b.shape or a.size == 0:
        return 0.0
    denom = float(np.sqrt(float(np.dot(a, a)) * float(np.dot(b, b))))
    if denom <= 0.0:
        return 0.0
    return float(min(max(float(np.dot(a, b)) / denom, 0.0), 1.0))
