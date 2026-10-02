"""End-to-end integration tests using real RAW files."""
import pytest

from tof_sims_studio.core.io import open_file


class TestEndToEnd:
    def test_open_small_raw_and_check_spectra(self, sample_raw_small):
        ds = open_file(sample_raw_small, n_mass_bins=500)

        # Metadata checks
        assert ds.metadata.instrument == "nanoTOF3+"
        assert ds.metadata.polarity == "Positive"
        assert ds.metadata.image_shape == (256, 256)
        assert ds.metadata.is_depth_profile is False

        # TIC image
        tic = ds.get_tic_image()
        assert tic.shape == (256, 256)
        assert tic.sum() > 0
        # Most pixels should have at least 1 count
        assert (tic > 0).sum() > 100

    def test_open_small_raw_ion_images(self, sample_raw_small):
        ds = open_file(sample_raw_small, n_mass_bins=1000)

        # Si+H at ~28.98 amu (common in Sapphire substrate)
        si_img = ds.get_ion_image(mass=29.0, tolerance=0.5)
        assert si_img.sum() > 0

        # Check mass axis is properly constructed
        assert ds.mass_axis[0] >= ds.metadata.mass_range_amu[0]
        assert ds.mass_axis[-1] <= ds.metadata.mass_range_amu[1]

    def test_single_pixel_spectrum(self, sample_raw_small):
        ds = open_file(sample_raw_small, n_mass_bins=500)

        # Pick a pixel with non-zero TIC
        tic = ds.get_tic_image()
        ys, xs = (tic > 0).nonzero()
        if len(xs) == 0:
            pytest.skip("No counts in file")

        spec = ds.get_spectrum(x=int(xs[0]), y=int(ys[0]))
        assert spec.shape == (500,)
        assert spec.sum() > 0
