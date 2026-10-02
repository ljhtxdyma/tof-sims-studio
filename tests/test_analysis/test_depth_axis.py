"""Tests for depth-axis conversion and interface detection."""
import numpy as np
import pytest

from tof_sims_studio.core.analysis.depth_axis import (
    InterfaceDetection,
    cycle_to_sputter_time,
    detect_interfaces,
    sputter_time_to_depth,
)


class TestCycleToSputterTime:
    def test_basic_conversion(self):
        t = cycle_to_sputter_time(5, sputter_interval_s=10.0)
        np.testing.assert_array_equal(t, [0, 10, 20, 30, 40])

    def test_zero_interval_returns_cycle_index(self):
        t = cycle_to_sputter_time(4, sputter_interval_s=0.0)
        np.testing.assert_array_equal(t, [0, 1, 2, 3])


class TestSputterTimeToDepth:
    def test_basic_conversion(self):
        t = np.array([0.0, 10.0, 20.0])
        d = sputter_time_to_depth(t, sputter_rate_nm_per_s=0.5)
        np.testing.assert_array_equal(d, [0.0, 5.0, 10.0])

    def test_zero_rate_returns_identity(self):
        t = np.array([0.0, 10.0, 20.0])
        d = sputter_time_to_depth(t, sputter_rate_nm_per_s=0.0)
        np.testing.assert_array_equal(d, t)


