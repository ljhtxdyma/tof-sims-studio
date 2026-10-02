"""Tests for the imzML reader."""
from pathlib import Path

import numpy as np
import pytest

from tof_sims_studio.core.io.imzml_reader import ImzMLReader
from tof_sims_studio.core.io.registry import get_readers


class TestImzMLReaderRegistration:
    def test_reader_is_registered(self):
        readers = get_readers()
        reader_classes = [r.__name__ for r in readers]
        assert "ImzMLReader" in reader_classes

    def test_supports_imzml_extension(self):
        reader = ImzMLReader()
        assert reader.supports(Path("test.imzML"))
        assert reader.supports(Path("test.imzml"))
        assert not reader.supports(Path("test.raw"))

    def test_file_extensions(self):
        assert ".imzml" in ImzMLReader.file_extensions()


class TestImzMLReaderRead:
    """Test with a synthetic 2×2 imzML + .ibd pair (continuous mode)."""

    @pytest.fixture
    def synthetic_imzml(self, tmp_path):
        """Create a minimal valid imzML + .ibd pair."""
        mz = np.array([10.0, 20.0, 30.0, 40.0], dtype=np.float32)
        pixels = [
            (0, 0, np.array([100, 200, 300, 400], dtype=np.float32)),
            (1, 0, np.array([10, 20, 30, 40], dtype=np.float32)),
            (0, 1, np.array([50, 60, 70, 80], dtype=np.float32)),
            (1, 1, np.array([90, 100, 110, 120], dtype=np.float32)),
        ]
        n_mz = len(mz)

        # Build .ibd binary: mz array (shared) followed by intensities per pixel.
        ibd_data = bytearray()
        mz_offset = 0
        ibd_data.extend(mz.tobytes())
        int_offsets = []
        for _x, _y, intensities in pixels:
            int_offsets.append(len(ibd_data))
            ibd_data.extend(intensities.tobytes())
        ibd_path = tmp_path / "test.ibd"
        ibd_path.write_bytes(bytes(ibd_data))

        # Build .imzML XML.
        ns = "http://psi.hupo.org/ms/mzml"
        xml_parts = [
            '<?xml version="1.0"?>',
            f'<mzML xmlns="{ns}" version="1.1">',
            "  <run>",
            f'    <spectrumList count="{len(pixels)}">',
        ]
        for i, (x, y, intensities) in enumerate(pixels):
            mz_off = mz_offset
            int_off = int_offsets[i]
            byte_len = n_mz * 4  # float32
            xml_parts.append(f"""
            <spectrum id="spectrum={i}" defaultArrayLength="{n_mz}">
              <cvParam name="ms level" value="1"/>
              <scanList>
                <scan>
                  <cvParam name="position x" value="{x}"/>
                  <cvParam name="position y" value="{y}"/>
                </scan>
              </scanList>
              <binaryDataArrayList count="2">
                <binaryDataArray encodedLength="{byte_len}">
                  <cvParam name="m/z array"/>
                  <cvParam name="32-bit float"/>
                  <binary>{mz_off}</binary>
                </binaryDataArray>
                <binaryDataArray encodedLength="{byte_len}">
                  <cvParam name="intensity array"/>
                  <cvParam name="32-bit float"/>
                  <binary>{int_off}</binary>
                </binaryDataArray>
              </binaryDataArrayList>
            </spectrum>""")
        xml_parts.append("  </spectrumList>\n  </run>\n</mzML>")

        imzml_path = tmp_path / "test.imzML"
        imzml_path.write_text("\n".join(xml_parts), encoding="utf-8")
        return imzml_path

    def test_reads_synthetic_imzml(self, synthetic_imzml):
        reader = ImzMLReader()
        dataset = reader.read(synthetic_imzml)
        assert dataset is not None
        assert dataset.spectra_cube is not None
        assert dataset.mass_axis is not None
        assert dataset.metadata.image_shape == (2, 2)
        # The mass axis should match the synthetic one.
        assert dataset.mass_axis.size == 4


