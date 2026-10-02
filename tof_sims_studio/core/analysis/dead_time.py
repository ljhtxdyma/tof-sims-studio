"""Dead-time correction for TOF-SIMS ion counts.

At high ion arrival rates, the time-to-digital converter (TDC) misses events
that arrive during its dead time after a recorded event, so observed counts
underestimate true counts. This is especially significant for intense matrix
peaks (e.g. C-, O-, Si- in SIMS) where saturation distorts relative
quantification.

The non-paralyzable model is standard for TDC-based TOF-SIMS:

    N_true = N_obs / (1 - τ * R_obs)

where ``R_obs = N_obs / T_live`` is the observed count rate, ``τ`` is the
system dead time (seconds), and ``T_live`` is the live acquisition time.

A rate of ``R_obs * τ >= 1`` means the detector is fully saturated — the
correction diverges, so the function clips the correction factor to a safe
maximum to avoid unphysical inflation.

This module is a pure-math post-processing step: it takes observed counts +
dead time + live time and returns corrected counts. No RAW parsing, no Qt.
"""
from __future__ import annotations

import numpy as np

# Maximum correction factor to prevent unphysical inflation when the detector
# is near saturation (R*τ → 1). Commercial tools clip at 10-20× typically.
_MAX_CORRECTION_FACTOR = 20.0


def dead_time_correct(
    observed_counts: np.ndarray | int | float,
    dead_time_ns: float,
    live_time_s: float,
) -> np.ndarray | float:
    """Apply non-paralyzable dead-time correction to observed ion counts.

    Parameters
    ----------
    observed_counts
        Observed counts (scalar or array). For a spectrum, this is the counts
        per bin; for a total, the sum.
    dead_time_ns
        System dead time in nanoseconds. PHI nanoTOF TDC dead time is typically
        10–50 ns; user supplies the measured/calibrated value.
    live_time_s
        Live acquisition time in seconds (total measurement time, not per bin).
        For a single-cycle image this is ``Time per Frame``; for depth profiles
        it is ``SputterInterval`` per cycle.

    Returns
    -------
    Corrected counts (same type as input). The correction is multiplicative:
    ``N_true = N_obs * f`` where ``f = 1 / (1 - τ * N_obs / T_live)``.
    """
    if dead_time_ns <= 0 or live_time_s <= 0:
        return observed_counts  # no correction needed

    tau_s = dead_time_ns * 1e-9
    counts = np.asarray(observed_counts, dtype=np.float64)

    # Observed count rate per bin.
    rate = counts / live_time_s

    # Non-paralyzable: N_true = N_obs / (1 - τ * R_obs)
    occupancy = tau_s * rate
    # Clip occupancy to avoid division by zero / negative correction.
    # When occupancy >= ~0.95, the detector is nearly saturated.
    occupancy_clipped = np.clip(occupancy, 0.0, 1.0 - 1.0 / _MAX_CORRECTION_FACTOR)
    correction_factor = 1.0 / (1.0 - occupancy_clipped)

    result = counts * correction_factor

    # Preserve input type: return scalar for scalar input.
    if np.isscalar(observed_counts) or isinstance(observed_counts, (int, float)):
        return float(result)
    return result


def dead_time_correction_factor(
    observed_counts: float,
    dead_time_ns: float,
    live_time_s: float,
) -> float:
    """Return only the multiplicative correction factor (N_true / N_obs)."""
    if dead_time_ns <= 0 or live_time_s <= 0:
        return 1.0
    tau_s = dead_time_ns * 1e-9
    occupancy = tau_s * float(observed_counts) / live_time_s
    occupancy_clipped = min(occupancy, 1.0 - 1.0 / _MAX_CORRECTION_FACTOR)
    return 1.0 / max(1.0 - occupancy_clipped, 1.0 / _MAX_CORRECTION_FACTOR)
