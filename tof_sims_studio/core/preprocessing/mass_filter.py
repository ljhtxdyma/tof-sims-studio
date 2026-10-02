"""Mass range filtering for TOF-SIMS datasets."""
from __future__ import annotations

import copy

import numpy as np

from tof_sims_studio.core.data_model import SpectrumDataset


def filter_mass_range(
    dataset: SpectrumDataset, *, low: float, high: float
) -> SpectrumDataset:
    """Keep only mass bins within [low, high]."""
    if dataset.mass_axis is None or dataset.spectra_cube is None:
        raise ValueError("Dataset has no spectra data")

    mask = (dataset.mass_axis >= low) & (dataset.mass_axis <= high)
    new_mass_axis = dataset.mass_axis[mask]
    new_cube = dataset.spectra_cube[:, :, :, mask].copy()

    return SpectrumDataset(
        metadata=copy.copy(dataset.metadata),
        mass_axis=new_mass_axis,
        spectra_cube=new_cube,
        raw_event_compatible=False,
    )


def filter_mass_windows(
    dataset: SpectrumDataset,
    *,
    windows: list[tuple[float, float]],
) -> SpectrumDataset:
    """Keep only mass bins within specified windows."""
    if dataset.mass_axis is None or dataset.spectra_cube is None:
        raise ValueError("Dataset has no spectra data")

    mask = np.zeros(len(dataset.mass_axis), dtype=bool)
    for low, high in windows:
        mask |= (dataset.mass_axis >= low) & (dataset.mass_axis <= high)

    new_mass_axis = dataset.mass_axis[mask]
    new_cube = dataset.spectra_cube[:, :, :, mask].copy()

    return SpectrumDataset(
        metadata=copy.copy(dataset.metadata),
        mass_axis=new_mass_axis,
        spectra_cube=new_cube,
        raw_event_compatible=False,
    )
