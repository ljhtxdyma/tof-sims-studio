import struct

import pytest

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.data_model import MassCalibration
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader


def _write_marker_depth_raw(path, cycle_masses):
    header = "\n".join(
        [
            "Acquire Type=Phased Profile",
            "Polarity=Positive",
            f"Cycles={len(cycle_masses)}",
            "Raster Resolution=4",
            "SystemEx=nanoTOF3+",
            "Start Mass (amu)=0.0",
            "End Mass (amu)=4.0",
            "MassCalSlopeInUSecPerSqrtAMU=1.0",
            "MassCalInterceptInUSec=0.0",
            "Ion Species=Bi",
        ]
    ).encode("ascii")
    header = header + b"\x00" * (HEADER_SIZE - len(header))
    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)

    records = bytearray()
    for cycle_index, masses in enumerate(cycle_masses):
        if cycle_index > 0:
            records.extend(struct.pack("<II", 0x01 << 26, 0))
        for offset, mass in enumerate(masses):
            tick = int(calibration.mass_to_time_ticks(mass))
            time_word = (0x20 << 26) | (tick & 0x03FF_FFFF)
            pixel_word = (cycle_index << 11) | offset
            records.extend(struct.pack("<II", time_word, pixel_word))

    path.write_bytes(header + bytes(records))
    return path


class TestPhiRawReader:
    def test_supports_raw_extension(self, project_root):
        reader = PhiRawReader()
        raw_file = project_root / "project" / "009_TOF_Pos_Sample_led-Sapphire.raw"
        assert reader.supports(raw_file)

    def test_does_not_support_other_extensions(self, project_root):
        reader = PhiRawReader()
        assert not reader.supports(project_root / "some_file.txt")
        assert not reader.supports(project_root / "some_file.ita")

    def test_read_header_from_small_file(self, sample_raw_small):
        reader = PhiRawReader()
        header = reader.read_header(sample_raw_small)
        # PHI nanoTOF uses "Raster Resolution" for pixel count
        assert header["Raster Resolution"] == "256"
        assert "MassCalSlopeInUSecPerSqrtAMU" in header

    def test_read_small_raw_file(self, sample_raw_small):
        reader = PhiRawReader()
        dataset = reader.read(sample_raw_small, n_mass_bins=500)

        assert dataset.metadata.instrument == "nanoTOF3+"
        assert dataset.metadata.polarity == "Positive"
        assert dataset.metadata.image_shape == (256, 256)
        assert dataset.mass_axis is not None
        assert dataset.spectra_cube is not None
        assert dataset.spectra_cube.shape[0] == 1  # single cycle
        assert dataset.spectra_cube.shape[1] == 256
        assert dataset.spectra_cube.shape[2] == 256
        assert dataset.spectra_cube.shape[3] == 500
        assert dataset.spectra_cube.sum() > 0

    def test_get_tic_image(self, sample_raw_small):
        reader = PhiRawReader()
        dataset = reader.read(sample_raw_small, n_mass_bins=500)
        tic = dataset.get_tic_image()
        assert tic.shape == (256, 256)
        assert tic.sum() > 0

    def test_get_ion_image(self, sample_raw_small):
        reader = PhiRawReader()
        dataset = reader.read(sample_raw_small, n_mass_bins=500)
        img = dataset.get_ion_image(mass=23.0, tolerance=0.5)
        assert img.shape == (256, 256)

    def test_single_spectrum_rejects_dense_cube_over_memory_limit(
        self, monkeypatch, sample_raw_small
    ):
        monkeypatch.setattr(
            "tof_sims_studio.core.io.phi_raw_reader._MAX_FULL_SPECTRUM_CUBE_BYTES",
            1,
        )

        with pytest.raises(ValueError, match="streaming total-spectrum pipeline"):
            PhiRawReader().read(sample_raw_small, n_mass_bins=10)

    def test_read_depth_profile_uses_unambiguous_cycle_markers(self, tmp_path):
        raw_path = _write_marker_depth_raw(
            tmp_path / "depth.raw",
            [
                [1.0, 2.0],
                [2.0],
            ],
        )

        dataset = PhiRawReader().read(raw_path, n_mass_bins=40)

        assert dataset.spectra_cube.shape == (2, 4, 4, 40)
        assert dataset.spectra_cube[0].sum() == 2
        assert dataset.spectra_cube[1].sum() == 1

    def test_read_real_depth_profile_rejects_large_full_cube(self, sample_raw_large):
        with pytest.raises(ValueError, match="in-memory reader limit"):
            PhiRawReader().read(sample_raw_large, n_mass_bins=40)

    def test_read_real_depth_profile_rejects_ambiguous_cycle_markers(self, sample_raw_large):
        with pytest.raises(ValueError, match="cycle markers are ambiguous"):
            PhiRawReader().read(sample_raw_large, n_mass_bins=1)


def test_phi_raw_reader_rejects_unapproved_modules(monkeypatch, sample_raw_small):
    monkeypatch.setattr(
        "tof_sims_studio.core.io.phi_raw_reader.require_modules_approved_for_new_pipeline",
        lambda module_names, **_kwargs: (_ for _ in ()).throw(
            ValueError("module gate denied")
        ),
    )

    reader = PhiRawReader()

    with pytest.raises(ValueError, match="module gate denied"):
        reader.read(sample_raw_small, n_mass_bins=500)
