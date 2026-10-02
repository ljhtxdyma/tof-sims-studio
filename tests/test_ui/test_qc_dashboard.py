"""Tests for the QC dashboard widget."""

import json

from tof_sims_studio.ui.qc_dashboard import QCDashboardWidget


def _annotation_report():
    return {
        "mass_calibration": {
            "status": "applied",
            "model": "linear_sqrt_mass",
            "rms_residual_ppm": 11.6,
            "rms_residual_da": 0.002,
            "sqrt_slope": 0.999812345,
            "sqrt_intercept": 0.000423,
            "max_abs_residual_da": 0.0031,
            "matched_lock_count": 2,
            "excluded_lock_count": 2,
            "matched_locks": [
                {
                    "label": "28Si",
                    "observed_mass": 27.9772,
                    "exact_mass": 27.9769,
                    "fit_residual_da": -0.0001,
                    "fit_residual_ppm": -3.6,
                },
                {
                    "label": "39K",
                    "observed_mass": 38.9634,
                    "exact_mass": 38.9637,
                    "fit_residual_da": 0.0002,
                    "fit_residual_ppm": 5.1,
                },
            ],
            "excluded_locks": [
                {
                    "label": "69Ga",
                    "observed_mass": 68.9347,
                    "exact_mass": 68.9256,
                    "reason": "dominant_peak_intensity_excluded",
                    "fit_residual_ppm": 65.3,
                },
                {
                    "label": "71Ga",
                    "observed_mass": 70.9279,
                    "exact_mass": 70.9247,
                    "reason": "dominant_peak_intensity_excluded",
                    "fit_residual_ppm": 45.4,
                },
            ],
        },
        "confidence_counts": {"A": 11, "B": 3, "C": 2, "D": 4},
        "peak_count": 30,
        "unmatched_peak_count": 10,
        "mass_bin_width_da": 0.01,
        "polarity": "Positive",
        "notes": ["Lock-mass calibration applied; residual RMS ~11.6 ppm."],
    }


def _intake_report():
    return {
        "checks": {
            "header_ok": True,
            "record_alignment_ok": True,
            "valid_event_fraction": 0.999,
        },
        "metadata": {"polarity": "Positive", "data_type": "spectrum"},
        "data_type": "spectrum",
        "warnings": ["Sample warning one."],
    }


def _reference_report():
    return {
        "status": "pass",
        "metrics": [
            {"name": "total_spectrum", "status": "pass", "value": 0.999, "threshold": 0.98},
        ],
    }


