"""Scientific bounds missed by the original happy-path integration/ROI tests."""
import itertools
from types import SimpleNamespace

import numpy as np
import pytest

from tof_sims_studio.core.analysis.peak_integration import (
    batch_integrate_peaks,
    consensus_peak_windows,
)
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.preprocessing.crop import crop_mask_from_options, crop_rectangle


def _dataset():
    return SpectrumDataset(DatasetMetadata("test.raw", "test", "Positive", 1, (10, 10),
                                           (1, 10), 1, False, {}))


@pytest.mark.parametrize("bounds", [(-10, -5, 0, 10), (15, 20, 0, 10),
                                   (0, 10, -10, -5), (0, 10, 15, 20),
                                   (8, 3, 0, 10), (0, 10, 8, 3), (-3, -8, 0, 10)])
def test_completely_outside_or_reversed_rectangle_is_empty(bounds):
    x0, x1, y0, y1 = bounds
    assert not crop_rectangle(_dataset(), x0=x0, x1=x1, y0=y0, y1=y1).any()


@pytest.mark.parametrize("bounds,expected", [((-3, 4, 0, 10), (0, 4, 0, 10)),
    ((7, 15, 0, 10), (7, 10, 0, 10)), ((0, 10, -3, 4), (0, 10, 0, 4)),
    ((0, 10, 7, 15), (0, 10, 7, 10))])
def test_partially_outside_rectangle_clips_each_edge(bounds, expected):
    x0, x1, y0, y1 = bounds
    actual = crop_rectangle(_dataset(), x0=x0, x1=x1, y0=y0, y1=y1)
    wanted = np.zeros((10, 10), dtype=bool)
    a, b, c, d = expected
    wanted[c:d, a:b] = True
    np.testing.assert_array_equal(actual, wanted)


def test_ui_crop_options_keep_geometric_bounds_without_numpy_wrapping():
    actual = crop_mask_from_options(_dataset(), {
        "mode": "rectangle", "x0": -10, "x1": -5, "y0": 0, "y1": 10,
    })
    assert not actual.any()


@pytest.mark.parametrize("masses,tolerance", [([10, 10.4, 10.6], .25),
    ([10, 10, 10, 10.45], .25), ([1, 1.02, 1.039, 1.05, 1.07], .02),
    ([.1, .2, .3, .4, .5], .1)])
def test_consensus_covers_every_input_without_expanding_window_width(masses, tolerance):
    windows = consensus_peak_windows(masses, tolerance=tolerance)
    assert all(any(w.low <= mass <= w.high for w in windows) for mass in masses)
    assert all(w.high - w.low == pytest.approx(2 * tolerance) for w in windows)
    for permutation in itertools.permutations(masses[:4]):
        reordered = [*permutation, *masses[4:]]
        assert consensus_peak_windows(reordered, tolerance=tolerance) == windows


@pytest.mark.parametrize("tolerance", [0, -1, np.nan, np.inf])
def test_consensus_rejects_invalid_tolerance(tolerance):
    with pytest.raises(ValueError, match="tolerance"):
        consensus_peak_windows([10, 11], tolerance=tolerance)


@pytest.mark.parametrize("mass", [np.nan, np.inf, -np.inf])
def test_consensus_rejects_nonfinite_masses(mass):
    with pytest.raises(ValueError, match="masses"):
        consensus_peak_windows([10, mass], tolerance=.2)


@pytest.mark.parametrize("explicit", [False, True])
def test_single_bin_image_has_no_invented_bucket_width_or_index_error(explicit):
    dataset = _dataset()
    dataset.metadata.image_shape = (1, 2)
    dataset.mass_axis = np.array([5.0])
    dataset.spectra_cube = np.array([[[[3], [7]]]])
    inside = {"mass_bounds": (4.9, 5.1)} if explicit else {}
    outside = {"mass_bounds": (8.9, 9.1)} if explicit else {}
    np.testing.assert_array_equal(dataset.get_ion_image(5.0, tolerance=.1, **inside), [[3, 7]])
    np.testing.assert_array_equal(dataset.get_ion_image(9.0, tolerance=.1, **outside), [[0, 0]])


def test_multiple_bin_image_keeps_existing_overlap_fallback():
    dataset = _dataset()
    dataset.metadata.image_shape = (1, 1)
    dataset.mass_axis = np.array([1., 2., 3.])
    dataset.spectra_cube = np.array([[[[3, 7, 9]]]])
    np.testing.assert_array_equal(dataset.get_ion_image(1.6, tolerance=.05), [[7]])


def test_consensus_label_precision_retains_distinct_integral_columns():
    windows = consensus_peak_windows([1.0001, 1.0004, 27.0], tolerance=.00001)
    labels = [window.label for window in windows]
    assert len(labels) == len(set(labels))
    assert labels[-1] == "m/z 27.000"
    spectrum = SimpleNamespace(mass_axis=np.array([1.0001, 1.0004, 27.]),
                               intensity=np.array([3., 7., 11.]))
    table = batch_integrate_peaks(["sample.raw"], windows, summarizer=lambda _: spectrum)
    assert [table.rows[0][label] for label in table.peak_labels] == [3., 7., 11.]


def test_consensus_labels_remain_unique_across_initial_rounding_groups():
    masses = [1.00049, 1.000499, 1.000501, 1.00051]
    windows = consensus_peak_windows(masses, tolerance=1e-7)
    assert len({w.label for w in windows}) == 4
    spectrum = SimpleNamespace(mass_axis=np.array(masses), intensity=np.array([3., 7., 11., 17.]))
    table = batch_integrate_peaks(["sample.raw"], windows, summarizer=lambda _: spectrum)
    assert [table.rows[0][label] for label in table.peak_labels] == [3., 7., 11., 17.]
    assert consensus_peak_windows(masses[::-1], tolerance=1e-7) == windows
