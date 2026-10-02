"""Responsive, view-specific access to the application's canonical actions."""
from __future__ import annotations

from collections.abc import Mapping

from qtpy.QtCore import QEvent, QSize, QTimer, Qt
from qtpy.QtGui import QAction
from qtpy.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from tof_sims_studio.ui.i18n import normalize_language, translate
from tof_sims_studio.ui.icons import command_icon, has_icon


# Each entry separates the small, stable set of commands used while reading the
# active result from secondary workflow commands.  Secondary commands remain in
# the More menu even on a wide display: available width is not a reason to turn
# the result header into another all-purpose toolbar.
_CONTEXT_ACTIONS: dict[
    str,
    tuple[str, tuple[str, ...], tuple[str, ...]],
] = {
    "spectrum": (
        "Spectrum tools",
        (
            "plot_reset",
            "plot_fit_y",
            "spectrum_log",
            "go_to_mass",
            "peak_search",
            "spawn_subspectrum",
        ),
        (
            "compound_id",
            "isotopes",
            "mass_calibration",
            "clear_spectrum",
            "export_spectrum",
            "mass_calculator",
        ),
    ),
    "images": (
        "Image tools",
        (
            "tic_normalize",
            "mass_filter",
            "roi_crop",
            "rgb_overlay",
            "image_math",
            "bin_image",
            "linescan",
        ),
        (
            "topographic_strip",
            "clear_layers",
            "export_image",
        ),
    ),
    "profiles": (
        "Profile tools",
        (
            "plot_reset",
            "plot_fit_y",
            "linescan",
        ),
        (
            "batch_peak_integration",
            "cross_sample_comparison",
            "export_image",
        ),
    ),
    "volume": (
        "3D tools",
        (
            "export_image",
            "clear_layers",
        ),
        (),
    ),
    "peaks": (
        "Peak tools",
        (
            "peak_search",
            "compound_id",
            "isotopes",
            "mass_calibration",
        ),
        (
            "mass_calculator",
            "batch_peak_integration",
            "cross_sample_comparison",
            "export_spectrum",
        ),
    ),
    "qc": (
        "QC tools",
        (),
        (),
    ),
    "platform": (
        "System tools",
        ("system_plugins", "run_console"),
        (),
    ),
}


_CONTEXT_HELP: dict[str, str] = {
    "spectrum": (
        "Mouse navigation: wheel zooms XY over the plot or one axis over an axis; "
        "left-drag pans XY over the plot or one axis over an axis; right-drag or "
        "Shift+left-drag box-zooms XY; Ctrl+left-drag selects a peak range; "
        "middle-drag pans; double-click resets the active region; Esc cancels"
    ),
    "profiles": (
        "Mouse navigation: wheel zooms XY over the plot or one axis over an axis; "
        "left-drag pans XY over the plot or one axis over an axis; right-drag or "
        "Shift+left-drag box-zooms XY; middle-drag pans; double-click resets the "
        "active region; Esc cancels"
    ),
    "images": (
        "Use napari mouse navigation normally; Ctrl+click a pixel to inspect "
        "its linked spectrum"
    ),
}


