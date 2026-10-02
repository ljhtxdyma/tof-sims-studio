"""Header action remains readable in a short window and in either UI language."""
import pytest
from qtpy.QtCore import QPoint, QRect
from qtpy.QtWidgets import QPushButton, QScrollArea, QTableWidget, QTextEdit

from tof_sims_studio.ui.header_info_dialog import HeaderInfoDialog


@pytest.mark.parametrize("language,close_text,parameter", [("en", "Close", "Parameter"), ("zh_CN", "关闭", "参数")])
def test_full_audit_header_content_scrolls_while_close_stays_visible(qapp, language, close_text, parameter):
    fields = {"Polarity": "Positive", "Mass/Time": "0.3771141", "AcqPrimSpecies": "Bi"}
    dialog = HeaderInfoDialog(fields, "synthetic.raw", language=language)
    dialog.resize(500, 420)
    dialog.show()
    qapp.processEvents()
    scroll = dialog.findChild(QScrollArea, "RawHeaderScrollArea")
    close = dialog.findChild(QPushButton, "RawHeaderClose")
    all_fields = dialog.findChild(QTextEdit, "RawHeaderAllFields")
    assert close.text() == close_text
    assert all(table.horizontalHeaderItem(0).text() == parameter for table in dialog.findChildren(QTableWidget))
    assert dialog.height() <= 420
    assert dialog.rect().contains(QRect(close.mapTo(dialog, QPoint(0, 0)), close.size()))
    assert scroll.verticalScrollBar().maximum() > 0
    scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
    qapp.processEvents()
    visible_text = QRect(all_fields.mapTo(scroll.viewport(), QPoint(0, 0)), all_fields.size())
    assert scroll.viewport().rect().intersects(visible_text)
    assert "Mass/Time: 0.3771141" in all_fields.toPlainText()
    assert "AcqPrimSpecies: Bi" in all_fields.toPlainText()
    close.click()
    assert not dialog.isVisible()
