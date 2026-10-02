"""Native Qt history replacement must not expose a half-built item list."""

from dataclasses import replace
from datetime import datetime, timezone
import pytest
from qtpy.QtCore import Qt

from tof_sims_studio.core.operation_record import OperationRecord
from tof_sims_studio.ui.properties_panel import PropertiesPanel


def _records(prefix, count):
    return tuple(
        OperationRecord.create(
            operation_key="mass_calibration",
            title="Mass Calibration",
            status="success",
            summary=f"{prefix} operation {index}",
            dataset=f"{prefix}-{index}.raw",
            request_id=f"{prefix}-{index}",
            created_at=datetime(2026, 9, 7, 1, 2, index, tzinfo=timezone.utc),
        )
        for index in range(count)
    )


def _assert_labels(panel, records):
    assert panel.records == records
    assert panel._history.count() == len(records)
    for index, record in enumerate(records):
        item = panel._history.item(index)
        stamp = record.created_at.astimezone().strftime("%H:%M:%S")
        assert item.text() == (
            f"{stamp}  Mass Calibration  ·  {record.dataset}  ·  Success"
        )
        assert item.data(Qt.UserRole) == record.request_id


@pytest.mark.parametrize("selected_row", [0, 1, 3])
def test_replace_selected_history_is_atomic(qapp, uncaught_qt_errors, selected_row):
    panel = PropertiesPanel()
    panel.setAttribute(Qt.WA_ShowWithoutActivating)
    panel.setWindowOpacity(0)
    panel.show()
    panel._tabs.setCurrentWidget(panel._history)
    published = []
    panel.operation_published.connect(published.append)
    previous = _records("previous", 4)
    panel.replace_operations(previous)
    qapp.processEvents()
    panel._history.setCurrentRow(selected_row)
    assert panel.current_record is previous[selected_row]

    restored = _records("restored", 5)
    panel.replace_operations(restored)
    qapp.processEvents()

    assert uncaught_qt_errors == []
    _assert_labels(panel, restored)
    assert panel._history.currentRow() == len(restored) - 1
    assert panel.current_record is restored[-1]
    assert panel._result_summary.text() == restored[-1].summary
    assert published == []

    # A subsequent real selection must still reach the connected Qt slot.
    panel._history.setCurrentRow(1)
    assert panel.current_record is restored[1]
    assert panel._result_summary.text() == restored[1].summary
    panel.close()


def test_history_clear_restore_and_publish_preserve_selection(qapp, uncaught_qt_errors):
    panel = PropertiesPanel()
    panel.replace_operations(_records("old", 3))
    panel.replace_operations(())
    qapp.processEvents()
    assert panel.records == ()
    assert panel._history.count() == 0
    assert panel._history.currentRow() == -1
    assert panel.current_record is None
    assert panel._operation_header.isHidden()

    restored = _records("restored", 2)
    panel.replace_operations(restored)
    updated = replace(restored[0], summary="Updated result")
    panel.publish_operation(updated)
    _assert_labels(panel, (updated, restored[1]))
    assert panel._history.currentRow() == 0
    assert panel.current_record is updated
    assert panel._result_summary.text() == "Updated result"
    assert not panel._history.signalsBlocked()
    assert uncaught_qt_errors == []
    panel.close()