class TestQCDashboard:
    def test_builds_empty_with_placeholders(self):
        widget = QCDashboardWidget()
        assert widget is not None
        # Before any data, sections show the Not-available placeholder.
        assert "Not available" in widget._annotation_placeholder.text()

    def test_annotation_section_renders_calibration(self):
        widget = QCDashboardWidget()
        widget.set_qc_report({"annotation": _annotation_report()})
        # RMS ppm value rendered.
        cal_table = widget._calibration_table
        texts = {
            cal_table.item(r, c).text()
            for r in range(cal_table.rowCount())
            for c in range(cal_table.columnCount())
            if cal_table.item(r, c) is not None
        }
        joined = " ".join(texts)
        assert "11.6" in joined  # RMS ppm
        assert "0.999812345" in joined  # sqrt-mass slope
        assert "0.000423000" in joined  # sqrt-mass intercept
        assert "0.003100" in joined  # maximum residual (Da)
        assert "5.10" in joined  # maximum residual (ppm), derived from fitted anchors
        assert "2" in joined  # matched lock count

    def test_calibration_reference_table_includes_used_and_excluded_locks(self):
        widget = QCDashboardWidget()
        widget.set_qc_report({"annotation": _annotation_report()})
        references = widget._calibration_references_table
        assert references.rowCount() == 4
        # Columns: Label, Observed, Exact, residual Da/ppm, use state, reason.
        assert references.item(0, 0).text() == "28Si"
        assert references.item(0, 1).text() == "27.9772"
        assert references.item(0, 2).text() == "27.9769"
        assert references.item(0, 3).text() == "-0.000100"
        assert references.item(0, 4).text() == "-3.60"
        assert references.item(0, 5).text() == "Used"
        assert references.item(0, 6).text() == "\u2014"
        assert references.item(2, 0).text() == "69Ga"
        assert references.item(2, 5).text() == "Excluded"
        assert "dominant_peak_intensity_excluded" in references.item(2, 6).text()

    def test_confidence_distribution_renders(self):
        widget = QCDashboardWidget()
        widget.set_qc_report({"annotation": _annotation_report()})
        conf = widget._confidence_table
        # 4 grade rows (A/B/C/D).
        assert conf.rowCount() == 4
        grades = {conf.item(r, 0).text(): conf.item(r, 1).text() for r in range(conf.rowCount())}
        assert grades["A"] == "11"
        assert grades["D"] == "4"

    def test_intake_section_renders(self):
        widget = QCDashboardWidget()
        widget.set_qc_report({"intake": _intake_report()})
        intake = widget._intake_table
        # Header label is translated.
        assert intake.horizontalHeaderItem(0).text() == "Header Integrity"
        # Data row: header_ok True, valid_event_fraction rendered.
        assert intake.rowCount() == 1
        data_joined = " ".join(intake.item(0, c).text() for c in range(intake.columnCount()))
        assert "True" in data_joined
        assert "0.999" in data_joined
        assert widget._intake_warnings_label.text() != ""

    def test_reference_section_renders(self):
        widget = QCDashboardWidget()
        widget.set_qc_report({"reference": _reference_report()})
        ref = widget._reference_table
        assert ref.rowCount() == 1
        assert ref.item(0, 0).text() == "total_spectrum"
        assert ref.item(0, 1).text() == "pass"

    def test_missing_sections_show_placeholder(self):
        widget = QCDashboardWidget()
        widget.set_qc_report({"annotation": None, "intake": None, "reference": None})
        # No crash; placeholders shown (non-empty).
        assert widget._annotation_placeholder.text() != ""
        assert widget._intake_placeholder.text() != ""
        assert widget._reference_placeholder.text() != ""

    def test_missing_sections_hide_large_content_and_restore_when_loaded(self):
        widget = QCDashboardWidget()

        # A missing section is a compact placeholder, not an empty table farm.
        assert all(child.isHidden() for child in widget._annotation_content)
        assert all(child.isHidden() for child in widget._intake_content)
        assert all(child.isHidden() for child in widget._reference_content)

        widget.set_qc_report(
            {
                "annotation": _annotation_report(),
                "intake": _intake_report(),
                "reference": _reference_report(),
            }
        )
        assert not widget._calibration_table.isHidden()
        assert not widget._confidence_table.isHidden()
        assert not widget._intake_table.isHidden()
        assert not widget._reference_table.isHidden()

        widget.set_qc_report({"annotation": None, "intake": None, "reference": None})
        assert all(child.isHidden() for child in widget._annotation_content)
        assert all(child.isHidden() for child in widget._intake_content)
        assert all(child.isHidden() for child in widget._reference_content)

    def test_malformed_scalar_values_render_neutral_unknowns(self):
        widget = QCDashboardWidget()
        widget.set_qc_report(
            {
                "annotation": {
                    "mass_calibration": {
                        "status": None,
                        "rms_residual_ppm": float("nan"),
                        "matched_lock_count": "not-a-number",
                        "excluded_locks": ["bad row", {"observed_mass": float("inf")}],
                    }
                },
                "intake": {
                    "checks": {
                        "header_ok": None,
                        "record_alignment_ok": "not checked",
                        "valid_event_fraction": "not-a-number",
                    }
                },
                "reference": {
                    "metrics": [
                        {"name": None, "status": None, "value": float("inf"), "threshold": "bad"}
                    ]
                },
            }
        )

        # Missing evidence is never presented as green zero or red failure.
        assert widget._rms_value_item is not None
        assert widget._rms_value_item.text() == "Not reported"
        assert widget._rms_value_item.foreground().color().name().lower() == "#64748b"
        assert widget._intake_table.item(0, 0).text() == "Unknown"
        assert widget._intake_table.item(0, 0).foreground().color().name().lower() == "#64748b"
        assert widget._intake_table.item(0, 1).text() == "Unknown"
        assert widget._intake_table.item(0, 2).text() == "Not reported"
        assert widget._reference_table.item(0, 1).text() == "Not reported"
        assert widget._reference_table.item(0, 1).foreground().color().name().lower() == "#64748b"
        assert widget._reference_table.item(0, 2).text() == "Not reported"

    def test_string_sections_degrade_to_compact_not_available(self):
        widget = QCDashboardWidget()
        widget.set_qc_report({"annotation": "invalid", "intake": "invalid", "reference": "invalid"})
        assert widget._annotation_placeholder.text() == "Not available"
        assert widget._intake_placeholder.text() == "Not available"
        assert widget._reference_placeholder.text() == "Not available"
        assert all(child.isHidden() for child in widget._annotation_content)

    def test_rms_ppm_color_coding(self):
        for ppm, expected_color in [(5.0, "#2e7d32"), (30.0, "#b26a00"), (100.0, "#c62828")]:
            widget = QCDashboardWidget()
            report = _annotation_report()
            report["mass_calibration"]["rms_residual_ppm"] = ppm
            widget.set_qc_report({"annotation": report})
            color = widget._rms_value_item.foreground().color().name().lower()
            assert color == expected_color, f"ppm={ppm}: {color} != {expected_color}"
            # Text still present (not color-only).
            assert widget._rms_value_item.text() != ""

    def test_retranslate_to_chinese(self):
        widget = QCDashboardWidget()
        widget.set_qc_report({"annotation": _annotation_report(), "intake": _intake_report()})
        widget.retranslate_ui("zh_CN")
        assert widget._title_label.text() == "QC 报告"
        assert widget._annotation_header.text() == "标注 QC"
        assert widget._calibration_table.horizontalHeaderItem(2).text() == "平方根斜率"
        assert widget._calibration_references_label.text() == "校准参考峰"
        assert widget._calibration_references_table.horizontalHeaderItem(5).text() == "用于拟合"
        assert widget._calibration_references_table.item(0, 5).text() == "已使用"
        assert widget._calibration_references_table.item(2, 5).text() == "已排除"
        assert widget._confidence_table.horizontalHeaderItem(0).text() == "标签"
        assert widget._confidence_table.horizontalHeaderItem(1).text() == "数量"
        widget.retranslate_ui("en")
        assert widget._title_label.text() == "QC Report"
        assert widget._confidence_table.horizontalHeaderItem(0).text() == "Label"
        assert widget._confidence_table.horizontalHeaderItem(1).text() == "Count"


