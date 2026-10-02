"""Ranking annotated peaks by signal strength."""
from __future__ import annotations

import math

import pytest

from tof_sims_studio.core.analysis.top_peaks import rank_top_peaks


def _peak(mass, intensity, **extra):
    base = {"mass": mass, "intensity": intensity, "area": intensity * 10.0}
    base.update(extra)
    return base


class TestRankTopPeaks:
    def test_orders_by_intensity_and_caps_at_top_n(self):
        peaks = [_peak(10.0, 5), _peak(20.0, 100), _peak(30.0, 50), _peak(40.0, 1)]

        ranked = rank_top_peaks(peaks, top_n=3)

        assert [p.rank for p in ranked] == [1, 2, 3]
        assert [p.mass for p in ranked] == [20.0, 30.0, 10.0]
        assert ranked[0].intensity == 100.0

    def test_ties_break_on_mass_so_the_order_is_reproducible(self):
        peaks = [_peak(50.0, 7), _peak(20.0, 7), _peak(35.0, 7)]

        masses = [p.mass for p in rank_top_peaks(peaks, top_n=3)]

        assert masses == [20.0, 35.0, 50.0]

    def test_area_metric_can_reorder_against_apex_height(self):
        tall_narrow = _peak(10.0, 100, area=100.0)
        short_broad = _peak(20.0, 60, area=6000.0)

        by_height = rank_top_peaks([tall_narrow, short_broad], top_n=2)
        by_area = rank_top_peaks([tall_narrow, short_broad], top_n=2, metric="area")

        assert [p.mass for p in by_height] == [10.0, 20.0]
        assert [p.mass for p in by_area] == [20.0, 10.0]

    def test_carries_assignment_fields_and_flags_unassigned_peaks(self):
        peaks = [
            _peak(41.0386, 900, formula="C3H5", ion_label="C3H5+",
                  confidence="A", mass_error_ppm=-4.2),
            _peak(55.0, 400),
        ]

        ranked = rank_top_peaks(peaks, top_n=2)

        assert ranked[0].ion_label == "C3H5+"
        assert ranked[0].confidence == "A"
        assert ranked[0].mass_error_ppm == pytest.approx(-4.2)
        assert ranked[0].assigned is True
        assert ranked[1].formula == ""
        assert ranked[1].mass_error_ppm is None
        assert ranked[1].assigned is False

    def test_missing_and_non_finite_fields_do_not_crash_the_ranking(self):
        peaks = [
            {"mass": 10.0, "intensity": 5.0},                    # no shape fields
            {"mass": 20.0, "intensity": float("nan")},           # NaN intensity
            _peak(30.0, 8, mass_error_ppm=float("nan")),
        ]

        ranked = rank_top_peaks(peaks, top_n=3)

        assert [p.mass for p in ranked] == [30.0, 10.0, 20.0]
        assert ranked[0].mass_error_ppm is None
        assert all(math.isfinite(p.intensity) for p in ranked)

    def test_requesting_more_than_available_returns_what_exists(self):
        assert len(rank_top_peaks([_peak(1.0, 1)], top_n=20)) == 1

    @pytest.mark.parametrize("bad", [0, -1])
    def test_rejects_a_non_positive_top_n(self, bad):
        with pytest.raises(ValueError, match="top_n"):
            rank_top_peaks([_peak(1.0, 1)], top_n=bad)

    def test_rejects_an_unknown_metric(self):
        with pytest.raises(ValueError, match="metric"):
            rank_top_peaks([_peak(1.0, 1)], top_n=1, metric="height")
