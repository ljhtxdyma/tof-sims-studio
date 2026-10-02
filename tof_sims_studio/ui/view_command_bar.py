"""Compact icon-first command bar in the PHI TOF-DR toolbar style.

The bar carries the two global file/analysis actions plus one button per
result workspace, each with a distinct semantic icon above a one-word label —
the dense, everything-visible layout used by the reference vendor software.
Icons come from ``ui.icons`` (crisp vector glyphs), not generic OS stock icons:
the earlier text-only design existed because repeated stock icons made views
indistinguishable; unique glyphs solve that without giving up scannability.
"""
from __future__ import annotations

from qtpy.QtCore import QSize, Qt, Signal
from qtpy.QtGui import QAction
from qtpy.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QToolButton,
    QWidget,
)

from tof_sims_studio.ui.i18n import normalize_language, translate
from tof_sims_studio.ui.icons import command_icon


_VIEWS = (
    ("spectrum", "Spectrum", "Show the total mass spectrum"),
    ("peaks", "Peaks", "Review and curate detected peaks"),
    ("images", "Images", "Show ion images"),
    ("profiles", "Profiles", "Show depth profiles and linescans"),
    ("volume", "3D", "Show the 3D ion volume"),
    ("qc", "QC", "Review quality-control evidence"),
)

_PRIMARY_TOOLS = (
    ("open", "Open", "open", "Open a PHI RAW data file"),
    ("auto", "Analyze", "analyze", "Run automated analysis"),
)


def _mirror_enabled(command: QAction, target: QToolButton) -> None:
    """Enable-mirror that survives the bound action's C++ object being deleted."""
    try:
        target.setEnabled(command.isEnabled())
    except RuntimeError:
        target.setEnabled(False)


class ViewCommandBar(QWidget):
    """Primary file actions followed by a segmented, text-first view switcher."""

    view_selected = Signal(str)
    tool_triggered = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("ViewCommandBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._language = "en"
        self._view_buttons: dict[str, QToolButton] = {}
        self._tool_buttons: dict[str, QToolButton] = {}
        self._translations: dict[QToolButton, tuple[str, str]] = {}
        self._view_group = QButtonGroup(self)
        self._view_group.setExclusive(True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 2, 8, 2)
        layout.setSpacing(2)

        # Follow the instrument workflow from left to right: acquire/open data,
        # run the primary analysis, then choose the result workspace.
        for key, label, icon, tip in _PRIMARY_TOOLS:
            layout.addWidget(self._make_primary_tool(key, label, icon, tip))
        layout.addWidget(self._divider())
        for key, label, tip in _VIEWS:
            layout.addWidget(self._make_view(key, label, tip))
        layout.addStretch(1)

    @property
    def view_keys(self) -> tuple[str, ...]:
        return tuple(key for key, _label, _tip in _VIEWS)

    @property
    def tool_keys(self) -> tuple[str, ...]:
        return tuple(key for key, _label, _icon, _tip in _PRIMARY_TOOLS)

    def set_active_view(self, key: str) -> None:
        button = self._view_buttons.get(key)
        if button is not None:
            button.setChecked(True)
            return

        # Auxiliary workspaces (for example System & Plugins) are opened from
        # menus, not represented as daily result tabs.  Do not leave the last
        # scientific view highlighted while an auxiliary page is active.
        self._view_group.setExclusive(False)
        for view_button in self._view_buttons.values():
            view_button.setChecked(False)
        self._view_group.setExclusive(True)

    def set_language(self, language: str) -> None:
        self._language = normalize_language(language)
        for button, (label_source, tip_source) in self._translations.items():
            label = translate(label_source, self._language)
            tip = translate(tip_source, self._language)
            button.setText(label)
            button.setToolTip(tip)
            button.setAccessibleName(label)
            button.setAccessibleDescription(tip)

    def bind_actions(self, actions: dict[str, QAction]) -> None:
        """Mirror canonical QAction availability on the two primary buttons."""
        for key, button in self._tool_buttons.items():
            action = actions.get(key)
            if action is None:
                raise KeyError(f"primary command action is not registered: {key}")
            # A deleted action wrapper (menu teardown before rebind) raises
            # RuntimeError on access — leave the button disabled, not crashed.
            try:
                enabled = action.isEnabled()
            except RuntimeError:
                enabled = False
            button.setEnabled(enabled)
            action.changed.connect(
                lambda command=action, target=button: _mirror_enabled(command, target)
            )

    def _make_view(self, key: str, label: str, tip: str) -> QToolButton:
        button = QToolButton()
        button.setObjectName("ViewNavButton")
        button.setCheckable(True)
        button.setAutoRaise(True)
        # TOF-DR-style dense navigation: distinct icon over a one-word label.
        button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        button.setIcon(command_icon(key, size=18))
        button.setIconSize(QSize(18, 18))
        button.setMinimumHeight(42)
        button.setMinimumWidth(54)
        button.setText(label)
        button.setToolTip(tip)
        button.setAccessibleName(label)
        button.setAccessibleDescription(tip)
        if key == "spectrum":
            button.setChecked(True)
        self._view_group.addButton(button)
        button.clicked.connect(lambda _=False, k=key: self.view_selected.emit(k))
        self._view_buttons[key] = button
        self._translations[button] = (label, tip)
        return button

    def _make_primary_tool(
        self, key: str, label: str, icon, tip: str
    ) -> QToolButton:
        button = QToolButton()
        button.setObjectName("PrimaryActionButton")
        # The primary workflow action keeps a light blue tint (not a solid
        # fill) so the bar stays uniform like the reference instrument toolbar.
        button.setProperty("variant", "primary" if key == "auto" else "secondary")
        button.setText(label)
        button.setToolTip(tip)
        button.setAccessibleName(label)
        button.setAccessibleDescription(tip)
        button.setIcon(command_icon(icon, size=18))
        button.setIconSize(QSize(18, 18))
        button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        button.setMinimumHeight(42)
        button.setMinimumWidth(58)
        button.setAutoRaise(False)
        button.clicked.connect(lambda _=False, k=key: self.tool_triggered.emit(k))
        self._tool_buttons[key] = button
        self._translations[button] = (label, tip)
        return button

    def _divider(self) -> QFrame:
        line = QFrame()
        line.setObjectName("ViewBarDivider")
        line.setFrameShape(QFrame.VLine)
        return line
