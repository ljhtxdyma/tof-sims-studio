"""Professional instrument-style Qt theme for TOF-SIMS Studio."""
from __future__ import annotations

from pathlib import Path

from qtpy.QtGui import QFont, QFontDatabase
from qtpy.QtWidgets import QApplication, QWidget


INSTRUMENT_STYLE_SHEET = """
QMainWindow {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "Noto Sans CJK SC", "Source Han Sans SC", "Arial", "DejaVu Sans";
    font-size: 9pt;
    background: #edf2f7;
    color: #182331;
}
QWidget {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "Noto Sans CJK SC", "Source Han Sans SC", "Arial", "DejaVu Sans";
    font-size: 9pt;
    color: #182331;
}
QWidget#InstrumentShell {
    background: #edf2f7;
}
QMenuBar {
    background: #f7fafc;
    color: #172536;
    border-bottom: 1px solid #c8d5e1;
    padding: 2px 10px;
}
QMenuBar::item {
    padding: 6px 14px;
}
QMenuBar::item:selected {
    background: #e4eef7;
}
QMenu {
    background: #ffffff;
    color: #1d2733;
    border: 1px solid #b9c4d0;
}
QMenu::item {
    padding: 5px 22px;
}
QMenu::item:selected {
    background: #e3f0f8;
    color: #15364d;
}

QSplitter#WorkbenchSplitter::handle {
    background: #d6dee7;
    border-left: 1px solid #c8d1dc;
    border-right: 1px solid #c8d1dc;
}
QWidget#WorkflowPanel {
    background: #f3f6f8;
}
QWidget#WorkflowPanel {
    border-left: 1px solid #c8d1dc;
}

QDockWidget {
    color: #1d2733;
    titlebar-close-icon: none;
    titlebar-normal-icon: none;
}
QDockWidget::title {
    background: #f8fafc;
    border-top: 1px solid #c8d1dc;
    border-bottom: 1px solid #c8d1dc;
    padding: 6px 10px;
    text-align: left;
}
QStatusBar {
    background: #f8fafc;
    color: #5f6b7a;
    border-top: 1px solid #c8d1dc;
}

QLabel#PanelSubtitle,
QLabel#MutedText {
    color: #5f6b7a;
    font-size: 10px;
}
QLabel#PanelEyebrow {
    color: #0b5f8e;
    font-size: 9px;
    font-weight: 800;
}
QFrame#MetricCard,
QFrame#DashboardSection,
QFrame#RunStateCard {
    background: #ffffff;
    border: 1px solid #c8d1dc;
    border-radius: 4px;
}
QLabel#MetricValue {
    color: #1d2733;
    font-size: 11px;
    font-weight: 700;
}
QLabel#SectionTitle {
    color: #162233;
    font-size: 10px;
    font-weight: 800;
}
QFrame#StatusMatrixRow {
    background: #f8fafc;
    border: 1px solid #d9e1ea;
    border-radius: 4px;
}
QLabel#StatusMatrixName {
    color: #1d2733;
    font-size: 9px;
    font-weight: 700;
    padding: 3px 6px;
}
QLabel#StatusMatrixState {
    color: #4e5d6d;
    background: #eef2f6;
    border-left: 1px solid #d9e1ea;
    font-size: 8px;
    font-weight: 800;
    padding: 3px 6px;
    min-width: 58px;
}
QLabel#StatusMatrixState[state="ready"],
QLabel#StatusMatrixState[state="active"] {
    color: #1f6845;
    background: #e9f4ee;
}
QLabel#StatusMatrixState[state="candidate"],
QLabel#StatusMatrixState[state="pending"],
QLabel#StatusMatrixState[state="gated"] {
    color: #8a5c0a;
    background: #fff5dd;
}
QLabel#RunState {
    color: #64748b;
    font-size: 16px;
    font-weight: 800;
}
QLabel#RunState[state="ready"],
QLabel#RunState[state="complete"] {
    color: #1f6845;
}
QLabel#RunState[state="running"] {
    color: #1268b3;
}
QLabel#RunState[state="warning"] {
    color: #9a6700;
}
QLabel#RunState[state="failed"] {
    color: #b4232f;
}
QLabel[role="statusChip"] {
    color: #314154;
    background: #eef2f6;
    border: 1px solid #c8d1dc;
    border-radius: 4px;
    padding: 4px 8px;
    font-size: 9px;
    font-weight: 800;
}
QLabel[role="statusChip"][state="active"] {
    color: #1f6845;
    border-color: #8fb99f;
    background: #e9f4ee;
}
QLabel[role="statusChip"][state="warning"] {
    color: #8a5c0a;
    border-color: #dfbd70;
    background: #fff5dd;
}

QTabWidget#AnalysisTabs::pane,
QTabWidget#InspectorTabs::pane {
    background: #ffffff;
    border: 1px solid #c8d1dc;
}
QTabBar::tab {
    color: #4e5d6d;
    background: #e8edf3;
    border: 1px solid #c8d1dc;
    border-bottom: 0;
    padding: 6px 12px;
    min-width: 84px;
}
QTabBar::tab:selected {
    color: #162233;
    background: #ffffff;
    border-top: 2px solid #0b6fa4;
}

QTreeView,
QTextEdit,
QTableView,
QTableWidget,
QListView {
    background: #ffffff;
    color: #1d2733;
    border: 1px solid #c8d1dc;
    selection-background-color: #cfe5f3;
    selection-color: #162233;
}
QTextEdit {
    background: #fbfcfe;
    font-family: "Consolas", "Cascadia Mono", "Microsoft YaHei UI", "Segoe UI", monospace;
    font-size: 9pt;
}
QTableWidget#MethodTable {
    background: #ffffff;
    alternate-background-color: #f6f8fb;
    gridline-color: #d9e1ea;
}
QTableWidget::item {
    border-bottom: 1px solid #eef2f6;
    padding: 3px;
}
QTableWidget::item:selected,
QTreeView::item:selected {
    background: #cfe5f3;
    color: #162233;
}
QTreeView::item {
    min-height: 23px;
}
QHeaderView::section {
    background: #e8edf3;
    color: #314154;
    border: 0;
    border-right: 1px solid #c8d1dc;
    padding: 5px;
    font-weight: 700;
}

QPushButton {
    color: #1d2733;
    background: #ffffff;
    border: 1px solid #b9c4d0;
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 700;
    min-height: 20px;
}
QPushButton:hover {
    background: #e8f3fa;
    border-color: #6aa6c8;
}
QPushButton#PrimaryCommandButton {
    color: #ffffff;
    background: #0b6fa4;
    border-color: #095a86;
}
QPushButton#SecondaryCommandButton {
    color: #1d2733;
    background: #f8fafc;
}
QLineEdit,
QComboBox,
QSpinBox,
QDoubleSpinBox {
    color: #1d2733;
    background: #ffffff;
    border: 1px solid #b9c4d0;
    border-radius: 4px;
    padding: 5px;
}

QToolBar {
    background: #f8fafc;
    border: 0;
    spacing: 5px;
    padding: 5px;
}
QSlider::groove:horizontal {
    height: 4px;
    background: #ccd6e0;
}
QSlider::handle:horizontal {
    background: #0b6fa4;
    border: 1px solid #095a86;
    width: 14px;
    margin: -5px 0;
    border-radius: 7px;
}
QScrollBar:vertical,
QScrollBar:horizontal {
    background: #eef2f6;
    border: 0;
    margin: 0;
}
QScrollBar::handle:vertical,
QScrollBar::handle:horizontal {
    background: #aeb9c6;
    border-radius: 4px;
}

QFrame#CommandToolbar {
    background: #eef4f9;
    border-bottom: 1px solid #c8d5e1;
}
QToolButton#ToolbarButton {
    color: #173047;
    background: #ffffff;
    border: 1px solid #b7c8d6;
    border-radius: 4px;
    padding: 3px 2px;
    font-size: 10px;
    font-weight: 700;
}
QToolButton#ToolbarButton:hover {
    background: #e6f2fa;
    border-color: #6aa6c8;
}
QToolButton#ToolbarButton:checked,
QToolButton#ToolbarButton[accent="true"] {
    color: #ffffff;
    background: #0b73a8;
    border-color: #095c86;
}
QToolButton#ToolbarButton:pressed {
    background: #d7ecf8;
}
QFrame#ToolbarSeparator {
    background: #cdd9e4;
    max-width: 1px;
    min-width: 1px;
    margin: 4px 3px;
}

/* --- Single-viewer shell (compact clinical chrome) --- */
QWidget#ViewCommandBar {
    background: #f7fafc;
    border-bottom: 1px solid #c8d5e1;
}
QToolButton#PrimaryActionButton {
    color: #ffffff;
    background: #0b6fa4;
    border: 1px solid #095a86;
    border-radius: 4px;
    padding: 4px 10px;
    font-weight: 800;
}
QToolButton#PrimaryActionButton:hover {
    background: #0d82bd;
    border-color: #07537d;
}
QToolButton#PrimaryActionButton:pressed {
    background: #095a86;
}
QToolButton#ViewNavButton {
    color: #405266;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 5px 9px;
    font-weight: 700;
}
QToolButton#ViewNavButton:hover {
    color: #173d57;
    background: #e9f2fa;
    border-color: #c6dbe9;
}
QToolButton#ViewNavButton:checked {
    color: #0b4f78;
    background: #d9ecf9;
    border-color: #7fb4d6;
    font-weight: 800;
}
QToolButton#ViewNavButton:focus,
QToolButton#PrimaryActionButton:focus,
QToolButton#SpectrumToolButton:focus {
    border: 1px solid #287fae;
}
QFrame#ViewBarDivider {
    color: #cdd9e4;
    max-width: 1px;
    margin: 4px 4px;
}
QWidget#FileListPanel {
    background: #f3f6f8;
    border-left: 1px solid #c8d1dc;
}
QLabel#FileListTitle {
    color: #56657a;
    font-size: 10px;
    font-weight: 700;
}
QListWidget#FileList {
    background: #f3f6f8;
    border: 0;
    font-size: 10px;
}
QListWidget#FileList::item {
    padding: 3px 7px;
    border-bottom: 1px solid #e2e9f0;
}
QListWidget#FileList::item:selected {
    background: #d9ecf9;
    color: #0b4f78;
    border-left: 2px solid #2c79a8;
}
QStackedWidget#ViewStack {
    background: #ffffff;
}
QWidget#ViewToolStrip {
    background: #f4f8fb;
    border-bottom: 1px solid #dbe4ec;
}
QToolButton#SpectrumToolButton {
    color: #30465b;
    background: #ffffff;
    border: 1px solid #c0ceda;
    border-radius: 4px;
    padding: 3px 9px;
    font-weight: 700;
}
QToolButton#SpectrumToolButton:hover {
    background: #e9f2fa;
    border-color: #84b2cf;
}
QToolButton#SpectrumToolButton:checked {
    color: #ffffff;
    background: #0b6fa4;
    border-color: #095a86;
}
QPushButton:disabled,
QPushButton#PrimaryCommandButton:disabled,
QToolButton#PrimaryActionButton:disabled,
QToolButton#ViewNavButton:disabled,
QToolButton#SpectrumToolButton:disabled {
    color: #8a96a3;
    background: #edf1f5;
    border: 1px solid #d4dce4;
}
QLabel#ViewStripTitle {
    color: #25455f;
    font-size: 11px;
    font-weight: 700;
}
QLabel#ViewStripHint {
    color: #7d8fa3;
    font-size: 10px;
}
QFrame#PeakControlBar,
QFrame#PeakTablePane {
    background: #ffffff;
    border: 1px solid #d2dce5;
    border-radius: 4px;
}
QLabel#ControlGroupLabel {
    color: #42576b;
    font-size: 9px;
    font-weight: 800;
}
QTabWidget#VolumeControlTabs::pane {
    background: #ffffff;
    border: 1px solid #c8d1dc;
}
QTabWidget#VolumeControlTabs QTabBar::tab {
    min-width: 56px;
    padding: 5px 8px;
}
QPushButton#VolumeActionButton {
    text-align: left;
}
QDockWidget#RunInspectorDock {
    background: #ffffff;
    border-left: 1px solid #b8c8d8;
}
QWidget#CanvasHostView {
    background: #ffffff;
}

/* -------------------------------------------------------------------------
   Light blue instrument refresh

   TOF-DR's dense two-level command surface is translated into a calm,
   contemporary light shell.  These rules intentionally come last so this is
   the single active presentation layer for the live workspace: white working
   surfaces, blue navigation, restrained blue-grey copy, and one consistent
   interaction colour across menus, command bars, controls, and selections.
   ------------------------------------------------------------------------- */
QMainWindow,
QWidget {
    font-family: "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans CJK SC", "Arial", sans-serif;
    font-size: 10pt;
    color: #17324d;
}
QMainWindow,
QWidget#InstrumentShell,
QStackedWidget#ViewStack {
    background: #f4f8fc;
}

QMenuBar {
    color: #17324d;
    background: #ffffff;
    border: 0;
    border-bottom: 1px solid #d5e2ec;
    padding: 2px 12px;
}
QMenuBar::item {
    color: #17324d;
    background: transparent;
    border-radius: 4px;
    padding: 7px 12px;
}
QMenuBar::item:selected,
QMenuBar::item:pressed {
    color: #1268b3;
    background: #eaf3fc;
}
QMenu {
    color: #17324d;
    background: #ffffff;
    border: 1px solid #d5e2ec;
    padding: 6px;
}
QMenu::item {
    background: transparent;
    border-radius: 4px;
    padding: 7px 34px 7px 28px;
}
QMenu::item:selected {
    color: #1268b3;
    background: #eaf3fc;
}
QMenu::item:disabled {
    color: #96a5b3;
    background: transparent;
}
QMenu::separator {
    height: 1px;
    margin: 5px 10px;
    background: #e3ebf2;
}

QWidget#ViewCommandBar {
    background: #ffffff;
    border: 0;
    border-bottom: 1px solid #d5e2ec;
}
QToolButton#ViewNavButton {
    color: #355a78;
    background: transparent;
    border: 0;
    border-bottom: 3px solid transparent;
    border-radius: 0;
    padding: 2px 5px 1px 5px;
    font-weight: 600;
}
QToolButton#ViewNavButton:hover {
    color: #1268b3;
    background: #eaf3fc;
    border: 0;
    border-bottom: 3px solid #91bde2;
}
QToolButton#ViewNavButton:checked {
    color: #1268b3;
    background: #d9ebfb;
    border: 0;
    border-bottom: 3px solid #1268b3;
    font-weight: 600;
}
QToolButton#PrimaryActionButton {
    border-radius: 6px;
    padding: 2px 6px;
    font-weight: 600;
}
QToolButton#PrimaryActionButton[variant="secondary"] {
    color: #1268b3;
    background: #ffffff;
    border: 1px solid #8fb8d9;
}
QToolButton#PrimaryActionButton[variant="secondary"]:hover {
    color: #0b5795;
    background: #eaf3fc;
    border-color: #2c82c9;
}
QToolButton#PrimaryActionButton[variant="secondary"]:pressed {
    background: #d9ebfb;
}
QToolButton#PrimaryActionButton[variant="primary"] {
    color: #0b5795;
    background: #eaf3fc;
    border: 1px solid #2c82c9;
}
QToolButton#PrimaryActionButton[variant="primary"]:hover {
    color: #0b5795;
    background: #d9ebfb;
    border-color: #1268b3;
}
QToolButton#PrimaryActionButton[variant="primary"]:pressed {
    background: #c9e1f7;
    border-color: #0b5795;
}
QToolButton#PrimaryActionButton:focus,
QToolButton#ViewNavButton:focus {
    border-top: 1px solid #2c82c9;
    border-left: 1px solid #2c82c9;
    border-right: 1px solid #2c82c9;
}
QFrame#ViewBarDivider {
    color: #d5e2ec;
    background: #d5e2ec;
    min-width: 1px;
    max-width: 1px;
    margin: 8px 8px;
}

QWidget#ContextActionBar {
    background: #f7fafd;
    border: 0;
    border-bottom: 1px solid #d5e2ec;
}
QLabel#ContextBarTitle {
    color: #123b63;
    font-weight: 700;
    padding: 0 4px;
}
QFrame#ContextBarDivider {
    color: #d5e2ec;
    background: #d5e2ec;
    min-width: 1px;
    max-width: 1px;
    margin: 7px 7px;
}
QToolButton#ContextActionButton,
QToolButton#ContextMoreButton {
    color: #285777;
    background: #ffffff;
    border: 1px solid #d5e2ec;
    border-radius: 5px;
    padding: 2px 6px;
    min-height: 20px;
    font-weight: 600;
}
QToolButton#ContextActionButton:hover,
QToolButton#ContextMoreButton:hover {
    color: #1268b3;
    background: #eaf3fc;
    border-color: #91bde2;
}
QToolButton#ContextActionButton:checked,
QToolButton#ContextMoreButton:checked {
    color: #0b5795;
    background: #d9ebfb;
    border-color: #6ba4d1;
}
QToolButton#ContextActionButton:pressed,
QToolButton#ContextMoreButton:pressed {
    background: #c9e1f7;
}
QToolButton#ContextActionButton:focus,
QToolButton#ContextMoreButton:focus {
    border: 2px solid #2c82c9;
    padding: 3px 7px;
}

QWidget#ViewToolStrip {
    background: #ffffff;
    border: 0;
    border-bottom: 1px solid #d5e2ec;
}
QLabel#ViewStripTitle {
    color: #123b63;
    font-size: 10pt;
    font-weight: 600;
}
QToolButton#SpectrumToolButton {
    color: #285777;
    background: #ffffff;
    border: 1px solid #d5e2ec;
    border-radius: 6px;
    padding: 4px 10px;
    font-weight: 600;
    min-height: 22px;
}
QToolButton#SpectrumToolButton:hover {
    color: #1268b3;
    background: #eaf3fc;
    border-color: #91bde2;
}
QToolButton#SpectrumToolButton:checked {
    color: #0b5795;
    background: #d9ebfb;
    border-color: #6ba4d1;
}
QToolButton#SpectrumToolButton:pressed {
    background: #c9e1f7;
}
QToolButton#SpectrumToolButton:focus {
    border: 2px solid #2c82c9;
    padding: 3px 9px;
}

QPushButton {
    color: #285777;
    background: #ffffff;
    border: 1px solid #d5e2ec;
    border-radius: 6px;
    padding: 5px 10px;
    min-height: 22px;
    font-weight: 600;
}
QPushButton:hover {
    color: #1268b3;
    background: #eaf3fc;
    border-color: #91bde2;
}
QPushButton:pressed {
    background: #d9ebfb;
    border-color: #6ba4d1;
}
QPushButton[variant="primary"],
QPushButton#PrimaryCommandButton {
    color: #ffffff;
    background: #1268b3;
    border-color: #1268b3;
}
QPushButton[variant="primary"]:hover,
QPushButton#PrimaryCommandButton:hover {
    background: #0f79c8;
    border-color: #0f79c8;
}
QPushButton[variant="danger"] {
    color: #b12f3d;
    background: #ffffff;
    border-color: #e2a9af;
}
QPushButton[variant="danger"]:hover {
    color: #ffffff;
    background: #c23a46;
    border-color: #c23a46;
}
QPushButton:focus,
QLineEdit:focus,
QComboBox:focus,
QSpinBox:focus,
QDoubleSpinBox:focus,
QAbstractItemView:focus {
    border: 2px solid #2c82c9;
}

QLineEdit,
QComboBox,
QSpinBox,
QDoubleSpinBox {
    color: #17324d;
    background: #ffffff;
    border: 1px solid #d5e2ec;
    border-radius: 6px;
    padding: 5px 8px;
    min-height: 22px;
    selection-background-color: #d9ebfb;
    selection-color: #17324d;
}
QPushButton:disabled,
QToolButton:disabled,
QLineEdit:disabled,
QComboBox:disabled,
QSpinBox:disabled,
QDoubleSpinBox:disabled,
QListWidget:disabled {
    color: #96a5b3;
    background: #f0f4f7;
    border-color: #dce5ec;
}

QTreeView,
QTextEdit,
QTableView,
QTableWidget,
QListView {
    color: #17324d;
    background: #ffffff;
    alternate-background-color: #f7fafd;
    border: 1px solid #d5e2ec;
    border-radius: 6px;
    gridline-color: transparent;
    selection-background-color: #d9ebfb;
    selection-color: #123b63;
}
QTableWidget::item {
    border: 0;
    border-bottom: 1px solid #e9f0f5;
    padding: 5px 8px;
}
QTableWidget::item:hover,
QTreeView::item:hover,
QListView::item:hover {
    background: #eaf3fc;
}
QTableWidget::item:selected,
QTreeView::item:selected,
QListView::item:selected {
    color: #123b63;
    background: #d9ebfb;
}
QHeaderView::section,
QTableCornerButton::section {
    color: #355a78;
    background: #f7fafd;
    border: 0;
    border-bottom: 1px solid #d5e2ec;
    padding: 7px 8px;
    font-weight: 600;
}

QTabBar::tab {
    color: #5c7185;
    background: transparent;
    border: 0;
    border-bottom: 3px solid transparent;
    padding: 8px 12px 6px 12px;
    min-width: 0;
    font-weight: 600;
}
QTabBar::tab:hover {
    color: #1268b3;
    background: #eaf3fc;
}
QTabBar::tab:selected {
    color: #1268b3;
    background: #ffffff;
    border: 0;
    border-bottom: 3px solid #1268b3;
}
QTabWidget#WorkspaceSidebar::pane {
    background: #f7fafd;
    border: 0;
    border-left: 1px solid #d5e2ec;
    border-top: 1px solid #d5e2ec;
}
QTabWidget#WorkspaceSidebar QTabBar {
    background: #f7fafd;
}
QTabWidget#WorkspaceSidebar QTabBar::tab {
    min-width: 0;
    padding: 8px 4px 6px 4px;
}
QTabWidget#VolumeControlTabs::pane {
    background: #ffffff;
    border: 1px solid #d5e2ec;
}
QTabWidget#VolumeControlTabs QTabBar::tab {
    min-width: 56px;
    padding: 7px 8px 5px 8px;
}

QFrame#PeakControlBar,
QFrame#PeakTablePane,
QFrame#MetricCard,
QFrame#DashboardSection,
QFrame#RunStateCard {
    background: #ffffff;
    border: 1px solid #d5e2ec;
    border-radius: 8px;
}
QFrame#PeakTablePane QLabel#SectionTitle {
    color: #123b63;
    font-size: 10pt;
    font-weight: 600;
    padding: 10px 12px 5px 12px;
}
QLabel#SectionTitle,
QLabel#DashboardPageTitle {
    color: #123b63;
    font-size: 12pt;
    font-weight: 600;
}
QLabel#SectionTitle {
    font-size: 10pt;
}
QLabel#DashboardStatus {
    color: #5c7185;
    font-size: 9pt;
}
QScrollArea#DashboardScrollArea {
    background: #f4f8fc;
    border: 0;
}
QLabel#PanelEyebrow,
QLabel#ControlGroupLabel {
    color: #355a78;
    font-size: 9pt;
    font-weight: 600;
}
QLabel#PanelSubtitle,
QLabel#MutedText,
QLabel#FileListTitle,
QLabel#EvidenceLabel {
    color: #5c7185;
    font-size: 9pt;
}

QWidget#FileListPanel,
QWidget#WorkflowPanel {
    background: #f7fafd;
    border: 0;
}
QListWidget#FileList {
    color: #285777;
    background: #f7fafd;
    border: 0;
    border-radius: 0;
    font-size: 9pt;
}
QListWidget#FileList::item {
    border: 0;
    border-bottom: 1px solid #e3ebf2;
    padding: 7px 9px;
}
QListWidget#FileList::item:selected {
    color: #1268b3;
    background: #d9ebfb;
    border-left: 3px solid #1268b3;
}

QWidget#VolumeViewerTab,
QScrollArea#VolumeSourceScroll {
    background: #f7fafd;
    border: 0;
}
QWidget#CanvasHostView {
    background: #f7fafd;
}
QWidget#CanvasHostView QLabel#ViewStripTitle {
    color: #123b63;
    background: #ffffff;
    border-bottom: 1px solid #d5e2ec;
    padding: 7px 10px;
}
QWidget#CanvasHostView QWidget#CanvasBody,
QWidget#CanvasHostView QLabel#CanvasEmptyState {
    color: #5c7185;
    background: #f7fafd;
}
QWidget#CanvasHostView QLabel#CanvasEmptyState {
    font-size: 10pt;
    padding: 28px;
}

QSplitter::handle {
    background: #e3ebf2;
}
QSplitter::handle:hover {
    background: #91bde2;
}
QSplitter::handle:horizontal {
    width: 5px;
}
QSplitter::handle:vertical {
    height: 5px;
}

QScrollBar:vertical {
    width: 12px;
    margin: 2px;
    background: transparent;
}
QScrollBar:horizontal {
    height: 12px;
    margin: 2px;
    background: transparent;
}
QScrollBar::handle:vertical,
QScrollBar::handle:horizontal {
    background: #b8cada;
    border-radius: 4px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    min-height: 32px;
}
QScrollBar::handle:horizontal {
    min-width: 32px;
}
QScrollBar::handle:vertical:hover,
QScrollBar::handle:horizontal:hover {
    background: #88a9c4;
}
QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-line:horizontal,
QScrollBar::sub-line:horizontal {
    width: 0;
}
QScrollBar::add-page:vertical,
QScrollBar::sub-page:vertical,
QScrollBar::add-page:horizontal,
QScrollBar::sub-page:horizontal {
    background: transparent;
}

QStatusBar {
    color: #5c7185;
    background: #ffffff;
    border-top: 1px solid #d5e2ec;
    min-height: 26px;
}
QStatusBar::item {
    border: 0;
}
QLabel#PlotCoordinateReadout {
    color: #155d91;
    background: #eef7ff;
    border: 1px solid #bed8ec;
    border-radius: 4px;
    padding: 3px 9px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 8pt;
    font-weight: 600;
}
QLabel[role="statusChip"] {
    color: #4e6880;
    background: #f0f4f7;
    border: 1px solid #d5e2ec;
    border-radius: 10px;
    padding: 3px 9px;
    font-size: 8pt;
    font-weight: 600;
}
QLabel[role="statusChip"][state="neutral"] {
    color: #5c7185;
    background: #f4f7fa;
    border-color: #dce5ec;
}
QLabel[role="statusChip"][state="info"] {
    color: #1268b3;
    background: #eaf3fc;
    border-color: #9cc2e1;
}
QLabel[role="statusChip"][state="active"] {
    color: #166f4d;
    background: #e8f5ef;
    border-color: #9ac8b4;
}
QLabel[role="statusChip"][state="warning"] {
    color: #8c5e00;
    background: #fff5da;
    border-color: #e0c277;
}
QLabel[role="statusChip"][state="danger"] {
    color: #aa2b39;
    background: #fff0f1;
    border-color: #e3a7ae;
}
QProgressBar#TaskProgress {
    min-height: 18px;
    max-height: 18px;
    color: #244d6d;
    background: #edf4fa;
    border: 1px solid #b8d2e6;
    border-radius: 4px;
    text-align: center;
}
QProgressBar#TaskProgress::chunk {
    background: #2d8fd5;
    border-radius: 3px;
}
QPushButton#TaskCancelButton {
    min-height: 22px;
    padding: 2px 8px;
    color: #8c3340;
    background: #fff7f7;
    border: 1px solid #dfb6bc;
    border-radius: 4px;
}
QPushButton#TaskCancelButton:hover {
    background: #ffebed;
    border-color: #c9818b;
}

/* Guided spectrum start state: visible only until a dataset is plotted. */
QScrollArea#SpectrumStartScroll,
QWidget#SpectrumStartPage {
    background: #f5f9fd;
    border: 0;
}
QLabel#StartEyebrow,
QLabel#StartSectionLabel,
QLabel#InfoCardEyebrow {
    color: #2c82c9;
    font-size: 12pt;
    font-weight: 700;
    letter-spacing: 1px;
}
QLabel#StartTitle {
    color: #123b63;
    font-size: 27pt;
    font-weight: 650;
}
QLabel#StartSubtitle {
    color: #587187;
    font-size: 13pt;
}
QLabel#StartStatus {
    color: #1268b3;
    background: #e7f2fc;
    border: 1px solid #9bc3e4;
    border-radius: 14px;
    padding: 8px 16px;
    font-size: 11pt;
    font-weight: 700;
}
QFrame#WorkflowStepCard {
    background: #fbfdff;
    border: 1px solid #e4edf5;
    border-radius: 6px;
}
QFrame#WorkflowStepCard:hover {
    background: #fbfdff;
    border-color: #91bde2;
}
QLabel#WorkflowStepNumber {
    color: #1268b3;
    font-size: 14pt;
    font-weight: 700;
}
QLabel#WorkflowCardTitle,
QLabel#InfoCardTitle {
    color: #123b63;
    font-size: 14pt;
    font-weight: 650;
}
QLabel#WorkflowCardDetail,
QLabel#InfoCardDetail {
    color: #587187;
    font-size: 12.5pt;
}
QFrame#StartInfoCard {
    border-left: 3px solid #2c82c9;
}
QLabel#StartFootnote {
    color: #6a7f91;
    background: #edf5fb;
    border: 1px solid #d5e6f3;
    border-radius: 6px;
    padding: 9px 12px;
    font-size: 8.5pt;
}
QWidget#StartHeroPanel {
    background: #ffffff;
    border: 1px solid #dbe7f1;
    border-radius: 12px;
}
/* Primary call to action on the no-data page: the only control an operator
   needs before a dataset exists. */
QToolButton#StartPrimaryButton {
    background: #1268b3;
    color: #ffffff;
    border: 0;
    border-radius: 9px;
    padding: 13px 34px;
    font-size: 15pt;
    font-weight: 650;
}
QToolButton#StartPrimaryButton:hover {
    background: #0f5896;
}
QToolButton#StartPrimaryButton:pressed {
    background: #0d4a80;
}
QLabel#StartActionHint {
    color: #6a7f91;
    font-size: 13pt;
}
QLabel#StartAssurance {
    color: #587187;
    font-size: 9pt;
}
QToolButton#RecentFileCard {
    background: #f4f8fc;
    color: #17456f;
    border: 1px solid #d5e2ec;
    border-radius: 8px;
    padding: 11px 22px;
    font-size: 13pt;
    font-weight: 600;
    text-align: left;
}
QToolButton#RecentFileCard:hover {
    background: #e9f2fa;
    border-color: #91bde2;
}
QLabel#StartRecentEmpty {
    color: #8fa4b6;
    font-size: 13pt;
}
QLabel#StartFlowArrow {
    color: #a8c6de;
    font-size: 13pt;
    font-weight: 700;
}

QToolTip {
    color: #ffffff;
    background: #17324d;
    border: 1px solid #2c82c9;
    padding: 5px 7px;
}
"""


