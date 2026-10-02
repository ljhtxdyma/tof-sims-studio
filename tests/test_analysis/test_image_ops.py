"""Tests for Image Viewer operations: scalar/image math, topographic strip,
RGB overlay, and linescans."""
import numpy as np
import pytest

from tof_sims_studio.core.imaging.operations import (
    image_op,
    linescan,
    rgb_overlay,
    scalar_op,
    topographic_strip,
)


class TestScalarOps:
    def test_add_scalar(self):
        img = np.array([[1.0, 2.0], [3.0, 4.0]])
        assert np.array_equal(scalar_op(img, "add", 5), img + 5)

    def test_subtract_scalar_clamps_negative(self):
        img = np.array([[1.0, 10.0]])
        # 1 - 5 -> clamped to 0; 10 - 5 -> 5
        assert np.array_equal(scalar_op(img, "subtract", 5), np.array([[0.0, 5.0]]))

    def test_divide_scalar(self):
        img = np.array([[10.0, 20.0]])
        assert np.array_equal(scalar_op(img, "divide", 10), np.array([[1.0, 2.0]]))


class TestImageOps:
    def test_add_images(self):
        a = np.ones((2, 2))
        b = np.full((2, 2), 3.0)
        assert np.array_equal(image_op(a, b, "add"), np.full((2, 2), 4.0))

    def test_subtract_clamps_negative(self):
        a = np.array([[2.0, 8.0]])
        b = np.array([[5.0, 3.0]])
        assert np.array_equal(image_op(a, b, "subtract"), np.array([[0.0, 5.0]]))

    def test_divide_is_left_over_right_and_zero_safe(self):
        a = np.array([[10.0, 5.0]])
        b = np.array([[2.0, 0.0]])  # divide by zero -> 0
        assert np.array_equal(image_op(a, b, "divide"), np.array([[5.0, 0.0]]))


class TestTopographicStrip:
    def test_matches_official_formula(self):
        species = np.array([[4.0]])
        total = np.array([[20.0]])
        # (4-1)*(20/4)*100 / ((20-4)+1) = 1500/17
        result = topographic_strip(species, total, scale=100.0)
        assert result[0, 0] == pytest.approx(1500.0 / 17.0, rel=1e-6)

    def test_zero_species_is_zero(self):
        species = np.array([[0.0]])
        total = np.array([[20.0]])
        assert topographic_strip(species, total)[0, 0] == 0.0


class TestRgbOverlay:
    def test_shape_and_channel_mapping(self):
        red = np.array([[1.0, 0.0]])
        green = np.zeros((1, 2))
        blue = np.zeros((1, 2))
        out = rgb_overlay(red, green, blue)
        assert out.shape == (1, 2, 3)
        assert out.dtype == np.uint8
        # Brightest red pixel -> full red, no green/blue.
        assert out[0, 0, 0] == 255
        assert out[0, 0, 1] == 0
        assert out[0, 0, 2] == 0


class TestLinescan:
    def test_horizontal_line_samples_row(self):
        image = np.array([[0.0, 1.0, 2.0, 3.0, 4.0]])
        distances, intensities = linescan(image, (0, 0), (0, 4), width=1)
        assert len(intensities) == 5
        assert np.allclose(intensities, [0, 1, 2, 3, 4])
        assert distances[0] == 0.0
        assert distances[-1] == pytest.approx(4.0)
