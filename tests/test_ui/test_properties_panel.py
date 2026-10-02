"""Tests for properties panel widget."""

from qtpy.QtCore import Qt
from qtpy.QtWidgets import QHeaderView

from tof_sims_studio.ui.properties_panel import PropertiesPanel
from tof_sims_studio.core.operation_record import OperationRecord


class TestPropertiesPanel:
    def test_create_panel_has_text_area(self):
        panel = PropertiesPanel()
        assert panel.text_area is not None

    def test_display_metadata(self):
        panel = PropertiesPanel()
        meta = {"instrument": "nanoTOF3+", "pixels": "256", "polarity": "Positive"}
        panel.display_metadata(meta)
        text = panel.text_area.toPlainText()
        assert "instrument" in text
        assert "nanoTOF3+" in text

    def test_log_message(self):
        panel = PropertiesPanel()
        panel.log("Loading file...")
        text = panel.text_area.toPlainText()
        assert "Loading file..." in text

    def test_clear_log(self):
        panel = PropertiesPanel()
        panel.log("Test message")
        panel.clear_log()
        text = panel.text_area.toPlainText()
        assert text == ""

    def test_publish_operation_shows_parameters_results_and_evidence(self):
        panel = PropertiesPanel()
        record = OperationRecord.create(
            operation_key="mass_calibration",
            title="Mass Calibration",
            status="success",
            summary="Calibration applied",
            dataset="sample.raw",
            parameters={"Model": "linear_sqrt_mass"},
            results={"RMS residual (ppm)": 3.2},
            evidence_columns=("Formula", "Residual (ppm)"),
            evidence_rows=(("Si", -1.2), ("Ga", 2.1)),
            notes=("Peak annotations were invalidated.",),
        )

        panel.publish_operation(record)

        assert panel.current_record is record
        assert panel.records == (record,)
        assert panel._history.count() == 1
        assert panel._result_title.text() == "Mass Calibration"
        assert panel._evidence_table.rowCount() == 2
        assert (
            panel._evidence_table.horizontalHeader().sectionResizeMode(0)
            == QHeaderView.ResizeToContents
        )
        assert panel._result_status.property("state") == "active"

    def test_operation_history_retranslates_without_losing_records(self):
        panel = PropertiesPanel()
        panel.publish_operation(
            OperationRecord.create(
                operation_key="mass_calibration",
                title="Mass Calibration",
                status="warning",
                summary="Calibration applied",
            )
        )

        panel.set_language("zh_CN")

        assert panel.records[0].title == "Mass Calibration"
        assert panel._result_title.text() == "质量校准"
        assert "质量校准" in panel._history.item(0).text()

    def test_mass_evidence_row_emits_linked_spectrum_target(self):
        panel = PropertiesPanel()
        record = OperationRecord.create(
            operation_key="peak_search",
            title="Peak Search",
            status="success",
            summary="Peaks detected",
            evidence_columns=("Peak #", "Centroid m/z", "Intensity"),
            evidence_rows=((1, "28.123456", 1000.0),),
        )
        selected = []
        panel.evidence_mass_selected.connect(selected.append)

        panel.publish_operation(record)
        panel._evidence_table.cellClicked.emit(0, 0)

        assert panel._tabs.currentWidget() is panel._evidence_page
        assert not panel._evidence_hint.isHidden()
        assert selected == [28.123456]
        assert panel._evidence_table.item(0, 1).data(Qt.UserRole) == "spectrum-mass"

    def test_non_mass_evidence_does_not_offer_spectrum_navigation(self):
        panel = PropertiesPanel()
        panel.publish_operation(
            OperationRecord.create(
                operation_key="pca",
                title="PCA",
                status="success",
                summary="PCA complete",
                evidence_columns=("Component", "Explained variance (%)"),
                evidence_rows=(("PC1", 75.0),),
            )
        )
        selected = []
        panel.evidence_mass_selected.connect(selected.append)

        panel._evidence_table.cellClicked.emit(0, 0)

        assert panel._evidence_hint.isHidden()
        assert selected == []
