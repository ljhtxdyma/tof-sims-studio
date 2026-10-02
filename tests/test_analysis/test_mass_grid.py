"""Tests for resolution-adaptive mass grids used by spectrum binning."""
import numpy as np
import pytest

from tof_sims_studio.core.analysis.mass_grid import LinearMassGrid, SqrtMassGrid


class TestLinearMassGrid:
    def test_bin_index_matches_axis(self):
        g = LinearMassGrid((0.0, 100.0), 1000)
        assert g.n_bins == 1000
        assert g.mass_axis.shape == (1000,)
        assert g.mass_axis[0] == 0.05
        assert g.mass_axis[-1] == 99.95
        idx = g.bin_index(np.array([0.05, 50.0, 99.9]))
        assert idx[0] == 0
        assert 0 <= idx[1] < 1000
        assert idx[2] == 999

    def test_degenerate_range_raises(self):
        """lo >= hi must raise instead of producing divide-by-zero NaN indices."""
        with pytest.raises(ValueError, match="lo < hi"):
            LinearMassGrid((50.0, 50.0), 10)
        with pytest.raises(ValueError, match="lo < hi"):
            LinearMassGrid((100.0, 50.0), 10)
        g = LinearMassGrid((0.0, 100.0), 1000)
        assert g.n_bins == 1000
        assert g.mass_axis.shape == (1000,)
        assert g.mass_axis[0] == 0.05
        assert g.mass_axis[-1] == 99.95
        idx = g.bin_index(np.array([0.05, 50.0, 99.9]))
        assert idx[0] == 0
        assert 0 <= idx[1] < 1000
        assert idx[2] == 999

    def test_bin_index_handles_range_edges_and_outside_values(self):
        g = LinearMassGrid((2.0, 12.0), 10)

        idx = g.bin_index(np.array([1.999, 2.0, 11.999, 12.0, 12.001]))

        np.testing.assert_array_equal(idx, np.array([-1, 0, 9, 9, 10]))


class TestSqrtMassGrid:
    def test_finer_at_low_mass_and_caps_high_mass_width(self):
        g = SqrtMassGrid((2.0, 150.0), target_bin_width_da=0.001)
        dm = np.diff(g.mass_axis)
        assert dm[0] < dm[-1]            # finer at low mass
        assert dm.max() <= 0.0011        # <= ~1 mDa everywhere
        assert g.n_bins > 50_000

    def test_bin_index_roundtrip_monotonic(self):
        g = SqrtMassGrid((2.0, 150.0))
        m = np.array([3.0, 27.0, 69.0, 115.0])
        idx = g.bin_index(m)
        assert np.all(np.diff(idx) > 0)
        assert np.all(np.abs(g.mass_axis[idx] - m) < 0.01)

    def test_respects_bin_caps(self):
        g = SqrtMassGrid((0.0, 1850.0), target_bin_width_da=0.001, max_bins=500_000)
        assert g.n_bins <= 500_000
        assert g.mass_axis[0] >= 0.0

    def test_degenerate_range_raises(self):
        """lo >= hi must raise instead of producing divide-by-zero NaN indices."""
        with pytest.raises(ValueError, match="lo < hi"):
            SqrtMassGrid((100.0, 100.0))
        with pytest.raises(ValueError, match="lo < hi"):
            SqrtMassGrid((150.0, 100.0))


class TestSqrtGridReportsWhenItCannotMeetTheTarget:
    """The bin-width bound holds only while the bin count fits under max_bins."""

    def test_the_normal_range_meets_the_target_and_says_so(self):
        grid = SqrtMassGrid((2.0, 150.0), target_bin_width_da=0.001)

        assert grid.resolution_capped is False
        assert grid.max_bin_width_da <= 0.001 * 1.01

    def test_a_capped_grid_is_flagged_and_reports_its_real_width(self):
        # Asking for 0.001 Da up to 5000 Da needs ~9.6M bins; the cap coarsens the
        # grid roughly 5x and the docstring's bound silently stopped holding.
        grid = SqrtMassGrid((2.0, 5000.0), target_bin_width_da=0.001, max_bins=2_000_000)

        assert grid.n_bins == 2_000_000
        assert grid.resolution_capped is True
        assert grid.max_bin_width_da > 0.001

    def test_the_reported_width_matches_the_axis_it_built(self):
        # A flag nobody can trust is worse than none: check the number against the
        # actual spacing of the two highest bins.
        grid = SqrtMassGrid((2.0, 5000.0), target_bin_width_da=0.001, max_bins=100_000)

        observed = float(grid.mass_axis[-1] - grid.mass_axis[-2])
        assert grid.max_bin_width_da == pytest.approx(observed, rel=0.01)
