"""Images view: active-layer Cts/Max/Scale info strip and Bin action wiring."""
import os

import numpy as np
import pytest

from tof_sims_studio.ui.context_action_bar import _CONTEXT_ACTIONS
from tof_sims_studio.ui.icons import has_icon
from tof_sims_studio.ui.main_window import MainWindow
from tof_sims_studio.ui.views.canvas_host_view import CanvasHostView

# The active-layer tests drive the shared napari canvas, which needs a real
# OpenGL context; offscreen cannot create one (native window runs cover it).
requires_window_gl = pytest.mark.skipif(
    os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen",
    reason="drives the napari canvas; offscreen has no OpenGL context",
)


def test_bin_image_registered_with_icon_and_menu(qapp):
    direct_keys = {
        key
        for _title, direct, _secondary in _CONTEXT_ACTIONS.values()
        for key in direct
    }
    assert "bin_image" in direct_keys
    assert has_icon("bin_image")
    window = MainWindow()
    assert "bin_image" in window._ui_actions
    assert window._ui_actions["bin_image"].text()


def test_canvas_host_info_strip_updates(qapp):
    host = CanvasHostView(title="Images", ndisplay=2)

    host.set_info("Al+ 26.98 — Cts: 12,590 · Max: 3 · 256×256 px")
    assert "Cts: 12,590" in host._info.text()

    host.set_info("")
    assert host._info.text() == ""


@requires_window_gl
def test_active_layer_info_shows_cts_max_scale(qapp):
    window = MainWindow()
    canvas = window._ensure_napari_canvas()
    image = np.zeros((8, 8))
    image[2, 3] = 42.0

    canvas.add_image(
        image,
        name="Al+ 26.98",
        colormap="hot",
        scale=(0.5, 0.5),
        units=("µm", "µm"),
    )
    window._update_image_layer_info()

    text = window._images_view._info.text()
    assert "Al+ 26.98" in text
    assert "Cts: 42" in text
    assert "Max: 42" in text
    assert "8×8 px" in text
    assert "0.5 µm/px" in text


@requires_window_gl
def test_active_layer_info_clears_without_layers(qapp):
    window = MainWindow()
    window._ensure_napari_canvas()

    window._update_image_layer_info()

    assert window._images_view._info.text() == ""
