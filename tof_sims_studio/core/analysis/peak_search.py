"""Peak detection for TOF-SIMS mass spectra."""
from __future__ import annotations

import numpy as np
from scipy.signal import find_peaks as scipy_find_peaks
from scipy.signal import peak_widths

from tof_sims_studio.core.data_model import SpectrumDataset


def find_peaks_in_spectrum(
    mass_axis: np.ndarray,
    spectrum: np.ndarray,
    min_height: float = 50.0,
    min_distance: int = 10,
    min_prominence: float | None = None,
) -> list[dict]:
    """Find peaks in a 1D mass spectrum."""
    mass_axis = np.asarray(mass_axis, dtype=np.float64)
    spectrum = np.asarray(spectrum, dtype=np.float64)
    if mass_axis.shape != spectrum.shape:
        raise ValueError("mass_axis and spectrum must have the same shape")
    if spectrum.size == 0:
        return []

    prominence = min_prominence if min_prominence is not None else min_height * 0.1
    indices, properties = scipy_find_peaks(
        spectrum,
        height=min_height,
        distance=min_distance,
        prominence=prominence,
    )
    if indices.size == 0:
        return []

    widths, _, left_ips, right_ips = peak_widths(spectrum, indices, rel_height=0.5)
    global_baseline, global_noise = _robust_baseline_and_noise(spectrum)
    mass_step = _median_mass_step(mass_axis)

    results = []
    for peak_number, idx in enumerate(indices):
        left_idx = max(0, int(np.floor(left_ips[peak_number])))
        right_idx = min(spectrum.size - 1, int(np.ceil(right_ips[peak_number])))
        local_left = max(0, left_idx - max(3, min_distance))
        local_right = min(spectrum.size - 1, right_idx + max(3, min_distance))
        local_baseline, local_noise = _robust_baseline_and_noise(
            spectrum[local_left : local_right + 1]
        )
        baseline = local_baseline if np.isfinite(local_baseline) else global_baseline
        noise = local_noise if local_noise > 0 else global_noise
        area = _integrate_peak_area(spectrum, left_idx, right_idx, baseline)
        centroid_mass = _centroid_mass(mass_axis, spectrum, left_idx, right_idx, baseline)
        intensity = float(spectrum[idx])
        snr = (intensity - baseline) / noise if noise > 0 else float("inf")
        results.append({
            "mass": float(mass_axis[idx]),
            "apex_mass": float(mass_axis[idx]),
            "centroid_mass": float(centroid_mass),
            "intensity": intensity,
            "index": int(idx),
            "prominence": float(properties["prominences"][peak_number]),
            "area": float(area),
            "fwhm": float(widths[peak_number] * mass_step),
            "snr": float(snr),
            "baseline": float(baseline),
            "noise": float(noise),
            "left_index": int(left_idx),
            "right_index": int(right_idx),
        })
    return results


def find_peaks(
    dataset: SpectrumDataset,
    cycle: int = 0,
    min_height_fraction: float = 0.005,
    min_distance: int = 10,
) -> list[dict]:
    """Find peaks in the total spectrum of a dataset."""
    if dataset.spectra_cube is None or dataset.mass_axis is None:
        raise ValueError("Dataset has no spectra data")

    total_spectrum = dataset.spectra_cube[cycle].sum(axis=(0, 1))
    max_intensity = total_spectrum.max()
    min_height = max_intensity * min_height_fraction

    return find_peaks_in_spectrum(
        dataset.mass_axis,
        total_spectrum,
        min_height=float(min_height),
        min_distance=min_distance,
    )


def _robust_baseline_and_noise(values: np.ndarray) -> tuple[float, float]:
    values = np.asarray(values, dtype=np.float64)
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return 0.0, 1.0

    baseline = float(np.median(finite))
    mad = float(np.median(np.abs(finite - baseline)))
    noise = 1.4826 * mad
    if noise <= 0:
        mean_level = float(np.mean(finite))
        noise = max(mean_level, 1.0) ** 0.5
    return baseline, float(noise)


def _median_mass_step(mass_axis: np.ndarray) -> float:
    if mass_axis.size < 2:
        return 0.0
    steps = np.diff(mass_axis)
    finite_steps = np.abs(steps[np.isfinite(steps)])
    if finite_steps.size == 0:
        return 0.0
    return float(np.median(finite_steps))


def _integrate_peak_area(
    spectrum: np.ndarray,
    left_idx: int,
    right_idx: int,
    baseline: float,
) -> float:
    """Integrated ion counts under a peak, baseline-subtracted.

    Counts, not counts*Da. Each spectrum sample already *is* a bin's ion count, so
    summing recovers the ions in the window; ``np.trapezoid`` treated the samples
    as a density and returned counts*Da, which is 1/bin-width times smaller -- 1000x
    on a 0.001 Da grid. Both conventions shipped under the same ``area`` name (the
    other producer, ``core.analysis.peak_detection``, always summed), so the same
    peak reported two numbers depending on which path produced it.
    """
    if right_idx <= left_idx:
        return max(float(spectrum[left_idx] - baseline), 0.0)
    y = np.clip(spectrum[left_idx : right_idx + 1] - baseline, 0.0, None)
    return float(y.sum())


def _centroid_mass(
    mass_axis: np.ndarray,
    spectrum: np.ndarray,
    left_idx: int,
    right_idx: int,
    baseline: float,
) -> float:
    y = np.clip(spectrum[left_idx : right_idx + 1] - baseline, 0.0, None)
    x = mass_axis[left_idx : right_idx + 1]
    total = float(y.sum())
    if total <= 0:
        peak_idx = left_idx + int(np.argmax(spectrum[left_idx : right_idx + 1]))
        return float(mass_axis[peak_idx])
    return float(np.dot(x, y) / total)
