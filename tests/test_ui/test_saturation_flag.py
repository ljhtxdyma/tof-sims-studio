"""Tests for the saturation-suspect highlight in the peak table.

Real-data basis (009 led-Sapphire): the 69Ga/71Ga monomers are detector
dead-time distorted, excluded from the lock-mass anchors
(reason=dominant_peak_intensity_excluded) and keep a biased mass error
(+65.3/+45.4 ppm fit residual, shown as -65.3/-45.4 ppm peak mass error).
The table must explain that deviation instead of looking inconsistent with
the CAL chip. The flag is an amber ppm cell + tooltip; a ⚠ glyph was tried
first but renders as tofu in the table font.
"""
import math

from tof_sims_studio.core.peaklist import Peak, PeakList
from tof_sims_studio.ui.main_window import MainWindow
from tof_sims_studio.ui.views.peaks_view import PeaksView


def _peak(peak_id: int, mass: float, ppm: float, label: str = "") -> Peak:
    return Peak(
        peak_id=peak_id,
        mass=mass,
        apex_mass=mass,
        intensity=1000.0,
        area=100.0,
        fwhm_da=0.01,
        resolution=5000.0,
        snr=50.0,
        ion_label=label,
        mass_error_ppm=ppm,
    )


class TestSaturationSuspectFlag:
    def test_suspect_masses_extracted_only_from_intensity_exclusions(self):
        calibration = {
            "excluded_locks": [
                {"exact_mass": 68.9256, "reason": "dominant_peak_intensity_excluded"},
                {"exact_mass": 70.9247, "reason": "dominant_peak_intensity_excluded"},
                {"exact_mass": 39.0, "reason": "ransac_outlier"},
                {"exact_mass": "bad", "reason": "dominant_peak_intensity_excluded"},
            ]
        }
        assert MainWindow._saturation_suspects_from(calibration) == (
            68.9256,
            70.9247,
        )

    def test_suspect_masses_empty_when_nothing_excluded(self):
        assert MainWindow._saturation_suspects_from({}) == ()
        assert MainWindow._saturation_suspects_from({"excluded_locks": None}) == ()

    def test_ppm_cell_flagged_near_suspect_mass(self, qapp):
        from qtpy.QtGui import QColor

        view = PeaksView()
        view.set_saturation_suspects((68.9256,))
        peaks = PeakList(
            peaks=[
                _peak(1, 68.9211, -65.3, "69Ga+"),  # 4.5 mDa off exact: biased
                _peak(2, 26.9865, -4.9, "27Al+"),
            ]
        )
        view.load_peak_list(peaks)
        ga_cell = view.peak_table.item(0, 4)
        al_cell = view.peak_table.item(1, 4)
        assert ga_cell.text() == "-65.3"
        assert ga_cell.background().color() == QColor("#fff3cd")
        assert "saturation" in ga_cell.toolTip()
        assert al_cell.text() == "-4.9"
        assert al_cell.background().color() != QColor("#fff3cd")
        assert not al_cell.toolTip()

    def test_nan_ppm_suspect_row_stays_unflagged(self, qapp):
        from qtpy.QtGui import QColor

        view = PeaksView()
        view.set_saturation_suspects((68.9256,))
        peaks = PeakList(peaks=[_peak(1, 68.9211, math.nan, "69Ga+")])
        view.load_peak_list(peaks)
        cell = view.peak_table.item(0, 4)
        assert cell.text() == ""
        assert cell.background().color() != QColor("#fff3cd")
        assert not cell.toolTip()

    def test_clear_peak_list_resets_suspects(self, qapp):
        view = PeaksView()
        view.set_saturation_suspects((68.9256,))
        view.clear_peak_list()
        assert not view._is_saturation_suspect(68.9211)

    def test_window_reset_clears_suspect_masses(self, qapp):
        window = MainWindow()
        window._saturation_suspect_masses = (68.9256,)
        window._reset_dataset_analysis_state()
        assert window._saturation_suspect_masses == ()

    def test_tooltip_translates_to_chinese(self, qapp):
        view = PeaksView()
        view._language = "zh_CN"
        view.set_saturation_suspects((68.9256,))
        peaks = PeakList(peaks=[_peak(1, 68.9211, -65.3, "69Ga+")])
        view.load_peak_list(peaks)
        tooltip = view.peak_table.item(0, 4).toolTip()
        assert "饱和" in tooltip
