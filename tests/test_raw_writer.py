import os
import shutil
import tempfile
from pathlib import Path

import numpy as np
import pytest

from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
from tof_sims_studio.core.preprocessing.crop import crop_central_fraction
from tof_sims_studio.core.preprocessing.raw_writer import write_cropped_raw


class TestWriteCroppedRaw:
    def test_rejects_same_input_and_output_without_modifying_input(
        self, sample_raw_small, tmp_path
    ):
        input_path = tmp_path / "input.raw"
        shutil.copyfile(sample_raw_small, input_path)
        original = input_path.read_bytes()

        with pytest.raises(ValueError, match="same file"):
            write_cropped_raw(input_path, input_path, mask=np.ones((256, 256), dtype=bool))

        assert input_path.read_bytes() == original

    def test_rejects_relative_absolute_alias_without_modifying_input(
        self, sample_raw_small, tmp_path, monkeypatch
    ):
        input_path = tmp_path / "input.raw"
        shutil.copyfile(sample_raw_small, input_path)
        original = input_path.read_bytes()
        monkeypatch.chdir(tmp_path)

        with pytest.raises(ValueError, match="same file"):
            write_cropped_raw(
                Path("input.raw"),
                input_path.resolve(),
                mask=np.ones((256, 256), dtype=bool),
            )

        assert input_path.read_bytes() == original

    def test_rejects_hardlink_alias_without_modifying_input(
        self, sample_raw_small, tmp_path
    ):
        input_path = tmp_path / "input.raw"
        output_path = tmp_path / "alias.raw"
        shutil.copyfile(sample_raw_small, input_path)
        os.link(input_path, output_path)
        original = input_path.read_bytes()

        with pytest.raises(ValueError, match="same file"):
            write_cropped_raw(
                input_path,
                output_path,
                mask=np.ones((256, 256), dtype=bool),
            )

        assert input_path.read_bytes() == original

    def test_rejects_symlink_alias_without_modifying_input(
        self, sample_raw_small, tmp_path
    ):
        input_path = tmp_path / "input.raw"
        output_path = tmp_path / "alias.raw"
        shutil.copyfile(sample_raw_small, input_path)
        try:
            output_path.symlink_to(input_path)
        except OSError as exc:
            pytest.skip(f"Symlink creation is unavailable: {exc}")
        original = input_path.read_bytes()

        with pytest.raises(ValueError, match="same file"):
            write_cropped_raw(
                input_path,
                output_path,
                mask=np.ones((256, 256), dtype=bool),
            )

        assert input_path.read_bytes() == original

    def test_output_file_created(self, sample_raw_small):
        reader = PhiRawReader()
        ds = reader.read(sample_raw_small, n_mass_bins=100)
        mask = crop_central_fraction(ds, fraction=0.8)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = os.path.join(tmpdir, "cropped.raw")
            write_cropped_raw(sample_raw_small, out_path, mask=mask)
            assert os.path.exists(out_path)
            assert os.path.getsize(out_path) == os.path.getsize(sample_raw_small)

    def test_output_header_identical(self, sample_raw_small):
        reader = PhiRawReader()
        ds = reader.read(sample_raw_small, n_mass_bins=100)
        mask = crop_central_fraction(ds, fraction=0.8)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = os.path.join(tmpdir, "cropped.raw")
            write_cropped_raw(sample_raw_small, out_path, mask=mask)

            orig_header = reader.read_header(sample_raw_small)
            new_header = reader.read_header(out_path)
            assert orig_header == new_header

    def test_cropped_file_has_fewer_events(self, sample_raw_small):
        reader = PhiRawReader()
        ds = reader.read(sample_raw_small, n_mass_bins=100)
        mask = crop_central_fraction(ds, fraction=0.5)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = os.path.join(tmpdir, "cropped.raw")
            write_cropped_raw(sample_raw_small, out_path, mask=mask)

            cropped_ds = reader.read(out_path, n_mass_bins=100)
            orig_tic = ds.get_tic_image().sum()
            cropped_tic = cropped_ds.get_tic_image().sum()
            assert cropped_tic < orig_tic
            assert cropped_tic > 0

    def test_full_mask_preserves_all(self, sample_raw_small):
        reader = PhiRawReader()
        ds = reader.read(sample_raw_small, n_mass_bins=100)
        full_mask = np.ones(ds.image_shape, dtype=bool)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = os.path.join(tmpdir, "full.raw")
            write_cropped_raw(sample_raw_small, out_path, mask=full_mask)

            full_ds = reader.read(out_path, n_mass_bins=100)
            assert full_ds.get_tic_image().sum() == ds.get_tic_image().sum()

    def test_small_mask_handles_out_of_bounds(self, sample_raw_small):
        """A mask smaller than the image should not crash on out-of-bounds pixels."""
        # Create a mask smaller than the 256x256 image
        small_mask = np.zeros((128, 128), dtype=bool)
        small_mask[:64, :64] = True

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = os.path.join(tmpdir, "small_mask.raw")
            write_cropped_raw(sample_raw_small, out_path, mask=small_mask)
            assert os.path.exists(out_path)
            assert os.path.getsize(out_path) == os.path.getsize(sample_raw_small)