class ContextActionBar(QWidget):
    """One compact command row whose buttons reuse existing ``QAction`` objects.

    Secondary commands and direct commands that do not fit move into a
    keyboard-accessible More menu.  The actions themselves remain owned by
    ``MainWindow``, so menu items, keyboard shortcuts, enabled state, check
    state and this row cannot drift apart.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("ContextActionBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._language = "en"
        self._context = "spectrum"
        self._actions: dict[str, QAction] = {}
        self._buttons: dict[str, QToolButton] = {}
        self._visible_action_keys: tuple[str, ...] = ()
        self._overflow_action_keys: tuple[str, ...] = ()
        self._reflow_pending = False

        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(10, 3, 10, 3)
        self._layout.setSpacing(3)

        self._title = QLabel()
        self._title.setObjectName("ContextBarTitle")
        self._layout.addWidget(self._title)

        divider = QFrame()
        divider.setObjectName("ContextBarDivider")
        divider.setFrameShape(QFrame.VLine)
        divider.setFocusPolicy(Qt.NoFocus)
        self._layout.addWidget(divider)
        self._divider = divider

        self._action_start_index = self._layout.count()
        self._button_insert_index = self._action_start_index
        self._layout.addStretch(1)

        self._more_menu = QMenu(self)
        self._more_button = QToolButton()
        self._more_button.setObjectName("ContextMoreButton")
        self._more_button.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self._more_button.setPopupMode(QToolButton.InstantPopup)
        self._more_button.setMenu(self._more_menu)
        self._more_button.setAutoRaise(False)
        self._more_button.hide()
        self._layout.addWidget(self._more_button)
        self.set_language("en")

    @property
    def context_keys(self) -> tuple[str, ...]:
        return tuple(_CONTEXT_ACTIONS)

    @property
    def visible_action_keys(self) -> tuple[str, ...]:
        return self._visible_action_keys

    @property
    def overflow_action_keys(self) -> tuple[str, ...]:
        return self._overflow_action_keys

    def action_keys_for(self, view_key: str) -> tuple[str, ...]:
        spec = _CONTEXT_ACTIONS.get(view_key)
        return (*spec[1], *spec[2]) if spec is not None else ()

    def direct_action_keys_for(self, view_key: str) -> tuple[str, ...]:
        """Return the high-frequency commands eligible for direct display."""
        spec = _CONTEXT_ACTIONS.get(view_key)
        return spec[1] if spec is not None else ()

    def button_for(self, key: str) -> QToolButton | None:
        return self._buttons.get(key)

    def bind_actions(self, actions: Mapping[str, QAction]) -> None:
        """Create one presentation button per referenced canonical action."""
        required = tuple(
            dict.fromkeys(
                key
                for _title, direct_keys, secondary_keys in _CONTEXT_ACTIONS.values()
                for key in (*direct_keys, *secondary_keys)
            )
        )
        missing = [key for key in required if key not in actions]
        if missing:
            raise KeyError(f"context actions are not registered: {', '.join(missing)}")

        for key in required:
            action = actions[key]
            button = QToolButton()
            button.setDefaultAction(action)
            button.setObjectName("ContextActionButton")
            button.setProperty("actionKey", key)
            # Dense TOF-DR-style context row: a small semantic icon beside the
            # label where a distinct glyph exists, text-only otherwise.
            if has_icon(key):
                button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
                button.setIcon(command_icon(key, size=14))
                button.setIconSize(QSize(14, 14))
            else:
                button.setToolButtonStyle(Qt.ToolButtonTextOnly)
            button.setAutoRaise(False)
            button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            button.setMinimumHeight(28)
            self._layout.insertWidget(self._button_insert_index, button)
            self._button_insert_index += 1
            self._actions[key] = action
            self._buttons[key] = button
            action.changed.connect(
                lambda action_key=key: self._on_action_changed(action_key)
            )
            self._sync_button_accessibility(key)

        self.set_context(self._context)

    def set_context(self, view_key: str) -> None:
        if view_key not in _CONTEXT_ACTIONS:
            return
        self._context = view_key
        title_source, direct_keys, secondary_keys = _CONTEXT_ACTIONS[view_key]
        active_keys = (*direct_keys, *secondary_keys)
        self._title.setText(translate(title_source, self._language))
        self._sync_context_help()
        # A shared action can occur in several contexts, each with a different
        # workflow order. Reinsert the same button widgets so visual order
        # follows the active specification without creating duplicate actions.
        inactive_keys = tuple(key for key in self._buttons if key not in active_keys)
        for button in self._buttons.values():
            self._layout.removeWidget(button)
        for offset, key in enumerate((*active_keys, *inactive_keys)):
            self._layout.insertWidget(
                self._action_start_index + offset,
                self._buttons[key],
            )
        # Apply the semantic partition immediately so a context switch can
        # never flash secondary commands before the queued width calculation.
        direct = set(direct_keys)
        for key, button in self._buttons.items():
            button.setVisible(key in direct)
        for action in tuple(self._more_menu.actions()):
            self._more_menu.removeAction(action)
        for key in secondary_keys:
            action = self._actions.get(key)
            if action is not None:
                self._more_menu.addAction(action)
        self._visible_action_keys = direct_keys
        self._overflow_action_keys = secondary_keys
        self._more_button.setVisible(bool(secondary_keys))
        self._schedule_reflow()

    def set_language(self, language: str) -> None:
        self._language = normalize_language(language)
        title_source = _CONTEXT_ACTIONS[self._context][0]
        self._title.setText(translate(title_source, self._language))
        more = translate("More", self._language)
        description = translate("Show additional tools", self._language)
        self._more_button.setText(more)
        self._more_button.setToolTip(description)
        self._more_button.setAccessibleName(more)
        self._more_button.setAccessibleDescription(description)
        self._sync_context_help()
        for key in self._buttons:
            self._sync_button_accessibility(key)
        self._schedule_reflow()

    def _sync_button_accessibility(self, key: str) -> None:
        action = self._actions.get(key)
        button = self._buttons.get(key)
        if action is None or button is None:
            return
        # The bound QAction's C++ object can be deleted before this bar is
        # rebound (menu teardown during rebuild/language switch). Accessing a
        # deleted wrapper raises RuntimeError — treat it as no-longer-present
        # rather than crashing the accessibility sync.
        try:
            label = action.text().replace("&", "").strip()
            description = action.toolTip() or action.statusTip() or label
        except RuntimeError:
            self._actions.pop(key, None)
            button.setVisible(False)
            return
        button.setAccessibleName(label)
        button.setAccessibleDescription(description)

    def _sync_context_help(self) -> None:
        """Expose mouse help without consuming command-bar width."""
        title = self._title.text()
        help_source = _CONTEXT_HELP.get(self._context)
        description = translate(help_source, self._language) if help_source else title
        self._title.setToolTip(description)
        self._title.setAccessibleName(title)
        self._title.setAccessibleDescription(description)

    def _on_action_changed(self, key: str) -> None:
        self._sync_button_accessibility(key)
        self._schedule_reflow()

    def _schedule_reflow(self) -> None:
        if self._reflow_pending:
            return
        self._reflow_pending = True
        QTimer.singleShot(0, self._reflow)

    def _minimum_row_width(self, keys: tuple[str, ...], *, more: bool) -> int:
        margins = self._layout.contentsMargins()
        spacing = max(0, self._layout.spacing())
        widths = [self._title.sizeHint().width(), max(1, self._divider.sizeHint().width())]
        widths.extend(self._buttons[key].sizeHint().width() for key in keys)
        if more:
            widths.append(self._more_button.sizeHint().width())
        return margins.left() + margins.right() + sum(widths) + spacing * (len(widths) + 1)

    def _reflow(self) -> None:
        self._reflow_pending = False
        if not self._buttons:
            return
        active_keys = self.action_keys_for(self._context)
        direct_keys = self.direct_action_keys_for(self._context)
        secondary_keys = active_keys[len(direct_keys) :]

        # A secondary command always requires the More affordance.  For a
        # context containing direct commands only, the affordance appears only
        # if the row must overflow because of its actual width.
        needs_more = bool(secondary_keys)
        visible_list: list[str] = []
        for key in direct_keys:
            candidate = tuple((*visible_list, key))
            candidate_needs_more = needs_more or len(candidate) < len(direct_keys)
            if self._minimum_row_width(candidate, more=candidate_needs_more) > self.width():
                break
            visible_list.append(key)
        visible = tuple(visible_list)
        overflow = active_keys[len(visible) :]

        visible_set = set(visible)
        active_set = set(active_keys)
        for key, button in self._buttons.items():
            button.setVisible(key in visible_set and key in active_set)

        for action in tuple(self._more_menu.actions()):
            self._more_menu.removeAction(action)
        for key in overflow:
            self._more_menu.addAction(self._actions[key])
        self._more_button.setVisible(bool(overflow))
        self._visible_action_keys = visible
        self._overflow_action_keys = overflow
        self._layout.activate()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._schedule_reflow()

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._schedule_reflow()
