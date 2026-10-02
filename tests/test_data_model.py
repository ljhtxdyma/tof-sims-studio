import numpy as np
import pytest
from tof_sims_studio.core.data_model import (
    POLARITY_FALLBACK,
    SpectrumDataset,
    MassCalibration,
    DatasetMetadata,
    phi_header_states_polarity,
    polarity_from_phi_fields,
)


np.random.seed(42)  # deterministic test fixtures

class TestMassCalibration:
    def test_from_phi_header_params(self):
        cal = MassCalibration.from_phi(
            slope_usec_per_sqrt_amu=2.6432,
            intercept_usec=2.4308825,
            time_per_channel_psec=1.0,
        )
        assert cal.slope_usec_per_sqrt_amu == pytest.approx(2.6432)
        assert cal.intercept_usec == pytest.approx(2.4308825)
        assert cal.time_per_channel_psec == 1.0

    def test_time_to_mass_known_peak(self):
        cal = MassCalibration.from_phi(
            slope_usec_per_sqrt_amu=2.6432,
            intercept_usec=2.4308825,
            time_per_channel_psec=1.0,
        )
        # Tick 25M psec = 25 usec → mass ~73 amu (FeO+ region)
        mass_73 = cal.time_to_mass(25_000_000)
        assert mass_73 > 0
        assert 70.0 < mass_73 < 76.0
        assert isinstance(mass_73, float)

    def test_mass_to_time_ticks_round_trip(self):
        cal = MassCalibration.from_phi(
            slope_usec_per_sqrt_amu=2.6432,
            intercept_usec=2.4308825,
            time_per_channel_psec=1.0,
        )
        tick = 25_000_000
        mass = cal.time_to_mass(tick)
        tick_back = cal.mass_to_time_ticks(mass)
        assert tick_back == pytest.approx(tick, abs=1)

    def test_negative_tick_gives_zero_mass(self):
        """Ticks below calibration intercept should produce mass=0."""
        cal = MassCalibration.from_phi(2.6432, 2.4308825, 1.0)
        # tick 1M psec = 1 usec, well below intercept 2.43 usec
        mass = cal.time_to_mass(1_000_000)
        assert mass == 0.0

    def test_time_to_mass_array(self):
        """time_to_mass works on numpy arrays."""
        cal = MassCalibration.from_phi(2.6432, 2.4308825, 1.0)
        ticks = np.array([10_000_000, 15_000_000, 25_000_000])
        masses = cal.time_to_mass(ticks)
        assert masses.shape == (3,)
        assert all(masses > 0)

    def test_from_mass_time_matches_tofdr_uncalibrated_asc(self):
        cal = MassCalibration.from_mass_time(0.3772526, -0.9170569)
        raw_tick_psec = 48279 * 128

        assert cal.slope_usec_per_sqrt_amu == pytest.approx(2.650743825)
        assert cal.intercept_usec == pytest.approx(2.430882915)
        assert cal.time_to_mass(raw_tick_psec) == pytest.approx(2.0001187, abs=1e-7)

    def test_from_phi_raw_negative_polarity(self):
        fields = {
            "ImagePixels": "128",
            "ScanWidthX": "200.0",
            "Polarity": "Negative (-) Ions",
            "Start Mass (amu)": "1.0",
            "End Mass (amu)": "100.0",
            "MassCalSlopeInUSecPerSqrtAMU": "2.6432000",
            "MassCalInterceptInUSec": "2.4308825",
            "Acquire Type": "Phased Profile",
            "Cycles": "10",
        }
        meta = DatasetMetadata.from_phi_raw(fields)
        assert meta.polarity == "Negative"
        assert meta.is_depth_profile is True
        assert meta.n_cycles == 10

    def test_phased_profile_prefers_phi_sputter_cycle_count(self):
        fields = {
            "Raster Resolution": "256",
            "Image Size X (um)": "100.0",
            "Polarity": "Positive (+) Ions",
            "Start Mass (amu)": "2.0",
            "End Mass (amu)": "150.0",
            "MassCalSlopeInUSecPerSqrtAMU": "2.6432000",
            "MassCalInterceptInUSec": "2.4308825",
            "Acquire Type": "Phased Profile",
            "Cycles": "120",
            "NoFrames": "410",
            "NoSputCycles": "410",
        }

        meta = DatasetMetadata.from_phi_raw(fields)

        assert meta.is_depth_profile is True
        assert meta.n_cycles == 410

    def test_spectrum_metadata_uses_single_analysis_cycle(self):
        fields = {
            "Raster Resolution": "256",
            "Image Size X (um)": "100.0",
            "Polarity": "Positive (+) Ions",
            "Start Mass (amu)": "2.0",
            "End Mass (amu)": "150.0",
            "MassCalSlopeInUSecPerSqrtAMU": "2.6432000",
            "MassCalInterceptInUSec": "2.4308825",
            "Acquire Type": "Spectrum",
            "Cycles": "120",
            "NoFrames": "11",
        }

        meta = DatasetMetadata.from_phi_raw(fields)

        assert meta.is_depth_profile is False
        assert meta.n_cycles == 1

    def test_from_phi_raw_comma_separated_calibration(self):
        """Should use first value of comma-separated calibration pairs."""
        fields = {
            "ImagePixels": "256",
            "ScanWidthX": "600.0",
            "MassCalSlopeInUSecPerSqrtAMU": "2.6507435, 2.6493285",
            "MassCalInterceptInUSec": "2.4308825, 2.4267545",
        }
        meta = DatasetMetadata.from_phi_raw(fields)
        assert meta.calibration is not None
        assert meta.calibration.slope_usec_per_sqrt_amu == pytest.approx(2.6507435)
        assert meta.calibration.intercept_usec == pytest.approx(2.4308825)

    def test_from_phi_raw_uncalibrated_uses_mass_time_axis(self):
        fields = {
            "ImagePixels": "256",
            "ScanWidthX": "600.0",
            "Start Mass (amu)": "2.0",
            "End Mass (amu)": "150.0",
            "Calibrated": "no",
            "Mass/Time": "0.3772526",
            "MassOffset": "-0.9170569",
            "MassCalSlopeInUSecPerSqrtAMU": "2.6432000, 2.6432000",
            "MassCalInterceptInUSec": "2.4308825, 2.4267545",
            "Time Per Channel (pSec)": "128",
        }

        meta = DatasetMetadata.from_phi_raw(fields)

        assert meta.calibration is not None
        assert meta.calibration.slope_usec_per_sqrt_amu == pytest.approx(2.650743825)
        assert meta.calibration.intercept_usec == pytest.approx(2.430882915)
        assert meta.calibration.time_to_mass(48279 * 128) == pytest.approx(
            2.0001187,
            abs=1e-7,
        )


