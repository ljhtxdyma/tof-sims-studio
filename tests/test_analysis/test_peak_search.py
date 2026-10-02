"""Tests for peak search algorithm."""
import numpy as np

from tof_sims_studio.core.analysis.peak_search import (
    find_peaks,
    find_peaks_in_spectrum,
)


np.random.seed(42)  # deterministic test fixtures

class TestFindPeaksInSpectrum:
    def test_finds_obvious_peaks(self):
        """Should find peaks above the noise floor."""
        mass_axis = np.linspace(2.0, 100.0, 5000)
        spectrum = np.random.normal(10, 2, size=5000)
        # Add three obvious peaks
        spectrum[500] = 500
        spectrum[2000] = 800
        spectrum[3500] = 300

        peaks = find_peaks_in_spectrum(mass_axis, spectrum, min_height=50)
        assert len(peaks) == 3
        masses = [p["mass"] for p in peaks]
        assert mass_axis[500] in masses
        assert mass_axis[2000] in masses
        assert mass_axis[3500] in masses

    def test_min_height_filters_noise(self):
        """Peaks below min_height should be excluded."""
        mass_axis = np.linspace(2.0, 100.0, 1000)
        spectrum = np.ones(1000) * 5
        spectrum[100] = 50
        spectrum[500] = 10  # below threshold

        peaks = find_peaks_in_spectrum(mass_axis, spectrum, min_height=20)
        assert len(peaks) == 1
        assert peaks[0]["intensity"] == 50

    def test_no_peaks_returns_empty(self):
        """Flat spectrum should return no peaks."""
        mass_axis = np.linspace(2.0, 100.0, 1000)
        spectrum = np.ones(1000) * 5

        peaks = find_peaks_in_spectrum(mass_axis, spectrum, min_height=50)
        assert len(peaks) == 0

    def test_peak_has_mass_and_intensity(self):
        """Each peak result should have mass and intensity."""
        mass_axis = np.linspace(2.0, 100.0, 1000)
        spectrum = np.zeros(1000)
        spectrum[500] = 100

        peaks = find_peaks_in_spectrum(mass_axis, spectrum, min_height=50)
        assert len(peaks) == 1
        assert "mass" in peaks[0]
        assert "intensity" in peaks[0]
        assert "index" in peaks[0]
        assert peaks[0]["intensity"] == 100


class TestFindPeaks:
    def test_find_peaks_on_dataset(self, sample_raw_small):
        """Find peaks in the total spectrum of a real dataset."""
        from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader

        reader = PhiRawReader()
        ds = reader.read(sample_raw_small, n_mass_bins=500)
        peaks = find_peaks(ds, min_height_fraction=0.01)
        assert len(peaks) > 0
        for p in peaks:
            assert p["mass"] > 0
            assert p["intensity"] > 0
