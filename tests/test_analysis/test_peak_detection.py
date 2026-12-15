"""Tests for noise-aware peak detection with Gaussian centroiding."""
import numpy as np

from tof_sims_studio.core.analysis.peak_detection import (
    DetectedPeak,
    detect_peaks,
    refine_apex_parabolic,
)


def _gauss(x, mu, amp, fwhm):
    sigma = fwhm / 2.3548200450309493
    return amp * np.exp(-0.5 * ((x - mu) / sigma) ** 2)


def test_resolves_isobaric_pair_4_5_mDa_apart():
    """Two peaks 4.5 mDa apart must stay separate at instrument resolution.

    A 4.5 mDa split needs m/dm > ~6200 (FWHM < ~4.5 mDa); the nanoTOF3 reaches
    R~5000-10000, so FWHM 3 mDa (R~9300 at m/z 28) genuinely resolves it.
    """
    x = np.linspace(27.9, 28.1, 40_000)
    y = _gauss(x, 27.9949, 1000, 0.003) + _gauss(x, 27.9994, 800, 0.003) + 5.0
    peaks = detect_peaks(x, y, snr=3.0)
    centers = sorted(p.mass for p in peaks)
    assert len(peaks) == 2
    assert abs(centers[0] - 27.9949) < 0.001
    assert abs(centers[1] - 27.9994) < 0.001


def test_coarse_grid_regression_cannot_resolve_pair():
    """Guard: a 5 mDa grid cannot resolve the pair into two (the old failure)."""
    x = np.arange(27.9, 28.1, 0.005)
    y = _gauss(x, 27.9949, 1000, 0.003) + _gauss(x, 27.9994, 800, 0.003) + 5.0
    assert len(detect_peaks(x, y, snr=3.0)) <= 1


def test_centroid_subbin_accuracy_and_fwhm():
    x = np.linspace(68.5, 69.5, 20_000)
    y = _gauss(x, 68.9256, 5000, 0.012) + 3.0
    p = max(detect_peaks(x, y, snr=3.0), key=lambda d: d.intensity)
    assert isinstance(p, DetectedPeak)
    assert abs(p.mass - 68.9256) < 0.0005
    assert abs(p.fwhm_da - 0.012) < 0.003
    assert p.resolution > 3000
    assert p.snr > 10


def test_no_top_n_cap_finds_many_small_peaks():
    x = np.linspace(0, 200, 400_000)
    y = np.full_like(x, 5.0)
    for mu in range(10, 200, 3):  # ~63 peaks
        y += _gauss(x, mu + 0.02, 50, 0.02)
    peaks = detect_peaks(x, y, snr=4.0)
    assert len(peaks) >= 50


def test_empty_or_flat_returns_nothing():
    assert detect_peaks(np.array([]), np.array([])) == []
    x = np.linspace(0, 10, 100)
    assert detect_peaks(x, np.zeros_like(x)) == []


def test_no_duplicate_centroids_from_broad_feature():
    """Many local maxima inside one broad feature must not yield duplicate peaks.

    A broad flat-ish feature carrying several maxima above threshold collapses to
    the same FWHM window and centroid; those must be merged into one peak.
    Regression for real Al-grid data (one ~390 mDa feature -> 28 peaks, 9 sharing
    the identical centroid).
    """
    x = np.linspace(20.0, 26.0, 60000)
    # A broad feature (FWHM ~0.4) with three distinct bumps on top, all within
    # half a FWHM of each other -> unresolved -> must merge to a single peak.
    y = (
        5.0
        + _gauss(x, 22.97, 60, 0.45)
        + _gauss(x, 23.00, 62, 0.04)
        + _gauss(x, 23.03, 61, 0.04)
        + _gauss(x, 22.98, 60, 0.04)
    )
    peaks = detect_peaks(x, y, snr=3.0)
    near = [p for p in peaks if abs(p.mass - 23.0) < 0.4]
    assert len(near) == 1
    masses = sorted(p.mass for p in peaks)
    assert all(g > 1e-4 for g in np.diff(masses))


def test_real_al_grid_has_no_duplicate_peaks():
    """Real near-empty Al-grid spectrum must not return duplicate-centroid peaks."""
    import pathlib

    raw = pathlib.Path(__file__).resolve().parents[2] / "Examples/data/20241015/004_Pos_Al grid.raw"
    if not raw.exists():
        import pytest

        pytest.skip("corpus file missing")
    from tof_sims_studio.pipeline.peak_annotation import build_total_spectrum_summary

    summary = build_total_spectrum_summary(str(raw), use_sqrt_grid=True)
    peaks = detect_peaks(summary.mass_axis, summary.intensity.astype(float), snr=3.0)
    masses = sorted(p.mass for p in peaks)
    # no near-identical centroids, and the count is sane (was 160 with dupes)
    assert all(g > 5e-4 for g in np.diff(masses))


def test_refine_apex_parabolic_symmetric_peak_returns_bin_center():
    axis = np.array([10.0, 10.1, 10.2, 10.3, 10.4])
    intensity = np.array([1.0, 5.0, 10.0, 5.0, 1.0])
    assert refine_apex_parabolic(axis, intensity, 2) == 10.2


def test_refine_apex_parabolic_biases_toward_taller_neighbor():
    axis = np.array([10.0, 10.1, 10.2, 10.3, 10.4])
    intensity = np.array([1.0, 4.0, 10.0, 8.0, 1.0])
    refined = refine_apex_parabolic(axis, intensity, 2)
    # right neighbor (8.0) taller than left (4.0) -> apex shifts right of the bin.
    assert 10.2 < refined < 10.3


def test_refine_apex_parabolic_edge_index_returns_axis_value():
    axis = np.array([10.0, 10.1, 10.2])
    intensity = np.array([5.0, 10.0, 3.0])
    assert refine_apex_parabolic(axis, intensity, 0) == 10.0
    assert refine_apex_parabolic(axis, intensity, 2) == 10.2


def test_refine_apex_parabolic_degenerate_denominator_returns_axis_value():
    axis = np.array([10.0, 10.1, 10.2])
    intensity = np.array([5.0, 5.0, 5.0])
    assert refine_apex_parabolic(axis, intensity, 1) == 10.1
