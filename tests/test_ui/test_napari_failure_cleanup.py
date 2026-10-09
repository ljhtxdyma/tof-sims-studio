"""Canvas init failure must not leave un-closeable widgets behind.

Covers the no-OpenGL degradation path: when ``QtViewer`` construction aborts
(offscreen platform, remote desktop, missing GPU drivers), the half-constructed
viewer and the never-completed canvas must both stay closeable. These tests
simulate the failure so they run on every platform, including offscreen CI.
"""
import pytest
from qtpy.QtWidgets import QApplication, QWidget

from tof_sims_studio.ui import napari_canvas
from tof_sims_studio.ui.napari_canvas import NapariCanvas


def test_aborted_viewer_init_disposes_orphan_widget(qapp, monkeypatch):
    """A half-constructed QtViewer must not stay an un-closeable top-level widget."""

    class AbortedQtViewer(QWidget):
        """Stand-in for napari's QtViewer when canvas creation fails mid-init."""

        def __init__(self, _viewer):
            super().__init__()  # registers as a top-level widget like the real one
            raise RuntimeError("simulated OpenGL failure")

    monkeypatch.setattr(napari_canvas, "QtViewer", AbortedQtViewer)

    with pytest.raises(RuntimeError, match="simulated OpenGL failure"):
        NapariCanvas()

    # The disposal runs inside the failed init, before any event processing:
    # the orphan is no longer listed as a top-level widget, so closing
    # top-level widgets (app shutdown, test teardown) can never reach its
    # broken closeEvent.
    stale = [
        widget
        for widget in QApplication.topLevelWidgets()
        if isinstance(widget, AbortedQtViewer)
    ]
    assert stale == []


def test_aborted_canvas_init_leaves_closeable_canvas(qapp, monkeypatch):
    """close() on a canvas whose viewer never got built must not raise."""

    class AbortedQtViewer(QWidget):
        def __init__(self, _viewer):
            super().__init__()
            raise RuntimeError("simulated OpenGL failure")

    monkeypatch.setattr(napari_canvas, "QtViewer", AbortedQtViewer)

    # MainWindow parents the canvas at construction, so the half-built widget
    # survives init failure exactly like in the real degradation path.
    host = QWidget()
    try:
        with pytest.raises(RuntimeError, match="simulated OpenGL failure"):
            NapariCanvas(host)
        aborted = host.findChildren(NapariCanvas)
        assert len(aborted) == 1
        canvas = aborted[0]
        assert canvas._qt_viewer is None
        # The original failure still surfaces to the MainWindow degradation
        # path; the leftover canvas itself must close cleanly instead of
        # crashing on a missing _qt_viewer attribute.
        canvas.close()  # close() is a None-returning cleanup; must not raise
    finally:
        host.close()
