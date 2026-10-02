"""Tests for the Qt-free web server dataset state (server/state.py)."""
from __future__ import annotations

import struct

import pytest

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.data_model import MassCalibration


def _write_single_cycle_raw(path, masses):
    """Write a minimal single-cycle (Spectrum mode) PHI RAW with ion events."""
    header = "\n".join(
        [
            "Acquire Type=Spectrum",
            "Polarity=Positive",
            "Cycles=1",
            "Raster Resolution=256",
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
    for index, mass in enumerate(masses):
        tick = int(calibration.mass_to_time_ticks(mass))
        time_word = (0x20 << 26) | (tick & 0x03FF_FFFF)
        pixel_word = (index % 4) | ((index % 3) << 11)
        records.extend(struct.pack("<II", time_word, pixel_word))

    path.write_bytes(header + bytes(records))
    return path


class TestServerStateOpen:
    def test_open_dense_dataset_returns_info(self, tmp_path):
        from tof_sims_studio.server.state import ServerState

        raw = _write_single_cycle_raw(tmp_path / "dense.raw", [1.0, 2.0, 2.0, 3.0])
        state = ServerState()
        info = state.open_dataset(raw)

        assert info.load_mode == "dense"
        assert info.notice == ""
        assert info.polarity == "Positive"
        assert info.instrument == "nanoTOF3+"
        assert info.n_cycles == 1
        assert info.is_depth_profile is False
        assert info.image_shape == [256, 256]
        assert info.name == "dense.raw"
        assert info.generation == 1
        assert state.dataset is not None
        assert state.dataset.spectra_cube is not None

    def test_open_increments_generation_and_clears_annotation(self, tmp_path):
        from tof_sims_studio.server.state import ServerState

        raw = _write_single_cycle_raw(tmp_path / "a.raw", [1.0, 2.0])
        other = _write_single_cycle_raw(tmp_path / "b.raw", [1.0, 2.0])
        state = ServerState()
        state.open_dataset(raw)
        state.set_annotation(object())  # fake InteractiveAnnotation
        info = state.open_dataset(other)

        assert info.generation == 2
        assert state.annotation is None

    def test_open_missing_file_raises(self, tmp_path):
        from tof_sims_studio.server.state import ServerState

        state = ServerState()
        with pytest.raises(FileNotFoundError):
            state.open_dataset(tmp_path / "nope.raw")

    def test_open_unsupported_extension_raises(self, tmp_path):
        from tof_sims_studio.server.state import ServerState

        target = tmp_path / "notes.txt"
        target.write_text("hello")
        state = ServerState()
        with pytest.raises(ValueError, match="No reader"):
            state.open_dataset(target)

    def test_progress_and_cancel_hook_are_forwarded(self, tmp_path):
        from tof_sims_studio.server.state import ServerState

        raw = _write_single_cycle_raw(tmp_path / "c.raw", [1.0, 2.0])
        state = ServerState()
        fractions: list[float] = []
        state.open_dataset(raw, progress_cb=fractions.append, should_cancel=lambda: False)
        assert fractions  # reader reported progress during the dense read

        with pytest.raises(Exception, match="cancel|Cancel"):
            state.open_dataset(raw, should_cancel=lambda: True)


class TestServerStateSpectrum:
    def _state_with_dataset(self, tmp_path):
        from tof_sims_studio.server.state import ServerState

        raw = _write_single_cycle_raw(tmp_path / "s.raw", [1.0, 2.0, 2.0, 3.0])
        state = ServerState()
        state.open_dataset(raw)
        return state

    def test_spectrum_returns_mass_and_intensity(self, tmp_path):
        state = self._state_with_dataset(tmp_path)
        payload = state.spectrum()

        assert payload is not None
        mass = payload["mass"]
        intensity = payload["intensity"]
        assert len(mass) == len(intensity)
        assert len(mass) > 0
        assert max(intensity) > 0
        assert payload["full_range"] == pytest.approx([min(mass), max(mass)])

    def test_spectrum_window_slices_range(self, tmp_path):
        state = self._state_with_dataset(tmp_path)
        full = state.spectrum()
        lo, hi = full["full_range"]
        mid = lo + (hi - lo) / 2.0
        payload = state.spectrum(x0=lo, x1=mid)

        assert payload["mass"][0] >= lo
        assert payload["mass"][-1] <= mid + 1e-9

    def test_spectrum_decimates_to_max_points(self, tmp_path):
        state = self._state_with_dataset(tmp_path)
        payload = state.spectrum(max_points=16)

        # min/max pair decimation may emit up to 2 points per block
        assert len(payload["mass"]) <= 32
        assert payload["decimated"] is True

    def test_spectrum_prefers_calibrated_annotation_axis(self, tmp_path):
        from types import SimpleNamespace

        import numpy as np

        state = self._state_with_dataset(tmp_path)
        state.set_annotation(
            SimpleNamespace(
                mass_axis=np.linspace(10.0, 20.0, 50),
                intensity=np.arange(50, dtype=float),
            )
        )
        payload = state.spectrum()

        assert payload["mass"][0] == pytest.approx(10.0)

    def test_spectrum_none_without_dataset(self):
        from tof_sims_studio.server.state import ServerState

        assert ServerState().spectrum() is None
        assert ServerState().dataset_info() is None

    def test_dataset_info_reflects_latest_generation(self, tmp_path):
        state = self._state_with_dataset(tmp_path)
        info = state.dataset_info()

        assert info is not None
        assert info.generation == state.generation


class TestServerStateDepth:
    def test_legacy_interface_coordinates_are_cycles_not_nanometers(self):
        from types import SimpleNamespace

        import numpy as np

        from tof_sims_studio.server.state import ServerState

        state = ServerState()
        curve = np.r_[np.full(50, 100.), np.full(50, 10.)]
        state.set_depth_summary(SimpleNamespace(
            mass_axis=np.array([27.]), spectra_by_cycle=curve[:, None],
            tic_by_cycle=curve, sputter_interval_s=15.,
        ))
        result = state.depth_curve(27.)
        assert result["integration_method"] == "coarse_histogram_bins"
        assert len(result["interfaces"]) == 1
        candidate = result["interfaces"][0]
        assert candidate["axis_unit"] == "cycle"
        assert candidate["axis_value"] == candidate["cycle"]
        assert 48 <= candidate["cycle"] <= 51
        assert "depth_nm" not in candidate

    def test_depth_summary_roundtrip(self, tmp_path):
        from types import SimpleNamespace

        import numpy as np

        from tof_sims_studio.server.state import ServerState

        state = ServerState()
        summary = SimpleNamespace(
            mass_axis=np.linspace(1.0, 4.0, 40),
            spectra_by_cycle=np.ones((3, 40), dtype=np.uint64),
            tic_by_cycle=np.array([10, 20, 30], dtype=np.uint64),
            sputter_interval_s=15.0,
            segmentation={"status": "measured"},
        )
        state.set_depth_summary(summary)

        curve = state.depth_curve(2.0, lo=1.9, hi=2.1)
        assert curve is not None
        assert curve["cycles"] == [0, 1, 2]
        # linspace(1,4,40) step ~0.0769; the [1.9, 2.1] window edge-overlaps
        # bins 1.9231 / 2.0000 / 2.0769 -> 3 counts + the +1 floor = 4.0.
        assert curve["intensity"] == [4.0, 4.0, 4.0]
        assert curve["sputter_interval_s"] == 15.0
        assert curve["interfaces"] == []

    def test_depth_curve_without_summary_none(self):
        from tof_sims_studio.server.state import ServerState

        assert ServerState().depth_curve(2.0) is None