def _write_imzml(tmp_path, mz, pixels, *, mz_bits=32, int_bits=32, declared_len=None):
    """Write a minimal continuous-mode imzML + .ibd pair.

    ``pixels`` is a list of (x, y, intensity_array). ``declared_len`` overrides the
    per-spectrum defaultArrayLength so a length mismatch can be simulated.
    """
    ibd = bytearray()
    ibd.extend(mz.tobytes())
    int_offsets = []
    for _x, _y, values in pixels:
        int_offsets.append(len(ibd))
        ibd.extend(values.tobytes())
    (tmp_path / "test.ibd").write_bytes(bytes(ibd))

    ns = "http://psi.hupo.org/ms/mzml"
    parts = [
        '<?xml version="1.0"?>',
        f'<mzML xmlns="{ns}" version="1.1">',
        "  <run>",
        f'    <spectrumList count="{len(pixels)}">',
    ]
    for i, (x, y, values) in enumerate(pixels):
        length = declared_len if declared_len is not None else values.size
        parts.append(f"""
        <spectrum id="spectrum={i}" defaultArrayLength="{length}">
          <scanList>
            <scan>
              <cvParam name="position x" value="{x}"/>
              <cvParam name="position y" value="{y}"/>
            </scan>
          </scanList>
          <binaryDataArrayList count="2">
            <binaryDataArray>
              <cvParam name="m/z array"/>
              <cvParam name="{mz_bits}-bit float"/>
              <binary>0</binary>
            </binaryDataArray>
            <binaryDataArray>
              <cvParam name="intensity array"/>
              <cvParam name="{int_bits}-bit float"/>
              <binary>{int_offsets[i]}</binary>
            </binaryDataArray>
          </binaryDataArrayList>
        </spectrum>""")
    parts.append("  </spectrumList>\n  </run>\n</mzML>")
    path = tmp_path / "test.imzML"
    path.write_text("\n".join(parts), encoding="utf-8")
    return path


class TestImzMLPreservesIntensities:
    """Float intensities must survive the read; they were floored to uint32."""

    def test_fractional_intensities_are_not_floored(self, tmp_path):
        mz = np.array([10.0, 20.0, 30.0, 40.0], dtype=np.float32)
        values = np.array([0.25, 1.75, 0.5, 123.875], dtype=np.float32)
        path = _write_imzml(tmp_path, mz, [(0, 0, values)])

        dataset = ImzMLReader().read(path)

        # uint32 truncation gave [0, 1, 0, 123] -- every assertion below fails then.
        assert dataset.spectra_cube[0, 0, 0, :].tolist() == pytest.approx(
            [0.25, 1.75, 0.5, 123.875]
        )
        assert dataset.spectra_cube.sum() == pytest.approx(126.375)

    def test_values_above_the_uint32_ceiling_do_not_wrap(self, tmp_path):
        mz = np.array([10.0, 20.0], dtype=np.float64)
        values = np.array([5.0e9, 1.0], dtype=np.float64)
        path = _write_imzml(tmp_path, mz, [(0, 0, values)], mz_bits=64, int_bits=64)

        dataset = ImzMLReader().read(path)

        # 5e9 wrapped to 705032704 under uint32.
        assert float(dataset.spectra_cube[0, 0, 0, 0]) == pytest.approx(5.0e9)

    def test_64_bit_source_keeps_64_bit_precision(self, tmp_path):
        mz = np.array([10.0, 20.0], dtype=np.float64)
        values = np.array([1.0000000001, 2.0], dtype=np.float64)
        path = _write_imzml(tmp_path, mz, [(0, 0, values)], mz_bits=64, int_bits=64)

        dataset = ImzMLReader().read(path)

        assert dataset.spectra_cube.dtype == np.float64
        assert float(dataset.spectra_cube[0, 0, 0, 0]) == pytest.approx(
            1.0000000001, abs=1e-12
        )


class TestImzMLRejectsVariableLengthSpectra:
    def test_a_length_mismatch_is_reported_not_zero_filled(self, tmp_path):
        # Processed-mode imzML carries a per-pixel m/z array, so lengths differ.
        # The reader took the axis from pixel 0 and skipped the rest, returning a
        # cube that was silently all zeros outside that one pixel.
        mz = np.array([10.0, 20.0, 30.0, 40.0], dtype=np.float32)
        pixels = [
            (0, 0, np.array([1.0, 2.0, 3.0, 4.0], dtype=np.float32)),
            (1, 0, np.array([5.0, 6.0], dtype=np.float32)),
        ]
        path = _write_imzml(tmp_path, mz, pixels)

        with pytest.raises(ValueError, match="continuous-mode"):
            ImzMLReader().read(path)
