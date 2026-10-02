"""TOF-DR-style pixel binning (Bin 2/4/8)."""
import numpy as np
import pytest

from tof_sims_studio.core.imaging.operations import bin_image


# -- core ---------------------------------------------------------------------


def test_bin_image_block_sums_and_conserves_counts():
    image = np.arange(16, dtype=float).reshape(4, 4)

    binned = bin_image(image, 2)

    assert binned.shape == (2, 2)
    assert binned[0, 0] == 0 + 1 + 4 + 5
    assert binned[1, 1] == 10 + 11 + 14 + 15
    assert binned.sum() == image.sum()


def test_bin_image_crops_incomplete_edge_blocks():
    image = np.ones((5, 7))

    binned = bin_image(image, 2)

    assert binned.shape == (2, 3)  # 5→4, 7→6
    assert binned.sum() == 24.0


def test_bin_image_rejects_bad_inputs():
    with pytest.raises(ValueError, match=">= 2"):
        bin_image(np.ones((4, 4)), 1)
    with pytest.raises(ValueError, match="2D"):
        bin_image(np.ones((4, 4, 3)), 2)
    with pytest.raises(ValueError, match="smaller"):
        bin_image(np.ones((2, 2)), 8)
