"""Contract tests for the end-to-end GUI smoke runner.

The smoke itself (``scripts/smoke_gui.py``) boots the Qt workbench, loads a
real RAW and exercises napari render/record/camera paths best-effort. Those
heavy/GL-dependent legs are verified by running the script and reading its
report, not by the gate. These tests lock the smoke's *logic*: its required
step set is coherent, missing input fails fast, and the pure helpers behave.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SMOKE_PATH = _REPO_ROOT / "scripts" / "smoke_gui.py"


def _load_smoke():
    spec = importlib.util.spec_from_file_location("smoke_gui", _SMOKE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestSmokeContract:
    def test_step_sets_partition_and_subset_of_order(self):
        smoke = _load_smoke()
        order = set(smoke._STEP_ORDER)
        core = set(smoke._CORE_REQUIRED_STEPS)
        display = set(smoke._DISPLAY_REQUIRED_STEPS)
        optional = set(smoke._OPTIONAL_STEPS)
        assert core <= order and display <= order and optional <= order
        # The three sets are disjoint: each step is either always required
        # (offscreen-safe), display-required (GL-dependent), or best-effort.
        assert core & display == set()
        assert core & optional == set()
        assert display & optional == set()
        # add_image is GL-dependent (a live QtViewer needs a GL context), so it
        # is display-required, not core-required.
        assert "add_image" in display and "add_image" not in core
        # napari_construct is also GL-dependent: building the QtViewer creates a
        # GL canvas (VisPy queries GL_MAX_TEXTURE_SIZE at construction), which
        # fails offscreen -- so it is display-required, not core-required.
        # Misclassifying it as core makes a headless run exit 1 instead of
        # degrading gracefully.
        assert "napari_construct" in display and "napari_construct" not in core
        # screenshot/turntable are best-effort artifact capture, never required.
        assert optional == {"screenshot", "turntable"}

    def test_step_order_is_unique_and_ordered(self):
        smoke = _load_smoke()
        assert len(smoke._STEP_ORDER) == len(set(smoke._STEP_ORDER))
        # Boot must run first; the GL-dependent legs come last.
        assert smoke._STEP_ORDER[0] == "boot"
        assert smoke._STEP_ORDER[-2:] == ("camera_roundtrip", "turntable")

    def test_default_is_real_platform_not_headless(self):
        smoke = _load_smoke()
        # run_smoke defaults to the real platform so a display machine exercises
        # the GL legs; offscreen is opt-in for CI.
        import inspect

        signature = inspect.signature(smoke.run_smoke)
        assert signature.parameters["headless"].default is False

    def test_missing_raw_exits_fast_without_qt(self, tmp_path, monkeypatch):
        smoke = _load_smoke()
        # Sentinel: if main() ever imported Qt before the path check, this would
        # raise ImportError and the test would fail.
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        code = smoke.main(["--raw", str(tmp_path / "missing.raw"), "--out", str(tmp_path)])
        assert code == 2


class TestSmokeHelpers:
    def test_total_spectrum_sums_all_non_mass_axes(self):
        smoke = _load_smoke()
        # Cube (cycles=2, H=3, W=4, mass_bins=5). The total spectrum must
        # collapse every axis except mass.
        cube = np.arange(2 * 3 * 4 * 5, dtype=np.float64).reshape(2, 3, 4, 5)
        total = smoke._total_spectrum(cube)
        assert total.shape == (5,)
        np.testing.assert_allclose(total, cube.sum(axis=(0, 1, 2)))

    def test_total_spectrum_handles_two_dim_input(self):
        smoke = _load_smoke()
        matrix = np.array([[1.0, 2.0], [3.0, 4.0]])
        # 2D input is treated as (pixel, mass); summing the pixel axis.
        total = smoke._total_spectrum(matrix)
        np.testing.assert_allclose(total, matrix.sum(axis=0))

    def test_configure_platform_headless_sets_offscreen(self, monkeypatch):
        smoke = _load_smoke()
        monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
        label = smoke._configure_platform(headless=True)
        assert label == "offscreen"
        import os

        assert os.environ["QT_QPA_PLATFORM"] == "offscreen"

    def test_configure_platform_windowed_clears_offscreen(self, monkeypatch):
        smoke = _load_smoke()
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        label = smoke._configure_platform(headless=False)
        assert label == "windowed"
        import os

        assert "QT_QPA_PLATFORM" not in os.environ

    def test_stack_to_volume_builds_three_slice_float_volume(self):
        smoke = _load_smoke()
        image = np.array([[0.0, 4.0], [8.0, 0.0]])
        volume = smoke._stack_to_volume(image)
        assert volume.shape == (3, 2, 2)
        assert volume.dtype == np.float32
        # First slice is the normalized image; later slices decay monotonically.
        assert volume.max() == pytest.approx(1.0)
        assert volume[1].max() <= volume[0].max()
        assert volume[2].max() <= volume[1].max()

    @pytest.mark.parametrize(
        "levels",
        [
            # A healthy, fully-painted capture.
            {"max": 255, "unique": 256, "frac_nonzero": 0.82},
            # An all-black (never-painted) capture: the exact reading the
            # diagnostic exists to surface. It must NOT flip the step status.
            {"max": 0, "unique": 1, "frac_nonzero": 0.0},
        ],
    )
    def test_report_serializes_screenshot_levels_diagnostic(self, tmp_path, levels):
        smoke = _load_smoke()
        # The screenshot step records an informational (NON-gating) pixel
        # diagnostic so a never-painted, all-black capture is visible in the
        # report instead of reading as a silent "ok". Lock that it round-trips
        # into the JSON and -- critically, for the all-black fixture -- that a
        # zero reading never flips the step status to failed.
        artifacts = {
            "screenshot_levels": levels,
            "screenshot": str(tmp_path / "smoke_gui.png"),
        }
        report = smoke._report(
            raw_path=tmp_path / "x.raw",
            output_dir=tmp_path,
            platform_label="windowed",
            steps={name: "ok" for name in smoke._STEP_ORDER},
            artifacts=artifacts,
        )
        assert report["screenshot_levels"] == levels
        # The diagnostic is informational only: the screenshot step status is
        # whatever the run produced, unaffected by the pixel reading -- even
        # when that reading is all-black.
        assert report["steps"]["screenshot"] == "ok"

    def test_image_pixel_stats_flags_all_black_and_structured(self, tmp_path):
        smoke = _load_smoke()
        from PIL import Image

        black = tmp_path / "black.png"
        Image.fromarray(np.zeros((8, 8, 3), dtype=np.uint8)).save(black)
        stats = smoke._image_pixel_stats(black)
        assert stats == {"max": 0, "unique": 1, "frac_nonzero": 0.0}

        gradient = tmp_path / "grad.png"
        arr = np.tile(np.linspace(0, 255, 64, dtype=np.uint8), (8, 1))
        Image.fromarray(np.stack([arr] * 3, axis=-1)).save(gradient)
        stats = smoke._image_pixel_stats(gradient)
        assert stats is not None and stats["max"] == 255 and stats["unique"] > 1

    def test_gif_frame_stats_detects_motion_and_stasis(self, tmp_path):
        smoke = _load_smoke()
        from PIL import Image

        a = np.zeros((8, 8, 3), dtype=np.uint8)
        b = np.full((8, 8, 3), 200, dtype=np.uint8)
        moving = tmp_path / "moving.gif"
        Image.fromarray(a).save(
            moving,
            save_all=True,
            append_images=[Image.fromarray(b)],
            duration=10,
            loop=0,
        )
        moved = smoke._gif_frame_stats(moving)
        assert moved is not None and moved["n_frames"] == 2
        assert moved["max_interframe_mean_abs_diff"] > 0.0

        static = tmp_path / "static.gif"
        Image.fromarray(a).save(
            static,
            save_all=True,
            append_images=[Image.fromarray(a)],
            duration=10,
            loop=0,
        )
        stilled = smoke._gif_frame_stats(static)
        assert stilled is not None
        assert stilled["max_interframe_mean_abs_diff"] == 0.0  # no rotation visible


class TestSmokePrivateAttributeContract:
    """The smoke reaches into MainWindow/controller/canvas privates. If any is
    renamed in a refactor, the smoke silently breaks (it is the regression net
    for headless CI). This test fails the gate instead, so the rename must be
    accompanied by a smoke update.
    """

    # MainWindow attributes the smoke reads at runtime (excludes
    # ``_dataset_for_smoke`` which the smoke sets itself, and ``_qt_viewer``
    # which belongs to the napari canvas, not MainWindow).
    _WINDOW_ATTRS = (
        "_ensure_napari_canvas",
        "_on_dataset_loaded",
        "_show_main_view",
        "_spec_intensity",
        "_spec_mass_axis",
        "_view_stack",
        "_views",
    )
    _CONTROLLER_ATTRS = ("_dataset", "_ion_cache")

    def test_main_window_exposes_smoke_seam_attributes(self):
        from tof_sims_studio.ui.main_window import MainWindow

        window = MainWindow()
        missing = [name for name in self._WINDOW_ATTRS if not hasattr(window, name)]
        assert missing == [], (
            f"MainWindow no longer exposes attributes the GUI smoke depends on. "
            f"Update scripts/smoke_gui.py or restore these seams: {missing}"
        )

    def test_controller_exposes_smoke_seam_attributes(self):
        from tof_sims_studio.ui.main_window import MainWindow

        window = MainWindow()
        controller = window.controller
        missing = [name for name in self._CONTROLLER_ATTRS if not hasattr(controller, name)]
        assert missing == [], (
            f"ApplicationController no longer exposes attributes the GUI smoke "
            f"depends on: {missing}"
        )
