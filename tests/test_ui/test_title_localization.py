"""Plot titles must follow a language switch, including composed ones."""
import numpy as np

from tof_sims_studio.ui.i18n import Literal
from tof_sims_studio.ui.spectrum_panel import SpectrumPanel


def _panel() -> SpectrumPanel:
    panel = SpectrumPanel()
    axis = np.linspace(2.0, 150.0, 200)
    panel.plot_spectrum(axis, np.ones(200), title=["Pixel", Literal(" (1, 2)")])
    return panel


def test_composed_title_follows_language_switch():
    panel = _panel()
    panel.set_language("zh_CN")
    assert panel.ax.get_title() == "像素 (1, 2)"
    panel.set_language("en")
    assert panel.ax.get_title() == "Pixel (1, 2)"


def test_literal_segments_are_never_translated():
    panel = _panel()
    panel.set_language("zh_CN")
    assert "(1, 2)" in panel.ax.get_title()


def test_source_title_follows_language_switch():
    panel = SpectrumPanel()
    axis = np.linspace(2.0, 150.0, 200)
    panel.plot_spectrum(axis, np.ones(200), title="Total Spectrum")
    panel.set_language("zh_CN")
    assert panel.ax.get_title() == "总谱图"
    panel.set_language("en")
    assert panel.ax.get_title() == "Total Spectrum"


def test_set_title_accepts_composed_parts():
    panel = SpectrumPanel()
    panel.set_title(["Peak window", Literal(" — Al  m/z 26.9814")])
    panel.set_language("zh_CN")
    assert panel.ax.get_title() == "峰窗口 — Al  m/z 26.9814"
    panel.set_language("en")
    assert panel.ax.get_title() == "Peak window — Al  m/z 26.9814"