def configure_application_font() -> None:
    """Install a robust UI font fallback for deployed and offscreen runs."""
    app = QApplication.instance()
    if app is None:
        return

    for font_path in _candidate_font_paths():
        if font_path.exists():
            QFontDatabase.addApplicationFont(str(font_path))
            break

    app.setFont(QFont(_preferred_ui_font_family(), 10))


def apply_instrument_theme(widget: QWidget) -> None:
    """Apply the local professional instrument theme to a Qt widget tree."""
    configure_application_font()
    widget.setStyleSheet(INSTRUMENT_STYLE_SHEET)


def _candidate_font_paths() -> list[Path]:
    candidates = [
        Path(r"C:\Windows\Fonts\msyh.ttc"),
        Path(r"C:\Windows\Fonts\msyhbd.ttc"),
        Path(r"C:\Windows\Fonts\simhei.ttf"),
        Path(r"C:\Windows\Fonts\simsun.ttc"),
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path(r"C:\Windows\Fonts\arial.ttf"),
    ]
    try:
        import matplotlib

        candidates.append(
            Path(matplotlib.get_data_path()) / "fonts" / "ttf" / "DejaVuSans.ttf"
        )
    except Exception:
        return candidates
    return candidates


def _preferred_ui_font_family() -> str:
    preferred = (
        "Microsoft YaHei UI",
        "Microsoft YaHei",
        "Segoe UI",
        "Noto Sans CJK SC",
        "Source Han Sans SC",
        "Arial",
        "DejaVu Sans",
    )
    try:
        families = set(QFontDatabase.families())
    except Exception:
        return "Segoe UI"
    for family in preferred:
        if family in families:
            return family
    return "Arial"
