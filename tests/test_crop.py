import numpy as np
import pytest

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.preprocessing.crop import (
    crop_rectangle,
    crop_circle,
    crop_central_fraction,
    crop_polygon,
    apply_mask_to_dataset,
)


@pytest.fixture
def small_dataset():
    meta = DatasetMetadata(
        source_path="/tmp/test.raw",
        instrument="nanoTOF3+",
        polarity="Positive",
        pixel_size_um=2.34,
        image_shape=(10, 10),
        mass_range_amu=(2.0, 50.0),
        n_cycles=1,
        is_depth_profile=False,
        raw_metadata={},
    )
    cube = np.ones((1, 10, 10, 5), dtype=np.int64)
    cube[0, 3:7, 3:7, :] = 10
    mass_axis = np.linspace(2.0, 50.0, 5)
    return SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)


class TestCropRectangle:
    def test_rectangle_mask_shape(self, small_dataset):
        mask = crop_rectangle(small_dataset, x0=2, x1=8, y0=2, y1=8)
        assert mask.shape == (10, 10)
        assert mask.dtype == bool
        assert mask.sum() == 36

    def test_rectangle_applied_to_dataset(self, small_dataset):
        cropped = apply_mask_to_dataset(small_dataset, crop_rectangle(small_dataset, x0=2, x1=8, y0=2, y1=8))
        assert cropped.spectra_cube[0, 0, 0, :].sum() == 0
        assert cropped.spectra_cube[0, 5, 5, :].sum() > 0

    def test_full_rectangle_keeps_all(self, small_dataset):
        mask = crop_rectangle(small_dataset, x0=0, x1=10, y0=0, y1=10)
        assert mask.all()


class TestCropCircle:
    def test_circle_mask(self, small_dataset):
        mask = crop_circle(small_dataset, cx=5, cy=5, radius=3)
        assert mask.shape == (10, 10)
        assert mask[5, 5]
        assert not mask[0, 0]

    def test_circle_area_reasonable(self, small_dataset):
        mask = crop_circle(small_dataset, cx=5, cy=5, radius=3)
        assert 20 < mask.sum() < 35


class TestCropCentralFraction:
    def test_80_percent(self, small_dataset):
        mask = crop_central_fraction(small_dataset, fraction=0.8)
        assert mask.shape == (10, 10)
        assert mask.sum() == 64

    def test_100_percent_keeps_all(self, small_dataset):
        mask = crop_central_fraction(small_dataset, fraction=1.0)
        assert mask.all()


class TestCropPolygon:
    def test_triangle_mask(self, small_dataset):
        vertices = [(2, 2), (8, 2), (5, 8)]
        mask = crop_polygon(small_dataset, vertices=vertices)
        assert mask.shape == (10, 10)
        assert mask[2, 5]
        assert not mask[0, 0]


class TestApplyMaskToDataset:
    def test_returns_new_dataset(self, small_dataset):
        mask = crop_rectangle(small_dataset, x0=0, x1=5, y0=0, y1=5)
        result = apply_mask_to_dataset(small_dataset, mask)
        assert result is not small_dataset
        assert result.spectra_cube is not small_dataset.spectra_cube

    def test_original_unchanged(self, small_dataset):
        original_sum = small_dataset.spectra_cube.sum()
        mask = crop_rectangle(small_dataset, x0=0, x1=5, y0=0, y1=5)
        apply_mask_to_dataset(small_dataset, mask)
        assert small_dataset.spectra_cube.sum() == original_sum


class TestCropMaskFromOptions:
    def test_rectangle_options(self, small_dataset):
        from tof_sims_studio.core.preprocessing.crop import crop_mask_from_options

        mask = crop_mask_from_options(
            small_dataset, {"mode": "rectangle", "x0": 2, "x1": 8, "y0": 2, "y1": 8}
        )
        assert mask.sum() == 36

    def test_rectangle_options_reject_inverted_bounds(self, small_dataset):
        from tof_sims_studio.core.preprocessing.crop import crop_mask_from_options

        with pytest.raises(ValueError, match="x1 > x0"):
            crop_mask_from_options(
                small_dataset, {"mode": "rectangle", "x0": 8, "x1": 2, "y0": 0, "y1": 1}
            )

    def test_circle_options(self, small_dataset):
        from tof_sims_studio.core.preprocessing.crop import crop_mask_from_options

        mask = crop_mask_from_options(
            small_dataset, {"mode": "circle", "cx": 5, "cy": 5, "radius": 2}
        )
        assert mask[5, 5]
        assert not mask[0, 0]

    def test_central_fraction_options(self, small_dataset):
        from tof_sims_studio.core.preprocessing.crop import crop_mask_from_options

        mask = crop_mask_from_options(small_dataset, {"mode": "central_fraction", "fraction": 0.6})
        assert mask.sum() == 36

    def test_unknown_mode_rejected(self, small_dataset):
        from tof_sims_studio.core.preprocessing.crop import crop_mask_from_options

        with pytest.raises(ValueError, match="Unsupported crop mode"):
            crop_mask_from_options(small_dataset, {"mode": "spiral"})


class TestCropParametersForRecord:
    def test_rectangle_parameters(self):
        from tof_sims_studio.core.preprocessing.crop import crop_parameters_for_record

        params = crop_parameters_for_record(
            {"mode": "rectangle", "x0": 1, "x1": 9, "y0": 2, "y1": 8}
        )
        assert params == {
            "Mode": "rectangle",
            "X start (px)": 1,
            "X end (px)": 9,
            "Y start (px)": 2,
            "Y end (px)": 8,
        }

    def test_circle_parameters_with_output_path(self):
        from tof_sims_studio.core.preprocessing.crop import crop_parameters_for_record

        params = crop_parameters_for_record(
            {"mode": "circle", "cx": 4, "cy": 5, "radius": 3, "output_path": "out.raw"}
        )
        assert params == {
            "Mode": "circle",
            "Center X (px)": 4,
            "Center Y (px)": 5,
            "Radius (px)": 3,
            "Cropped RAW output": "out.raw",
        }

    def test_central_fraction_parameters(self):
        from tof_sims_studio.core.preprocessing.crop import crop_parameters_for_record

        params = crop_parameters_for_record({"mode": "central_fraction", "fraction": 0.75})
        assert params == {"Mode": "central_fraction", "Central fraction": 0.75}
