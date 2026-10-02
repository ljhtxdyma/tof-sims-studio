"""Normalization operations for TOF-SIMS datasets."""
from __future__ import annotations

import copy

import numpy as np

from tof_sims_studio.core.data_model import SpectrumDataset


def normalize_tic(dataset: SpectrumDataset) -> SpectrumDataset:
    """Normalize each pixel by its Total Ion Count.

    Each pixel's spectrum is divided by its sum, so the TIC of each
    pixel becomes 1.0. Pixels with zero TIC remain zero.

    Returns a new dataset with float64 spectra cube.
    """
    if dataset.spectra_cube is None:
        raise ValueError("Dataset has no spectra data")

    # float32 sufficient for normalized spectra (values 0-1),
    # downstream analysis converts to float64 for computation
    new_cube = dataset.spectra_cube.astype(np.float32)

    for cycle in range(new_cube.shape[0]):
        tic = new_cube[cycle].sum(axis=-1, keepdims=True)
        tic = np.where(tic == 0, 1.0, tic)
        new_cube[cycle] = new_cube[cycle] / tic

    return SpectrumDataset(
        metadata=copy.copy(dataset.metadata),
        mass_axis=dataset.mass_axis,
        spectra_cube=new_cube,
        raw_event_compatible=False,
    )


def normalize_roi(
    dataset: SpectrumDataset, *, roi_mask: np.ndarray
) -> SpectrumDataset:
    """Normalize each pixel by the total counts in an ROI region.

    Each pixel's spectrum is divided by the sum of all spectra within
    the ROI mask.

    Returns a new dataset with float32 spectra cube.
    """
    if dataset.spectra_cube is None:
        raise ValueError("Dataset has no spectra data")

    new_cube = dataset.spectra_cube.astype(np.float32)

    for cycle in range(new_cube.shape[0]):
        roi_total = new_cube[cycle][roi_mask, :].sum()
        if roi_total != 0:
            new_cube[cycle] /= roi_total

    return SpectrumDataset(
        metadata=copy.copy(dataset.metadata),
        mass_axis=dataset.mass_axis,
        spectra_cube=new_cube,
        raw_event_compatible=False,
    )
