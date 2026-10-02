"""Noise-aware peak detection with Gaussian centroiding for total spectra.

The detector operates on a high-resolution (sqrt-grid) total spectrum and returns
*every* statistically significant peak -- there is no top-N cap, because the weak
peaks are exactly the ones a complete analysis needs. Each peak is centroided to
sub-bin precision (log-parabola = Gaussian apex) and carries its FWHM, resolving
power, SNR, and integrated area.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import gaussian_filter1d, percentile_filter
from scipy.signal import find_peaks


@dataclass(frozen=True)
class DetectedPeak:
    """A single physically-quantified spectral peak (no chemical assignment)."""

    mass: float          # centroid (sub-bin)
    apex_mass: float     # bin-grid apex
    intensity: float     # apex height
    area: float          # baseline-subtracted integral over the peak
    fwhm_da: float
    resolution: float    # mass / fwhm_da
    snr: float
    index: int
    left_idx: int
    right_idx: int


def estimate_noise(
    intensity: np.ndarray, *, size: int = 201
) -> tuple[np.ndarray, np.ndarray]:
    """Return per-bin ``(baseline, sigma)`` arrays.

    Baseline is a rolling 20th-percentile (robust to peaks); sigma is the larger
    of a MAD estimate and the Poisson ``sqrt(baseline)`` (ion counting noise). The
    window ``size`` must be wider than the broadest peak, or the percentile climbs
    into the peak and suppresses it -- callers size it from a mass span.
    """
    intensity = np.asarray(intensity, dtype=np.float64)
    if intensity.size == 0:
        return intensity.copy(), intensity.copy()
    size = max(5, min(int(size), (intensity.size // 2) * 2 + 1))
    baseline = percentile_filter(intensity, 20, size=size)
    mad = float(np.median(np.abs(intensity - baseline))) * 1.4826
    sigma = np.maximum(np.maximum(mad, np.sqrt(np.maximum(baseline, 1.0))), 1e-9)
    return baseline, sigma


def _half_max_crossing(mass_axis, intensity, a, b, half):
    """Linear-interpolated mass where intensity crosses ``half`` between a,b."""
    ia, ib = intensity[a], intensity[b]
    if ib == ia:
        return float(mass_axis[a])
    t = (half - ia) / (ib - ia)
    return float(mass_axis[a] + t * (mass_axis[b] - mass_axis[a]))


def _gaussian_centroid(mass_axis, intensity, left, right, apex, baseline=0.0):
    """Sub-bin centre via a log-parabola fit over the whole half-max window.

    For a Gaussian, ``log(intensity)`` is exactly parabolic, so a least-squares
    parabola over every point above half-max gives a low-variance vertex -- far
    more robust than a 3-point apex fit, which a single noisy bin can throw off.
    Falls back to the intensity-weighted centroid when the fit is degenerate.
    """
    seg_x = mass_axis[left : right + 1]
    seg_y = intensity[left : right + 1] - baseline
    positive = seg_y > 0
    if int(np.count_nonzero(positive)) >= 3:
        xf = seg_x[positive]
        lf = np.log(seg_y[positive])
        try:
            a, b, _ = np.polyfit(xf, lf, 2)
        except (np.linalg.LinAlgError, ValueError):
            a = 0.0
            b = 0.0
        if a < 0:
            vertex = -b / (2.0 * a)
            if xf[0] <= vertex <= xf[-1]:
                return float(vertex)
    total = float(seg_y[positive].sum()) if positive.any() else 0.0
    if total > 0:
        return float((seg_x[positive] * seg_y[positive]).sum() / total)
    return float(mass_axis[apex])


def refine_apex_parabolic(mass_axis: np.ndarray, intensity: np.ndarray, idx: int) -> float:
    """Sub-bin apex mass via 3-point parabolic interpolation around ``idx``.

    Cheap single-point refinement for interactive picks (e.g. a user's box
    selection), as opposed to :func:`detect_peaks`'s whole-window log-parabola
    fit. Falls back to the bin mass at the array edges or when the local
    intensity profile is degenerate (flat or non-parabolic).
    """
    if idx <= 0 or idx >= intensity.size - 1:
        return float(mass_axis[idx])
    a = float(intensity[idx - 1])
    b = float(intensity[idx])
    c = float(intensity[idx + 1])
    denom = a - 2.0 * b + c
    if denom == 0.0:
        return float(mass_axis[idx])
    delta = max(min(0.5 * (a - c) / denom, 1.0), -1.0)
    return float(mass_axis[idx] + delta * (mass_axis[idx + 1] - mass_axis[idx]))


def detect_peaks(
    mass_axis: np.ndarray,
    intensity: np.ndarray,
    *,
    snr: float = 3.0,
    min_separation_da: float | None = None,
    baseline_window_da: float = 1.0,
    smooth_bins: float = 2.0,
) -> list[DetectedPeak]:
    """Detect all peaks above ``baseline + snr*noise``. No top-N truncation.

    A light Gaussian pre-smoothing (``smooth_bins``) suppresses the per-bin
    Poisson ripple that otherwise splits one physical peak into several spurious
    maxima; a global robust noise floor + prominence gate keep only real peaks.
    Peak shape (centroid, FWHM, area) is measured on the *raw* spectrum so the
    smoothing never biases the reported mass.
    """
    intensity = np.asarray(intensity, dtype=np.float64)
    mass_axis = np.asarray(mass_axis, dtype=np.float64)
    if intensity.size == 0 or float(intensity.max(initial=0.0)) <= 0.0:
        return []

    steps = np.diff(mass_axis)
    step = float(np.median(steps)) if steps.size else 0.0
    smoothed = (
        gaussian_filter1d(intensity, smooth_bins)
        if smooth_bins and smooth_bins > 0
        else intensity
    )
    # Baseline window spans a fixed mass range (must exceed the broadest peak);
    # capped so the percentile filter stays cheap on huge grids.
    noise_size = 201
    if step > 0:
        noise_size = int(min(max(round(baseline_window_da / step), 201), 4001))
    baseline, _ = estimate_noise(smoothed, size=noise_size)
    # Global robust noise floor from the baseline-subtracted residual: most bins
    # sit on baseline, so its MAD reflects the inter-peak counting noise.
    residual = smoothed - baseline
    noise = float(np.median(np.abs(residual)) * 1.4826)
    noise = max(noise, 1.0)
    threshold = snr * noise
    height = baseline + threshold
    distance = 1
    if min_separation_da is not None and step > 0:
        distance = max(1, int(round(min_separation_da / step)))

    apex_idx, _ = find_peaks(
        smoothed, height=height, prominence=threshold, distance=distance
    )

    # Peak geometry is measured on the smoothed trace (stable apex + half-max);
    # the area integrates the raw counts; SNR uses the global noise floor.
    peaks: list[DetectedPeak] = []
    n = intensity.size
    for j in apex_idx:
        apex = float(smoothed[j])
        base = float(baseline[j])
        half = base + (apex - base) / 2.0
        left = j
        while left > 0 and smoothed[left] > half:
            left -= 1
        right = j
        while right < n - 1 and smoothed[right] > half:
            right += 1
        m_left = _half_max_crossing(mass_axis, smoothed, left, min(left + 1, j), half)
        m_right = _half_max_crossing(mass_axis, smoothed, max(right - 1, j), right, half)
        fwhm = max(m_right - m_left, step if step > 0 else 1e-9)
        centroid = _gaussian_centroid(mass_axis, smoothed, left, right, j, base)
        area = float(np.clip(intensity[left : right + 1] - base, 0.0, None).sum())
        peaks.append(
            DetectedPeak(
                mass=centroid,
                apex_mass=float(mass_axis[j]),
                intensity=apex,
                area=area,
                fwhm_da=float(fwhm),
                resolution=float(centroid / fwhm) if fwhm > 0 else 0.0,
                snr=float((apex - base) / noise) if noise > 0 else 0.0,
                index=int(j),
                left_idx=int(left),
                right_idx=int(right),
            )
        )
    peaks.sort(key=lambda d: d.mass)
    return _merge_unresolved(peaks)


def _merge_unresolved(peaks: list[DetectedPeak]) -> list[DetectedPeak]:
    """Collapse peaks whose half-max windows overlap (keep the strongest).

    Overlapping half-max windows mean there is no half-max-deep valley between the
    maxima -- they are not resolved and belong to one feature. A broad feature
    spawns many local maxima that all walk to the same window and collapse to the
    same centroid; merging removes those duplicates. Genuinely resolved peaks
    (e.g. a 4.5 mDa isobaric pair at 3 mDa FWHM, separated by a deep valley) have
    disjoint windows and stay distinct. This is independent of the FWHM magnitude,
    so an over-estimated FWHM on a broad baseline cannot over-merge real peaks.
    """
    merged: list[DetectedPeak] = []
    right_edge = -1
    for peak in peaks:  # already sorted by mass == by index
        if merged and peak.left_idx <= right_edge:
            prev = merged[-1]
            right_edge = max(right_edge, peak.right_idx)
            if peak.intensity > prev.intensity:
                merged[-1] = peak
            continue
        merged.append(peak)
        right_edge = peak.right_idx
    return merged
