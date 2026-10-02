"""A self-calibration needs validated references and actual histogram signal."""
from pathlib import Path

import numpy as np
import pytest

from tof_sims_studio.pipeline import cross_section


def test_empty_histogram_covering_reference_masses_does_not_invent_locks():
    with pytest.raises(ValueError, match="only 0 reference"):
        cross_section._calibrate_from_histogram(np.zeros(200000), .0001, 0.)


@pytest.mark.parametrize("polarity", ["positive", "Positive", "unknown"])
def test_unvalidated_polarity_never_uses_a_default_reference_list(polarity):
    with pytest.raises(ValueError, match="validated negative-ion"):
        cross_section._calibrate_from_histogram(np.ones(200000), .0001, 0., polarity=polarity)


def test_real_positive_raw_rejects_self_calibration_before_reading_events(sample_raw_small, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("unsupported positive self-calibration must stop before reading events")
    monkeypatch.setattr(cross_section, "_build_tick_histogram", unexpected)
    with pytest.raises(ValueError, match="independently validated"):
        cross_section.calibrate_cross_section_raw(sample_raw_small)


def test_explicit_independent_calibration_remains_available(monkeypatch):
    supplied = cross_section.CrossSectionCalibration(1., 0., 1, 1., 1., 3, 0.)
    def unexpected(*args, **kwargs):
        pytest.fail("explicit calibration must bypass self-calibration")
    monkeypatch.setattr(cross_section, "calibrate_cross_section_raw", unexpected)
    monkeypatch.setattr(cross_section, "_read_header", lambda _: {"ImagePixels": "2"})
    # Missing input reaches file I/O after choosing the explicit calibration.
    with pytest.raises(FileNotFoundError):
        cross_section.build_cross_section(Path("not_present.raw"), 1., calibration=supplied)