class TestMainWindowIntegration:
    def test_qc_view_exists_and_switchable(self):
        from tof_sims_studio.ui.main_window import MainWindow

        window = MainWindow()
        assert "qc" in window._views
        assert window._qc_dashboard is not None
        # Switching via the shell works.
        window._show_main_view("qc")
        assert window._view_stack.currentWidget() is window._views["qc"]
        # Command bar exposes it.
        assert "qc" in window._view_bar._view_buttons

    def test_qc_view_translates(self):
        from tof_sims_studio.ui.main_window import MainWindow

        window = MainWindow()
        window.set_language("zh_CN")
        assert window._view_bar._view_buttons["qc"].text() == "QC"
        window.set_language("en")
        assert window._view_bar._view_buttons["qc"].text() == "QC"

    def test_load_qc_dashboard_reads_real_json(self, tmp_path):
        """End-to-end: build a fake qc/ dir, call _load_qc_dashboard, assert render."""
        import json

        from tof_sims_studio.ui.main_window import MainWindow

        window = MainWindow()
        qc_dir = tmp_path / "qc"
        qc_dir.mkdir()
        (qc_dir / "peak_annotation.json").write_text(
            json.dumps(_annotation_report()), encoding="utf-8"
        )
        (qc_dir / "qc_summary.json").write_text(json.dumps(_intake_report()), encoding="utf-8")
        window._load_qc_dashboard(tmp_path)
        # Annotation section populated.
        assert window._qc_dashboard._calibration_table.rowCount() == 1
        assert window._qc_dashboard._calibration_references_table.rowCount() == 4
        # Intake section populated.
        assert window._qc_dashboard._intake_table.rowCount() == 1
        # Reference (no file) -> placeholder shown.
        assert window._qc_dashboard._reference_placeholder.text() != ""

    def test_load_qc_dashboard_handles_malformed_json(self, tmp_path):
        """Malformed JSON degrades to a placeholder, never crashes."""
        from tof_sims_studio.ui.main_window import MainWindow

        window = MainWindow()
        qc_dir = tmp_path / "qc"
        qc_dir.mkdir()
        # Valid intake, malformed annotation.
        (qc_dir / "peak_annotation.json").write_text("{not valid json", encoding="utf-8")
        (qc_dir / "qc_summary.json").write_text(json.dumps(_intake_report()), encoding="utf-8")
        # Must not raise.
        window._load_qc_dashboard(tmp_path)
        # Annotation degraded to placeholder; intake still rendered.
        assert window._qc_dashboard._calibration_table.rowCount() == 0
        assert window._qc_dashboard._intake_table.rowCount() == 1

    def test_retranslate_covers_all_section_headers(self):
        """All three section headers + confidence label translate (CLAUDE.md bilingual)."""
        widget = QCDashboardWidget()
        widget.set_qc_report(
            {
                "annotation": _annotation_report(),
                "intake": _intake_report(),
                "reference": _reference_report(),
            }
        )
        widget.retranslate_ui("zh_CN")
        assert widget._annotation_header.text() == "标注 QC"
        assert widget._intake_header.text() == "入库 QC"
        assert widget._reference_header.text() == "参考对比"
        assert widget._confidence_label.text() == "置信度分布"
        # Placeholders translated too.
        widget.set_qc_report({"annotation": None, "intake": None, "reference": None})
        assert widget._annotation_placeholder.text() == "不可用"
