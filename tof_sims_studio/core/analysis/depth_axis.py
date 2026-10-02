"""Depth-axis conversion and interface detection for depth profiles.

Commercial TOF-SIMS software converts the raw cycle index to a physical depth
(nm) using a user-supplied sputter rate, and automatically marks layer
interfaces (inflection points on the depth curve). This module provides the
pure-math helpers for both — no RAW parsing, no Qt.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def cycle_to_sputter_time(
    n_cycles: int,
    sputter_interval_s: float,
) -> np.ndarray:
    """Return the cumulative sputter time (seconds) for each cycle index.

    Cycle 0 = 0 s; cycle N = N * sputter_interval_s.
    """
    if sputter_interval_s <= 0:
        return np.arange(n_cycles, dtype=np.float64)
    return np.arange(n_cycles, dtype=np.float64) * float(sputter_interval_s)


def sputter_time_to_depth(
    sputter_time_s: np.ndarray,
    sputter_rate_nm_per_s: float,
) -> np.ndarray:
    """Convert cumulative sputter time to depth in nanometers.

    ``sputter_rate_nm_per_s`` is the erosion rate (nm/s), typically determined
    by measuring the crater depth with a profilometer after the measurement.
    A rate of 0 leaves the axis in seconds (identity).
    """
    if sputter_rate_nm_per_s <= 0:
        return sputter_time_s.astype(np.float64)
    return sputter_time_s.astype(np.float64) * float(sputter_rate_nm_per_s)


@dataclass(frozen=True)
class InterfaceDetection:
    """Result of detecting layer interfaces on a depth curve.

    ``cycle_indices`` locate resolved descending-gradient candidates, not
    confirmed physical layers. ``depth_values`` look up those indices on the
    supplied axis (in whatever unit the input axis used).
    """

    cycle_indices: np.ndarray
    depth_values: np.ndarray
    signal_at_interfaces: np.ndarray
    method: str  # "max_negative_gradient"


def detect_interfaces(
    intensity_by_cycle: np.ndarray,
    depth_axis: np.ndarray | None = None,
    *,
    min_separation_cycles: int = 5,
    max_interfaces: int = 5,
) -> InterfaceDetection:
    """Locate distinct, prominent descending-gradient candidates per cycle.

    The existing 3–11-cycle moving average limits resolution: nearby drops
    without a resolved gradient valley may merge. Local gradient peaks must
    have height above 30% of the strongest descent, and both height and
    prominence above five robust background scales. The scale uses the MAD of
    unsmoothed first differences, propagated through the boxcar/gradient under
    an independent-noise approximation. This is a
    conservative heuristic, not a statistical confidence level or a physical
    layer count. Weak drops and transitions at acquisition boundaries can be
    omitted. A numerically flat gradient peak contributes its midpoint once.

    Gradient is taken per cycle; ``depth_axis`` only labels selected cycles.
    Samples whose gradient relies on edge padding cannot establish a peak's
    two-sided prominence; a broad peak touching that trimmed boundary is also
    unresolved, even when its center lies farther inside the acquisition.
    Counts and axis values are never modified.

    Parameters
    ----------
    intensity_by_cycle
        1-D signal intensity per cycle (e.g. TIC or a specific ion).
    depth_axis
        Finite, strictly increasing 1-D coordinates matching the signal.
        If None, uses cycle index; nonuniform spacing does not change ranking.
    min_separation_cycles
        Positive integer minimum separation between candidate indices.
    max_interfaces
        Nonnegative integer limit. Strongest candidates are retained and
        returned in cycle order; zero returns no candidates.
    """
    from numbers import Integral

    from scipy.signal import find_peaks
    from scipy.stats import median_abs_deviation

    if np.iscomplexobj(intensity_by_cycle):
        raise ValueError("intensity_by_cycle must be a finite real 1-D signal")
    signal = np.asarray(intensity_by_cycle, dtype=np.float64)
    if signal.ndim != 1 or not np.isfinite(signal).all():
        raise ValueError("intensity_by_cycle must be a finite real 1-D signal")
    n = signal.size
    if depth_axis is None:
        depth_axis = np.arange(n, dtype=np.float64)
    else:
        if np.iscomplexobj(depth_axis):
            raise ValueError("depth_axis must be finite, 1-D, matching and strictly increasing")
        depth_axis = np.asarray(depth_axis, dtype=np.float64)
        if (depth_axis.ndim != 1 or depth_axis.size != n
                or not np.isfinite(depth_axis).all()
                or np.any(depth_axis[1:] <= depth_axis[:-1])):
            raise ValueError("depth_axis must be finite, 1-D, matching and strictly increasing")
    for name, value, minimum in (
        ("min_separation_cycles", min_separation_cycles, 1),
        ("max_interfaces", max_interfaces, 0),
    ):
        if isinstance(value, (bool, np.bool_)) or not isinstance(value, Integral) or value < minimum:
            raise ValueError(f"{name} must be an integer >= {minimum}")
    empty = InterfaceDetection(
        cycle_indices=np.array([], dtype=np.int64),
        depth_values=np.array([], dtype=np.float64),
        signal_at_interfaces=np.array([], dtype=np.float64),
        method="max_negative_gradient",
    )
    if n < 4 or max_interfaces == 0:
        return empty

    # Scaling only the working copy avoids overflow for finite extreme inputs
    # and makes the roundoff floor invariant to signal units.
    scale = float(np.max(np.abs(signal)))
    if scale == 0:
        return empty
    working = signal / scale

    # Smooth with a small moving average to reduce noise. Pad with edge values
    # (not zeros) so the boundary cycles don't get artificial gradients.
    kernel_size = max(3, min(n // 10, 11))
    if kernel_size % 2 == 0:
        kernel_size += 1
    pad = kernel_size // 2
    padded = np.pad(working, pad, mode="edge")
    kernel = np.ones(kernel_size) / kernel_size
    smoothed = np.convolve(padded, kernel, mode="valid")[:n]

    # A point's central difference uses one sample beyond its smoothing
    # support. Exclude that full boundary region before measuring prominence;
    # otherwise edge padding can manufacture a "peak" in a uniform ramp.
    start = pad + 1
    descent = -np.gradient(smoothed)[start : n - start]
    if descent.size < 3:
        return empty
    roundoff = 32 * np.finfo(np.float64).eps
    # Estimate background before smoothing: several true transitions can
    # occupy most of the smoothed gradient and must not become their own noise
    # floor. For independent sample noise, diff has sigma*sqrt(2), while the
    # central gradient of a k-point boxcar has sigma/k.
    noise_scale = float(median_abs_deviation(np.diff(working), scale="normal")) / (
        np.sqrt(2.0) * kernel_size
    )
    prominence = max(5 * noise_scale, roundoff)
    threshold = max(float(descent.max()) * 0.3, prominence)
    peaks, _ = find_peaks(descent, height=threshold, prominence=prominence)
    candidates: list[tuple[int, float]] = []
    for peak in peaks:
        # Convolution roundoff can break a mathematically flat top into tiny
        # unequal extrema. Use the center of the contiguous numerical plateau,
        # not several separated samples from one broadened transition.
        left = right = int(peak)
        while left > 0 and abs(descent[left - 1] - descent[peak]) <= roundoff:
            left -= 1
        while right + 1 < descent.size and abs(descent[right + 1] - descent[peak]) <= roundoff:
            right += 1
        candidates.append(((left + right) // 2 + start, float(descent[peak])))

    # Keep strongest resolved drops, break exact ties by cycle, then publish
    # in acquisition order. Separation does not create additional candidates.
    candidates.sort(key=lambda pair: (-pair[1], pair[0]))
    accepted: list[int] = []
    for idx, _grad in candidates:
        if all(abs(idx - a) >= min_separation_cycles for a in accepted):
            accepted.append(idx)
        if len(accepted) >= max_interfaces:
            break

    accepted.sort()
    indices = np.array(accepted, dtype=np.int64)
    return InterfaceDetection(
        cycle_indices=indices,
        depth_values=depth_axis[indices] if indices.size else np.array([], dtype=np.float64),
        signal_at_interfaces=signal[indices] if indices.size else np.array([], dtype=np.float64),
        method="max_negative_gradient",
    )
