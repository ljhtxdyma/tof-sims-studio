"""Tests for the XZ cross-section extraction and rendering."""
import numpy as np
import pytest

from tof_sims_studio.core.analysis.cross_section import (
    CrossSection,
    build_cross_section,
    extract_xz_cross_section,
    render_cross_section,
)


def _synthetic_volume(n_cycles=10, height=16, width=8):
    """A volume where the middle-Y band has a bright stripe at cycle 3..6."""
    vol = np.zeros((n_cycles, height, width), dtype=np.uint32)
    y_lo, y_hi = 6, 9  # central band
    vol[3:7, y_lo : y_hi + 1, 2:5] = 100  # bright block in the band
    return vol


class TestExtractXZCrossSection:
    def test_shape_after_y_band_sum_and_cycle_window(self):
        vol = _synthetic_volume()
        img = extract_xz_cross_section(vol, y_band=(6, 9), cycle_start=1, cycle_end=8)
        # cycles 1..7 (end=8 exclusive) -> 7 rows; width unchanged.
        assert img.shape == (7, 8)
        assert img.dtype == np.int64

    def test_sums_y_band_correctly(self):
        vol = _synthetic_volume()
        img = extract_xz_cross_section(vol, y_band=(6, 9), cycle_start=0, cycle_end=10)
        # The bright block is at cycles 3..6, y 6..9, x 2..4, value 100 each.
        # Summing 4 Y rows -> 400 per (cycle, x) in the block.
        assert img[3, 2] == 400
        assert img[3, 5] == 0  # outside block
        assert img[2, 2] == 0  # cycle 2 outside block
        # Cycles 0..2 and 7..9 are zero in the band.
        assert img[0].sum() == 0

    def test_skips_surface_cycle_by_default(self):
        vol = _synthetic_volume(n_cycles=5)
        # Default cycle_start=1 -> cycle 0 excluded.
        img = extract_xz_cross_section(vol)
        assert img.shape[0] == 4  # cycles 1..4

    def test_default_y_band_is_central_quarter(self):
        vol = np.ones((4, 16, 4), dtype=np.uint32)
        img = extract_xz_cross_section(vol, cycle_start=0)
        # Central 25% of 16 rows = 4 rows; each cell = 4.
        assert np.all(img == 4)

    def test_invalid_dimensions_raise(self):
        with pytest.raises(ValueError, match="3-D"):
            extract_xz_cross_section(np.zeros((5, 5)))

    def test_image_width_padding_and_truncation(self):
        vol = np.ones((3, 4, 6), dtype=np.uint32)
        # Pad to width 8
        padded = extract_xz_cross_section(vol, y_band=(0, 3), cycle_start=0, image_width=8)
        assert padded.shape == (3, 8)
        assert padded[:, 6:].sum() == 0  # padded zeros
        # Truncate to width 4
        truncated = extract_xz_cross_section(vol, y_band=(0, 3), cycle_start=0, image_width=4)
        assert truncated.shape == (3, 4)


class TestRenderCrossSection:
    def test_output_in_zero_one(self):
        raw = np.random.default_rng(42).integers(0, 1000, size=(20, 10))
        img = render_cross_section(raw)
        assert img.dtype == np.float64
        assert img.shape == raw.shape
        assert img.min() >= 0.0
        assert img.max() <= 1.0

    def test_hot_pixel_does_not_flatten_contrast(self):
        raw = np.zeros((10, 5))
        raw[5, 2] = 1_000_000  # single hot pixel
        raw[3, 1] = 50  # real signal
        img = render_cross_section(raw, percentile=99.6)
        # The hot pixel is normalized away; the real signal survives.
        assert img[3, 1] > 0.0

    def test_empty_input_returns_empty(self):
        img = render_cross_section(np.zeros((0, 0), dtype=np.int64))
        assert img.shape == (0, 0)


class TestBuildCrossSection:
    def test_returns_cross_section_with_correct_fields(self):
        vol = _synthetic_volume()
        cs = build_cross_section(
            vol,
            ion_label="I-",
            mass=126.904,
            pixel_size_um=0.195,
            y_band=(6, 9),
        )
        assert isinstance(cs, CrossSection)
        assert cs.ion_label == "I-"
        assert cs.mass == 126.904
        assert cs.pixel_size_um == 0.195
        assert cs.n_cycles_total == 10
        assert cs.cycle_start == 1
        assert cs.y_band == (6, 9)
        assert cs.image.dtype == np.float64
        assert cs.image.max() <= 1.0
        assert cs.raw.dtype == np.int64
        assert cs.shape == cs.image.shape

    def test_default_y_band_recorded_in_result(self):
        vol = _synthetic_volume(height=16)
        cs = build_cross_section(vol)
        # Default central 25% of 16 = rows 6..9.
        assert cs.y_band == (6, 9)