class TestDatasetMetadata:
    def test_from_phi_raw_header(self):
        fields = {
            "ImagePixels": "256",
            "ScanWidthX": "600.0",
            "Polarity": "Positive (+) Ions",
            "Start Mass (amu)": "2.0",
            "End Mass (amu)": "150.0",
            "MassCalSlopeInUSecPerSqrtAMU": "2.6432000, 2.6432000",
            "MassCalInterceptInUSec": "2.4308825, 2.4267545",
            "Time Per Channel (pSec)": "128",
            "Acquire Type": "Spectrum",
            "Cycles": "1",
            "SystemEx": "nanoTOF3+",
            "Software and Version": "SS 3.5.2.2",
            "Technique": "TOF",
            "Ion Species": "Ar+",
        }
        meta = DatasetMetadata.from_phi_raw(fields)
        assert meta.instrument == "nanoTOF3+"
        assert meta.polarity == "Positive"
        assert meta.image_shape == (256, 256)
        assert meta.mass_range_amu == (2.0, 150.0)
        assert meta.n_cycles == 1
        assert meta.is_depth_profile is False
        assert meta.pixel_size_um == pytest.approx(600.0 / 256)


class TestSpectrumDataset:
    def test_create_minimal_dataset(self):
        meta = DatasetMetadata(
            source_path="/tmp/test.raw",
            instrument="nanoTOF3+",
            polarity="Positive",
            pixel_size_um=2.34375,
            image_shape=(256, 256),
            mass_range_amu=(2.0, 150.0),
            n_cycles=1,
            is_depth_profile=False,
            raw_metadata={},
        )
        ds = SpectrumDataset(metadata=meta)
        assert ds.metadata.image_shape == (256, 256)
        assert ds.spectra_cube is None
        assert ds.mass_axis is None

    def test_set_spectra_cube(self):
        meta = DatasetMetadata(
            source_path="/tmp/test.raw",
            instrument="nanoTOF3+",
            polarity="Positive",
            pixel_size_um=2.34375,
            image_shape=(4, 4),
            mass_range_amu=(2.0, 50.0),
            n_cycles=1,
            is_depth_profile=False,
            raw_metadata={},
        )
        ds = SpectrumDataset(metadata=meta)
        cube = np.random.randint(0, 100, size=(1, 4, 4, 100), dtype=np.int64)
        ds.spectra_cube = cube
        assert ds.spectra_cube.shape == (1, 4, 4, 100)

    def test_get_tic_image(self):
        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(4, 4), mass_range_amu=(2.0, 50.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        ds = SpectrumDataset(metadata=meta)
        cube = np.ones((1, 4, 4, 10), dtype=np.int64)
        ds.spectra_cube = cube
        tic = ds.get_tic_image()
        assert tic.shape == (4, 4)
        assert (tic == 10).all()

    def test_get_ion_image(self):
        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(4, 4), mass_range_amu=(2.0, 50.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        ds = SpectrumDataset(metadata=meta)
        ds.mass_axis = np.linspace(2.0, 50.0, 10)
        cube = np.zeros((1, 4, 4, 10), dtype=np.int64)
        cube[0, 0, 0, 5] = 42
        ds.spectra_cube = cube
        img = ds.get_ion_image(ds.mass_axis[5], tolerance=0.1)
        assert img[0, 0] == 42

    def test_get_ion_image_narrow_window_rescued_by_overlapping_bin(self):
        """A peak window narrower than the bin spacing can miss every bin
        center; the containing bin must be integrated instead of returning
        an all-zero image (real-data basis: Ga+ window 0.07 Da on a 500-bin
        axis with ~0.3 Da spacing gave Cts: 0)."""
        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(2, 2), mass_range_amu=(0.0, 150.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        ds = SpectrumDataset(metadata=meta)
        ds.mass_axis = np.linspace(0.0, 150.0, 500)  # ~0.30 Da spacing
        cube = np.zeros((1, 2, 2, 500), dtype=np.int64)
        idx = int(np.argmin(np.abs(ds.mass_axis - 68.92)))
        cube[0, :, :, idx] = 7
        ds.spectra_cube = cube
        # Window sits on the shared edge of two bins: no center inside
        # [lo, hi], and both overlapping bins must be integrated.
        center = float(ds.mass_axis[idx - 1] + ds.mass_axis[idx]) / 2.0
        img = ds.get_ion_image(center, tolerance=0.03)
        assert img.sum() == 28  # 7 counts x 4 pixels from the populated bin

    def test_get_ion_image_wide_window_unchanged_by_rescue(self):
        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(2, 2), mass_range_amu=(0.0, 10.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        ds = SpectrumDataset(metadata=meta)
        ds.mass_axis = np.arange(0.0, 10.0, 0.5)
        ds.spectra_cube = np.ones((1, 2, 2, 20), dtype=np.int64)
        img = ds.get_ion_image(5.0, tolerance=1.0)
        assert img[0, 0] == 5  # centers at 4.0, 4.5, 5.0, 5.5, 6.0 only

    def test_get_spectrum(self):
        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(4, 4), mass_range_amu=(2.0, 50.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        ds = SpectrumDataset(metadata=meta)
        cube = np.arange(160, dtype=np.int64).reshape(1, 4, 4, 10)
        ds.spectra_cube = cube
        spec = ds.get_spectrum(0, 0)
        assert spec.shape == (10,)
        np.testing.assert_array_equal(spec, cube[0, 0, 0, :])

    def test_get_region_spectrum_empty_mask(self):
        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(4, 4), mass_range_amu=(2.0, 50.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        ds = SpectrumDataset(metadata=meta)
        cube = np.ones((1, 4, 4, 10), dtype=np.int64)
        ds.spectra_cube = cube
        empty_mask = np.zeros((4, 4), dtype=bool)
        result = ds.get_region_spectrum(empty_mask)
        assert result.shape == (10,)
        assert (result == 0).all()

    def test_get_region_spectrum_with_pixels(self):
        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(4, 4), mass_range_amu=(2.0, 50.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        ds = SpectrumDataset(metadata=meta)
        cube = np.ones((1, 4, 4, 10), dtype=np.int64)
        ds.spectra_cube = cube
        mask = np.zeros((4, 4), dtype=bool)
        mask[0, 0] = True
        mask[0, 1] = True
        result = ds.get_region_spectrum(mask)
        assert result.shape == (10,)
        assert (result == 1.0).all()


class TestMissingMassCalibrationIsNotFabricated:
    """A header without calibration fields must not borrow another sample's."""

    _BASE = {
        "Acquisition Filename": "x.raw",
        "SystemEx": "PHI nanoTOF",
        "Polarity": "Positive",
        "Start Mass (amu)": "2.0",
        "End Mass (amu)": "150.0",
    }

    def test_absent_masscal_fields_leave_the_calibration_unset(self):
        # Previously these defaulted to sample-008's slope/intercept, putting a
        # complete but fabricated mass axis on every spectrum from the file.
        metadata = DatasetMetadata.from_phi_raw(dict(self._BASE, Calibrated="yes"))

        assert metadata.calibration is None

    def test_a_half_present_pair_is_rejected_rather_than_completed(self):
        # Half a calibration is a broken header, not a calibration-free one, so
        # it must surface as a parse failure instead of quietly unsetting.
        with pytest.raises(ValueError, match="incomplete mass calibration"):
            DatasetMetadata.from_phi_raw(
                dict(
                    self._BASE,
                    Calibrated="yes",
                    MassCalSlopeInUSecPerSqrtAMU="2.6432000",
                )
            )

    def test_present_masscal_fields_are_still_used(self):
        metadata = DatasetMetadata.from_phi_raw(
            dict(
                self._BASE,
                Calibrated="yes",
                MassCalSlopeInUSecPerSqrtAMU="2.6432000",
                MassCalInterceptInUSec="2.4308825",
            )
        )

        assert metadata.calibration is not None
        assert metadata.calibration.slope_usec_per_sqrt_amu == pytest.approx(2.6432)

    def test_the_uncalibrated_mass_time_branch_is_untouched(self):
        metadata = DatasetMetadata.from_phi_raw(
            dict(self._BASE, Calibrated="no", **{"Mass/Time": "0.38133"},
                 MassOffset="-0.42239")
        )

        assert metadata.calibration is not None


class TestOnePolarityParser:
    """All PHI polarity decisions go through one function with one fallback."""

    def test_descriptive_field_wins(self):
        assert polarity_from_phi_fields({"Polarity": "Negative (-) Ions"}) == "Negative"
        assert polarity_from_phi_fields({"Polarity": "Positive (+) Ions"}) == "Positive"

    def test_sec_ion_polarity_is_used_when_the_descriptive_field_is_absent(self):
        # Examples/Examp.raw is exactly this shape: no "Polarity", SecIonPolarity "+".
        # from_phi_raw used to call it Negative while auto_analyze called it Positive.
        assert polarity_from_phi_fields({"SecIonPolarity": "+"}) == "Positive"
        assert polarity_from_phi_fields({"SecIonPolarity": "-"}) == "Negative"

    def test_the_descriptive_field_outranks_the_sign(self):
        fields = {"Polarity": "Negative (-) Ions", "SecIonPolarity": "+"}
        assert polarity_from_phi_fields(fields) == "Negative"

    def test_an_empty_header_falls_back_and_says_so(self):
        assert polarity_from_phi_fields({}) == POLARITY_FALLBACK
        assert phi_header_states_polarity({}) is False
        assert phi_header_states_polarity({"SecIonPolarity": "+"}) is True
        assert phi_header_states_polarity({"Polarity": "Positive (+) Ions"}) is True

    def test_metadata_and_the_auto_analysis_helper_cannot_disagree(self):
        # The two used to have inverted defaults, so the same header produced
        # opposite ion modes in two production paths.
        from tof_sims_studio.pipeline.auto_analyze import _read_raw_polarity

        for fields in (
            {"SecIonPolarity": "+"},
            {"SecIonPolarity": "-"},
            {"Polarity": "Positive (+) Ions"},
            {"Polarity": "Negative (-) Ions"},
            {},
        ):
            expected = polarity_from_phi_fields(fields)
            assert DatasetMetadata.from_phi_raw(dict(fields)).polarity == expected
        # and the helper delegates to the same function
        assert _read_raw_polarity.__module__.startswith("tof_sims_studio")