class TestDetectInterfaces:
    def test_finds_step_down_interface(self):
        """A signal that drops sharply at cycle 10 should detect one interface there."""
        signal = np.zeros(30)
        signal[:10] = 100  # high layer
        signal[10:] = 10   # low layer
        result = detect_interfaces(signal, min_separation_cycles=3, max_interfaces=3)
        assert result.cycle_indices.size == 1
        # The interface should be near cycle 10.
        assert any(abs(idx - 10) <= 2 for idx in result.cycle_indices)

    def test_multiple_interfaces(self):
        """Two descending transitions should produce two interface candidates."""
        signal = np.zeros(40)
        signal[:10] = 100
        signal[10:20] = 10
        signal[20:30] = 100
        signal[30:] = 10
        result = detect_interfaces(signal, min_separation_cycles=3, max_interfaces=5)
        assert result.cycle_indices.size == 2
        np.testing.assert_allclose(result.cycle_indices, [10, 30], atol=1, rtol=0)

    def test_flat_signal_finds_nothing(self):
        signal = np.ones(20) * 50
        result = detect_interfaces(signal)
        assert result.cycle_indices.size == 0

    def test_short_signal_returns_empty(self):
        result = detect_interfaces(np.array([5.0, 3.0]))
        assert result.cycle_indices.size == 0

    def test_depth_values_match_input_axis(self):
        signal = np.zeros(15)
        signal[:5] = 100
        signal[5:] = 10
        depth = np.arange(15) * 2.0  # depth in nm
        result = detect_interfaces(signal, depth_axis=depth, min_separation_cycles=3)
        for i, cycle_idx in enumerate(result.cycle_indices):
            assert result.depth_values[i] == depth[cycle_idx]

    def test_returns_interface_detection_dataclass(self):
        result = detect_interfaces(np.zeros(20))
        assert isinstance(result, InterfaceDetection)
        assert result.method == "max_negative_gradient"

    def test_fires_on_realistic_long_profile(self):
        """Regression: for n >= 200 cycles (kernel=11), the old threshold
        (10% of signal range) could never fire because smoothing caps the
        gradient at range/11 < 10%. Verify the detector finds the interface
        in a realistic 300-cycle profile with a gradual 10-cycle drop."""
        n = 300
        signal = np.zeros(n)
        signal[:150] = 1000.0          # top layer
        signal[150:160] = np.linspace(1000, 50, 10)  # gradual interface
        signal[160:] = 50.0            # bottom layer
        result = detect_interfaces(signal, min_separation_cycles=5, max_interfaces=3)
        assert result.cycle_indices.size == 1, (
            f"detector dead on realistic n={n} profile: "
            f"max|grad|={np.abs(np.gradient(np.convolve(np.pad(signal, 5, mode='edge'), np.ones(11)/11, mode='valid')[:n])).max():.2f}"
        )
        assert any(145 <= idx <= 165 for idx in result.cycle_indices), (
            f"interface not near cycle 155: {result.cycle_indices}"
        )

    def test_flat_signal_with_noise_finds_nothing(self):
        """Flat signal + small noise must not trigger false interfaces."""
        rng = np.random.default_rng(42)
        signal = np.ones(200) * 100.0 + rng.normal(0, 0.5, 200)
        assert detect_interfaces(signal).cycle_indices.size == 0
        # A 10% amplitude step must be detected in the noisy version:
        stepped = signal.copy()
        stepped[100:] -= 10.0  # 10% drop
        result_stepped = detect_interfaces(stepped, min_separation_cycles=5)
        assert result_stepped.cycle_indices.size == 1
        assert abs(int(result_stepped.cycle_indices[0]) - 100) <= 6

    @pytest.mark.parametrize("n", [30, 100, 200, 300])
    def test_one_sharp_transition_is_one_centered_candidate(self, n):
        transition = n // 2
        signal = np.full(n, 10.0)
        signal[:transition] = 100.0
        result = detect_interfaces(signal, max_interfaces=5)
        assert result.cycle_indices.size == 1
        assert abs(int(result.cycle_indices[0]) - transition) <= 1

    @pytest.mark.parametrize("seed", [8, 123])
    def test_noise_background_rejected_but_resolved_step_retained(self, seed):
        signal = 100.0 + np.random.default_rng(seed).normal(0.0, 0.5, 200)
        assert detect_interfaces(signal).cycle_indices.size == 0
        signal[100:] -= 10.0
        result = detect_interfaces(signal)
        assert result.cycle_indices.size == 1
        assert abs(int(result.cycle_indices[0]) - 100) <= 6

    @pytest.mark.parametrize("signal", [
        np.linspace(100.0, 10.0, 200),
        np.linspace(10.0, 100.0, 200),
        np.r_[np.full(100, 10.0), np.full(100, 100.0)],
    ], ids=["linear_decline", "linear_increase", "step_up"])
    def test_unlocalized_trend_and_increasing_signal_have_no_descending_candidate(self, signal):
        assert detect_interfaces(signal).cycle_indices.size == 0

    @pytest.mark.parametrize("transition", [1, 10, 190, 199])
    def test_edge_transition_without_two_sided_interior_support_is_unresolved(self, transition):
        signal = np.full(200, 10.0)
        signal[:transition] = 100.0
        assert detect_interfaces(signal).cycle_indices.size == 0

    @pytest.mark.parametrize("transition", [20, 180])
    def test_near_edge_transition_with_two_sided_interior_support_is_retained(self, transition):
        signal = np.full(200, 10.0)
        signal[:transition] = 100.0
        result = detect_interfaces(signal)
        assert result.cycle_indices.size == 1
        assert abs(int(result.cycle_indices[0]) - transition) <= 1

    def test_adjacent_unequal_resolved_descents_remain_two_candidates(self):
        # Their smoothed descent lobes overlap above the relative height floor.
        # Collapsing an entire above-threshold run would incorrectly merge them.
        cycles = np.arange(160, dtype=float)
        signal = (100.0 - 35.0 / (1 + np.exp(-(cycles - 50) / 1.5))
                  - 45.0 / (1 + np.exp(-(cycles - 64) / 1.5)))
        result = detect_interfaces(signal, min_separation_cycles=5)
        assert result.cycle_indices.size == 2
        np.testing.assert_allclose(result.cycle_indices, [50, 64], atol=1, rtol=0)

    def test_limit_selects_strongest_candidates_then_returns_cycle_order(self):
        signal = np.r_[np.full(80, 120.0), np.full(80, 90.0), np.full(140, 10.0)]
        strongest = detect_interfaces(signal, max_interfaces=1)
        both = detect_interfaces(signal, max_interfaces=2)
        assert strongest.cycle_indices.size == 1
        assert abs(int(strongest.cycle_indices[0]) - 160) <= 1
        assert both.cycle_indices.size == 2
        np.testing.assert_allclose(both.cycle_indices, [80, 160], atol=1, rtol=0)

    def test_separation_applies_to_candidates_and_keeps_stronger_close_interface(self):
        signal = np.r_[np.full(60, 100.0), np.full(20, 65.0), np.full(120, 20.0)]
        distinct = detect_interfaces(signal, min_separation_cycles=5)
        separated = detect_interfaces(signal, min_separation_cycles=30)
        assert distinct.cycle_indices.size == 2
        np.testing.assert_allclose(distinct.cycle_indices, [60, 80], atol=1, rtol=0)
        assert separated.cycle_indices.size == 1
        assert abs(int(separated.cycle_indices[0]) - 80) <= 1

    @pytest.mark.parametrize("scale", [1e-200, 1.0, 1e200])
    def test_candidate_location_is_invariant_to_finite_positive_signal_scale(self, scale):
        signal = np.r_[np.full(150, 1000.0), np.full(150, 50.0)]
        expected = detect_interfaces(signal)
        actual = detect_interfaces(signal * scale)
        assert actual.cycle_indices.size == 1
        np.testing.assert_array_equal(actual.cycle_indices, expected.cycle_indices)

    def test_depth_axis_is_lookup_only_and_inputs_remain_unchanged(self):
        signal = np.r_[np.full(80, 120.0), np.full(80, 90.0), np.full(140, 10.0)]
        depth = np.cumsum(np.linspace(0.1, 3.0, signal.size))
        original_signal, original_depth = signal.copy(), depth.copy()
        signal.flags.writeable = False
        depth.flags.writeable = False
        cycle_result = detect_interfaces(signal)
        depth_result = detect_interfaces(signal, depth_axis=depth)
        np.testing.assert_array_equal(depth_result.cycle_indices, cycle_result.cycle_indices)
        np.testing.assert_array_equal(depth_result.depth_values, depth[depth_result.cycle_indices])
        np.testing.assert_array_equal(depth_result.signal_at_interfaces,
                                      signal[depth_result.cycle_indices])
        np.testing.assert_array_equal(signal, original_signal)
        np.testing.assert_array_equal(depth, original_depth)

    @pytest.mark.parametrize("size", [0, 1, 2, 3])
    def test_valid_short_signal_has_consistent_empty_result_arrays(self, size):
        result = detect_interfaces(np.arange(size, dtype=float), depth_axis=np.arange(size))
        assert result.cycle_indices.shape == result.depth_values.shape == (0,)
        assert result.signal_at_interfaces.shape == (0,)
        assert np.issubdtype(result.cycle_indices.dtype, np.integer)

    @pytest.mark.parametrize("signal", [
        np.array(5.0), np.ones((1, 2)), np.ones((4, 4)),
        np.array([np.nan]), np.array([np.inf]), np.array([-np.inf]),
        np.r_[np.ones(20), np.nan], np.r_[np.ones(20), np.inf],
        np.r_[np.ones(20), -np.inf],
    ])
    def test_nonfinite_or_nonvector_signal_is_rejected_before_short_or_flat_return(self, signal):
        with pytest.raises(ValueError):
            detect_interfaces(signal)

    @pytest.mark.parametrize("depth", [
        np.arange(19), np.arange(21), np.ones((20, 1)), np.array(1.0),
        np.r_[np.arange(19), np.nan], np.r_[np.arange(19), np.inf],
        np.r_[np.arange(19), -np.inf], -np.arange(20), np.zeros(20),
        np.r_[np.arange(10), np.arange(10)],
    ])
    def test_invalid_depth_axis_is_rejected_even_for_flat_signal(self, depth):
        with pytest.raises(ValueError):
            detect_interfaces(np.ones(20), depth_axis=depth)

    def test_depth_axis_mismatch_is_rejected_even_for_short_signal(self):
        with pytest.raises(ValueError):
            detect_interfaces(np.ones(2), depth_axis=np.arange(3))

    @pytest.mark.parametrize("separation", [0, -1, 1.5, np.nan, np.inf, True, "5"])
    def test_invalid_separation_is_rejected(self, separation):
        with pytest.raises(ValueError):
            detect_interfaces(np.ones(2), min_separation_cycles=separation)

    @pytest.mark.parametrize("limit", [-1, 1.5, np.nan, np.inf, True, "5"])
    def test_invalid_interface_limit_is_rejected(self, limit):
        with pytest.raises(ValueError):
            detect_interfaces(np.ones(2), max_interfaces=limit)

    def test_zero_limit_returns_no_candidates(self):
        signal = np.r_[np.full(150, 1000.0), np.full(150, 50.0)]
        assert detect_interfaces(signal, max_interfaces=0).cycle_indices.size == 0

    def test_numpy_integer_parameters_are_accepted(self):
        signal = np.r_[np.full(150, 1000.0), np.full(150, 50.0)]
        result = detect_interfaces(signal, min_separation_cycles=np.int64(5),
                                   max_interfaces=np.int64(1))
        assert result.cycle_indices.size == 1