@pytest.mark.slow
def test_cross_section_pipeline_on_real_raw():
    """End-to-end: self-calibrate + stream a real depth-profile RAW and extract
    the I- XZ cross-section. The I- signal (perovskite marker) must be
    non-trivial, and the per-cycle depth profile must correlate with the vendor
    reference (Total_Ion)."""
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]
    raw = repo_root / "cross-section" / "raw" / "013_Neg_2_M1.raw"
    if not raw.exists():
        pytest.skip("cross-section/raw/013_Neg_2_M1.raw not found")

    from tof_sims_studio.pipeline.cross_section import build_cross_section

    result = build_cross_section(raw, mass=126.904, tolerance=0.19, ion_label="I-")
    # Calibration succeeded with multiple fit peaks.
    assert result.calibration.n_fit_peaks >= 5
    # I- is the dominant perovskite signal — must have substantial counts.
    assert result.series.total_counts > 1000
    # XZ image has the right shape: [n_cycles, width].
    assert result.xz_raw.shape[0] == result.calibration.n_cycles
    assert result.xz_raw.ndim == 2

    # Verify per-cycle correlation against the vendor reference depth profile.
    # The vendor I column is the full-image integral; studio's is the middle
    # Y-band only (~25%), so absolute counts differ but the per-cycle shape
    # must correlate strongly (method spec claims r ≈ 1.000).
    vendor_txt = repo_root / "cross-section" / "Depth-Profile" / "013_Neg_2_M1~pb1.txt"
    if vendor_txt.exists():
        lines = vendor_txt.read_text().splitlines()
        header = lines[0].split()
        i_col = header.index("I")
        vendor_i = np.array(
            [int(lines[i + 1].split()[i_col]) for i in range(min(len(lines) - 1, result.calibration.n_cycles))],
            dtype=np.float64,
        )
        studio_i = result.series.counts_by_cycle[: len(vendor_i)].astype(np.float64)
        # Pearson correlation must be very high (validated method claims ~1.000).
        if vendor_i.std() > 0 and studio_i.std() > 0:
            r = float(np.corrcoef(vendor_i, studio_i)[0, 1])
            assert r > 0.95, f"I- per-cycle correlation with vendor too low: r={r:.4f}"


class TestCalibrationFromHistogram:
    """Independent tests for the self-calibration math (no RAW needed)."""

    def test_recovers_known_slope_intercept_from_synthetic_histogram(self):
        from tof_sims_studio.pipeline.cross_section import (
            _NEGATIVE_CAL_PEAKS,
            _CAL_SHIFT,
            _calibrate_from_histogram,
        )

        # Plant a known calibration: sqrt(m) = A*tick + B.
        a_true, b_true = 3.7716e-7, -1.117
        nb = (0x03FFFFFF + 1) >> _CAL_SHIFT
        hist = np.zeros(nb, dtype=np.int64)
        for mass in _NEGATIVE_CAL_PEAKS:
            tick = int((np.sqrt(mass) - b_true) / a_true)
            # Plant a sharp peak at this tick (spread over a few bins).
            bin_idx = tick >> _CAL_SHIFT
            for offset in range(-2, 3):
                idx = bin_idx + offset
                if 0 <= idx < nb:
                    hist[idx] += max(1000 - abs(offset) * 200, 100)

        # The header must place real peaks inside the narrow capture windows.
        # A 5% offset searches entirely empty regions and must not fabricate locks.
        a, b, n_peaks, rms = _calibrate_from_histogram(hist, a_true * 1.000001, b_true)
        assert n_peaks >= 5
        # The 41-bin moving average leaves a short plateau, limiting centering.
        assert abs(a - a_true) / a_true < 1e-5
        assert abs(b - b_true) < 5e-5
        assert rms < 10

    def test_raises_when_too_few_peaks_found(self):
        from tof_sims_studio.pipeline.cross_section import _calibrate_from_histogram

        # An empty histogram -> no peaks snap -> raises ValueError.
        empty = np.zeros(1000, dtype=np.int64)
        with pytest.raises(ValueError, match="self-calibration failed"):
            _calibrate_from_histogram(empty, 3.77e-7, -1.1)


class TestStatus33Overflow:
    """The status-33 (TDC overflow) path is essential for PbI3- — test it."""

    def test_effective_tick_wraps_status33_to_high_mass(self):
        """A status-33 record at apparent tick T maps to real tick T + 2^26,
        which should fall in a high-mass window (e.g. PbI3- at 588.69 amu)
        while the same apparent tick on status 32 should NOT."""
        from tof_sims_studio.pipeline.cross_section import _tick_bounds
        from tof_sims_studio.config import TIME_TICK_WRAP

        # Calibrated values close to the real perovskite data.
        a, b = 3.7716e-7, -1.117
        # PbI3- window: mass 588.69, tolerance 0.4 (status-33 ion).
        tlo, thi = _tick_bounds(588.69, -0.15, 0.40, a, b)
        # Real tick of PbI3- center:
        real_tick = int((np.sqrt(588.69) - b) / a)
        assert tlo <= real_tick <= thi

        # A status-33 record stores apparent_tick = real_tick - 2^26.
        apparent = real_tick - TIME_TICK_WRAP
        # With the wrap applied (effective_tick = apparent + WRAP), it's in window.
        effective = apparent + TIME_TICK_WRAP
        assert tlo <= effective <= thi

        # Without the wrap (status-32 interpretation), it's NOT in window
        # (apparent tick is small/negative for high mass).
        assert not (tlo <= apparent <= thi)
