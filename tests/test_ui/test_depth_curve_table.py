"""TOF-DR-style Profiles curve table: LoMass/HiMass/ROI columns + end labels."""
from types import SimpleNamespace

import numpy as np

from tof_sims_studio.ui.main_window import MainWindow


def _window_with_depth_summary() -> MainWindow:
    window = MainWindow()
    window._depth_summary_cache = SimpleNamespace(
        counts_by_cycle={"selected": np.ones(12)},
        sputter_interval_s=2.0,
        segmentation={"status": "measured"},
    )
    return window


_PEAK = {
    "mass": 26.98,
    "ion_label": "Al+",
    "lo_mass": 26.94,
    "hi_mass": 27.02,
}


def test_depth_curve_registers_window_columns(qapp):
    window = _window_with_depth_summary()

    window._plot_depth_curve_for_peak(dict(_PEAK))

    table = window._depth_curve_table
    assert table.rowCount() == 1
    assert table.item(0, 0).text() == "Al+"
    assert table.item(0, 1).text() == "26.9800"
    assert table.item(0, 2).text() == "26.9400"
    assert table.item(0, 3).text() == "27.0200"
    assert table.item(0, 4).text() == "Full"
    # The curve end carries the species label like TOF-DR.
    assert any(
        text.get_text() == "Al+" for text in window._depth_panel.ax.texts
    )


def test_overlay_appends_curve_rows_with_colors(qapp):
    window = _window_with_depth_summary()
    window._depth_overlay_mode = True

    window._plot_depth_curve_for_peak(dict(_PEAK))
    window._plot_depth_curve_for_peak(
        {"mass": 68.93, "ion_label": "Ga+", "lo_mass": 68.85, "hi_mass": 69.01}
    )

    table = window._depth_curve_table
    assert table.rowCount() == 2
    assert table.item(1, 0).text() == "Ga+"
    assert table.item(1, 2).text() == "68.8500"
    # Overlay rows are colour-coded, matching the plotted line.
    assert table.item(1, 0).foreground().color().isValid()


def test_plain_replot_replaces_curve_rows(qapp):
    window = _window_with_depth_summary()
    window._depth_overlay_mode = False

    window._plot_depth_curve_for_peak(dict(_PEAK))
    window._plot_depth_curve_for_peak(
        {"mass": 68.93, "ion_label": "Ga+"}  # no explicit window
    )

    table = window._depth_curve_table
    assert table.rowCount() == 1
    assert table.item(0, 0).text() == "Ga+"
    assert table.item(0, 2).text() == "—"  # no window -> em dash
    assert table.item(0, 3).text() == "—"


def test_curve_table_headers_are_localized(qapp):
    window = _window_with_depth_summary()

    window.set_language("zh_CN")

    headers = [
        window._depth_curve_table.horizontalHeaderItem(column).text()
        for column in range(window._depth_curve_table.columnCount())
    ]
    assert headers[0] == "曲线"
    assert "LoMass" in headers and "ROI" in headers


def test_curve_table_columns_fit_headers_and_content(qapp):
    """Regression: even-width columns clipped 'HiMass' -> 'HiMa' and hid ROI."""
    window = _window_with_depth_summary()
    window.resize(1400, 900)
    window.show()
    window._plot_depth_curve_for_peak(dict(_PEAK))
    qapp.processEvents()

    table = window._depth_curve_table
    header = table.horizontalHeader()
    metrics = table.fontMetrics()
    for column in range(table.columnCount()):
        header_text = table.horizontalHeaderItem(column).text()
        assert header.sectionSize(column) >= metrics.horizontalAdvance(header_text)
    assert table.item(0, 4) is not None and table.item(0, 4).text() == "Full"
    window.close()
