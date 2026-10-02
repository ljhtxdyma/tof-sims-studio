"""Tests for interactive spectral tools: mass calculator, isotope overlay,
total-spectrum extraction, and the Compound ID wrapper."""
import numpy as np
import pytest

from tof_sims_studio.core.annotation.formula import formula_mass
from tof_sims_studio.core.annotation.tools import (
    IsotopeOverlayMarker,
    MassCalculation,
    compound_id_matches,
    dataset_total_spectrum,
    isotope_overlay,
    mass_calculator,
)


def _make_dataset(cube, mass_axis):
    from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

    meta = DatasetMetadata(
        source_path="/tmp/test.raw", instrument="test", polarity="Positive",
        pixel_size_um=1.0, image_shape=(cube.shape[1], cube.shape[2]),
        mass_range_amu=(float(mass_axis[0]), float(mass_axis[-1])),
        n_cycles=cube.shape[0], is_depth_profile=False, raw_metadata={},
    )
    return SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)


class TestMassCalculator:
    def test_returns_composition_and_exact_mass(self):
        result = mass_calculator("C2H5O")
        assert isinstance(result, MassCalculation)
        assert result.composition == {"C": 2, "H": 5, "O": 1}
        assert result.exact_mass == pytest.approx(formula_mass("C2H5O"), abs=1e-6)

    def test_empty_formula_raises(self):
        with pytest.raises(ValueError):
            mass_calculator("   ")


class TestIsotopeOverlay:
    def test_gallium_pattern_includes_base_and_satellite(self):
        markers = isotope_overlay("Ga")
        assert all(isinstance(m, IsotopeOverlayMarker) for m in markers)
        # Sorted ascending by mass, base peak first at full relative intensity.
        masses = [m.mass for m in markers]
        assert masses == sorted(masses)
        assert markers[0].mass == pytest.approx(68.9256, abs=1e-3)
        assert markers[0].relative_intensity == pytest.approx(1.0, abs=1e-6)
        # 71Ga satellite ~2 Da heavier at ~66% of base.
        assert markers[-1].mass == pytest.approx(70.9246, abs=2e-3)
        assert markers[-1].relative_intensity == pytest.approx(0.661, abs=0.02)

    def test_min_relative_intensity_filters_weak_peaks(self):
        markers = isotope_overlay("Ga", min_relative_intensity=0.9)
        # Only the base peak survives a 0.9 threshold.
        assert len(markers) == 1


class TestDatasetTotalSpectrum:
    def test_total_is_pixel_sum(self):
        cube = np.arange(1 * 3 * 3 * 5, dtype=float).reshape(1, 3, 3, 5)
        mass_axis = np.linspace(2.0, 100.0, 5)
        ds = _make_dataset(cube, mass_axis)
        axis, total = dataset_total_spectrum(ds)
        assert np.array_equal(axis, mass_axis)
        assert np.array_equal(total, cube[0].sum(axis=(0, 1)))


class TestCompoundIdMatches:
    def test_zero_spectrum_returns_empty(self):
        axis = np.linspace(2.0, 100.0, 50)
        spectrum = np.zeros_like(axis)
        assert compound_id_matches(axis, spectrum, polarity="Positive") == ()
