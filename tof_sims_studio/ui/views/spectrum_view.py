"""Spectrum workspace with a guided no-data state and the scientific plot."""
from __future__ import annotations

from pathlib import Path

from qtpy.QtCore import Qt, Signal
from qtpy.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from tof_sims_studio.ui.i18n import normalize_language, translate
from tof_sims_studio.ui.spectrum_panel import SpectrumPanel


_STRIP = (
    ("log", "Log Y", "Use a logarithmic intensity axis", True),
    ("marks", "Marks", "Label prominent peaks with integer masses", True),
    (
        "expand",
        "×10",
        "Expand the low-intensity region 10× (linear Y axis only)",
        True,
    ),
    ("fit", "Fit axes", "Fit axes to the plotted spectrum", False),
)

# Deliberately terse: the cards sit five-across inside a bounded hero panel, so
# a full sentence per card wraps past the tile and gets clipped. The long-form
# description of each stage lives in the workflow documentation, not here.
_WORKFLOW_STEPS = (
    ("01", "Import", "RAW data and acquisition metadata."),
    ("02", "Calibrate", "Reference peaks, coefficients, residuals."),
    ("03", "Identify", "Detect peaks, rank formula candidates."),
    ("04", "Visualize", "Spectra, ion images, profiles, 3D."),
    ("05", "Review", "QC evidence, history, export provenance."),
)


class SpectrumView(QWidget):
    """Full-area spectrum with only the controls that affect this plot."""

    tool_triggered = Signal(str)
    # The no-data page owns the only call to action an operator has before a
    # dataset exists, so it raises its own request instead of borrowing the
    # plot-tool channel (whose keys all mutate an existing plot).
    open_requested = Signal()
    recent_file_requested = Signal(str)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        show_toolbar: bool = True,
    ):
        super().__init__(parent)
        self.setObjectName("SpectrumView")
        self._language = "en"
        self._translations: dict[QWidget, tuple[str, str | None]] = {}
        self._buttons: dict[str, QToolButton] = {}
        self._recent_cards: list[QToolButton] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._strip = QWidget()
        self._strip.setObjectName("ViewToolStrip")
        strip_layout = QHBoxLayout(self._strip)
        strip_layout.setContentsMargins(14, 6, 14, 6)
        strip_layout.setSpacing(8)
        self._title = QLabel("Mass Spectrum")
        self._title.setObjectName("ViewStripTitle")
        self._translations[self._title] = ("Mass Spectrum", None)
        strip_layout.addWidget(self._title)
        # The box-select gesture is the heart of interactive Peak ID but was
        # previously documented only in a hover tooltip — advertise it here.
        self._hint = QLabel("Ctrl+drag on the plot to identify a peak")
        self._hint.setObjectName("ViewStripHint")
        self._translations[self._hint] = ("Ctrl+drag on the plot to identify a peak", None)
        strip_layout.addWidget(self._hint)
        strip_layout.addStretch(1)
        for key, label, tip, checkable in _STRIP:
            button = QToolButton()
            button.setObjectName("SpectrumToolButton")
            button.setText(label)
            button.setToolTip(tip)
            button.setAccessibleName(label)
            button.setAccessibleDescription(tip)
            button.setToolButtonStyle(Qt.ToolButtonTextOnly)
            button.setCheckable(checkable)
            button.setAutoRaise(False)
            button.clicked.connect(lambda _=False, k=key: self._handle_tool(k))
            self._buttons[key] = button
            self._translations[button] = (label, tip)
            strip_layout.addWidget(button)
        layout.addWidget(self._strip)
        self._strip.setVisible(show_toolbar)

        # Keep the startup state separate from the scientific canvas. A blank
        # Matplotlib axis looks like a failed load and gives the operator no
        # indication of the intended workflow.
        self._content_stack = QStackedWidget()
        self._content_stack.setObjectName("SpectrumWorkspaceStack")
        self._start_page = self._build_start_page()

        # Plot navigation is mouse-first and always available; there is no
        # persistent toolbar mode to synchronize with this reusable panel.
        self._panel = SpectrumPanel(x_minimum=0.0)
        self._panel.data_state_changed.connect(self._set_data_available)
        self._content_stack.addWidget(self._start_page)
        self._content_stack.addWidget(self._panel)
        self._content_stack.setCurrentWidget(self._start_page)
        layout.addWidget(self._content_stack, stretch=1)
        # Linear intensity is the explicit application default. Log Y remains
        # an opt-in display mode synchronized through the canonical action.
        self.set_log_scale(False)
        # TOF-DR labels prominent peaks with integer masses by default; mirror
        # that on the main spectrum and keep the strip toggle in sync.
        self._buttons["marks"].setChecked(True)
        self._panel.set_peak_marks_enabled(True)

    @property
    def panel(self) -> SpectrumPanel:
        return self._panel

    @property
    def showing_start_page(self) -> bool:
        """Whether the guided no-data page is currently visible."""
        return self._content_stack.currentWidget() is self._start_page

    @property
    def log_scale(self) -> bool:
        return self._buttons["log"].isChecked()

    def set_log_scale(self, enabled: bool) -> None:
        """Synchronize the visible toggle with the actual Matplotlib axis."""
        button = self._buttons["log"]
        blocked = button.blockSignals(True)
        try:
            button.setChecked(bool(enabled))
        finally:
            button.blockSignals(blocked)
        self._panel.set_log_scale(enabled)
        # Log Y already expands small signals; the linear expander is
        # meaningless there, so the two display modes are mutually exclusive.
        expand = self._buttons["expand"]
        expand.setEnabled(not enabled)
        if enabled and expand.isChecked():
            blocked = expand.blockSignals(True)
            try:
                expand.setChecked(False)
            finally:
                expand.blockSignals(blocked)
            self._panel.set_y_expander(1.0)

    def _handle_tool(self, key: str) -> None:
        if key == "log":
            self.set_log_scale(self.log_scale)
        elif key == "marks":
            self._panel.set_peak_marks_enabled(self._buttons["marks"].isChecked())
        elif key == "expand":
            factor = 10.0 if self._buttons["expand"].isChecked() else 1.0
            self._panel.set_y_expander(factor)
        elif key == "fit":
            self._panel.autoscale()
        self.tool_triggered.emit(key)

    def _set_data_available(self, available: bool) -> None:
        self._content_stack.setCurrentWidget(
            self._panel if available else self._start_page
        )

    def _build_start_page(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setObjectName("SpectrumStartScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        # The card carries fixed-width number/title columns, so at the 960x600
        # minimum window it is wider than the viewport. AlwaysOff would clip the
        # descriptions with no way to reach them.
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        viewport = QWidget()
        viewport.setObjectName("SpectrumStartPage")
        # A no-data screen has roughly six short strings to say. Spreading them
        # across the full workspace -- whether stretched or centred -- just made
        # a large empty white slab. Keep the card small and dense and let the
        # tinted page behind it be background rather than unfilled panel.
        page = QVBoxLayout(viewport)
        page.setContentsMargins(20, 16, 20, 16)
        page.setSpacing(0)
        panel = QWidget()
        panel.setObjectName("StartHeroPanel")
        panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        page.addWidget(panel, 1)

        outer = QVBoxLayout(panel)
        outer.setContentsMargins(34, 26, 34, 26)
        outer.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(18)
        heading = QVBoxLayout()
        heading.setSpacing(5)
        eyebrow = self._translated_label(
            "TOF-SIMS ANALYSIS WORKSPACE", "StartEyebrow"
        )
        title = self._translated_label(
            "From raw signal to an auditable scientific result", "StartTitle"
        )
        subtitle = self._translated_label(
            "A guided PHI RAW workflow keeps calibration, peak decisions, quality checks, and exports connected.",
            "StartSubtitle",
        )
        subtitle.setWordWrap(True)
        heading.addWidget(eyebrow)
        heading.addWidget(title)
        heading.addWidget(subtitle)
        header.addLayout(heading, 1)
        status = self._translated_label("NO DATA · READY", "StartStatus")
        status.setAlignment(Qt.AlignCenter)
        status.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        header.addWidget(status, 0, Qt.AlignTop)
        outer.addLayout(header)

        # One unmistakable call to action, directly under the heading.
        action_row = QHBoxLayout()
        action_row.setSpacing(12)
        self._open_button = QToolButton()
        self._open_button.setObjectName("StartPrimaryButton")
        self._open_button.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self._open_button.setCursor(Qt.PointingHandCursor)
        self._register_translation(
            self._open_button, "Open a RAW file", "Open a PHI RAW data file"
        )
        self._open_button.clicked.connect(self.open_requested.emit)
        action_row.addWidget(self._open_button)
        action_row.addWidget(self._translated_label("or press Ctrl+O", "StartActionHint"))
        action_row.addStretch(1)
        outer.addLayout(action_row)

        # Recent files were reachable only through a File-menu submenu, while
        # the no-data page -- the one screen where reopening a dataset is the
        # likeliest next action -- had nothing but empty space below the fold.
        outer.addWidget(
            self._translated_label("RECENT FILES", "StartSectionLabel")
        )
        # One row, not a column: the names are short and a stacked list eats the
        # height the five stage rows need.
        self._recent_row = QHBoxLayout()
        self._recent_row.setSpacing(10)
        self._recent_empty = self._translated_label(
            "No recent files", "StartRecentEmpty"
        )
        self._recent_row.addWidget(self._recent_empty)
        self._recent_row.addStretch(1)
        outer.addLayout(self._recent_row)

        # Five stacked rows, not five wide tiles: one short line each is dense
        # in a list and mostly empty in a card.
        outer.addWidget(self._translated_label("ANALYSIS FLOW", "StartSectionLabel"))
        for number, label, detail in _WORKFLOW_STEPS:
            outer.addWidget(self._workflow_card(number, label, detail), 1)


        scroll.setWidget(viewport)
        return scroll

    _MAX_RECENT_CARDS = 4

    def set_recent_files(self, paths: "list[str] | tuple[str, ...]") -> None:
        """Show up to four recent datasets as one-click shortcuts.

        The view never reads session state itself; MainWindow owns the recent
        list and pushes it here, so the start page has no second source of
        truth for which files exist.
        """
        for card in list(self._recent_cards):
            self._recent_row.removeWidget(card)
            card.setParent(None)
            card.deleteLater()
        self._recent_cards.clear()

        entries = [str(p) for p in (paths or []) if str(p).strip()]
        self._recent_empty.setVisible(not entries)
        for index, path_str in enumerate(entries[: self._MAX_RECENT_CARDS]):
            name = Path(path_str).name or path_str
            card = QToolButton()
            card.setObjectName("RecentFileCard")
            card.setToolButtonStyle(Qt.ToolButtonTextOnly)
            card.setCursor(Qt.PointingHandCursor)
            # Filenames are data, not UI copy, so they stay out of the
            # translation table -- but a11y metadata is still mandatory.
            card.setText(name)
            card.setToolTip(path_str)
            card.setAccessibleName(name)
            card.setAccessibleDescription(path_str)
            card.clicked.connect(
                lambda _=False, p=path_str: self.recent_file_requested.emit(p)
            )
            self._recent_row.insertWidget(index, card)
            self._recent_cards.append(card)

    def _workflow_card(self, number: str, title: str, detail: str) -> QFrame:
        """One compact row: number, stage name, one-line description."""
        card = QFrame()
        card.setObjectName("WorkflowStepCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(18, 10, 18, 10)
        layout.setSpacing(16)
        number_label = QLabel(number)
        number_label.setObjectName("WorkflowStepNumber")
        number_label.setFixedWidth(34)
        title_label = self._translated_label(title, "WorkflowCardTitle")
        title_label.setFixedWidth(84)
        detail_label = self._translated_label(detail, "WorkflowCardDetail")
        layout.addWidget(number_label)
        layout.addWidget(title_label)
        layout.addWidget(detail_label, 1)
        return card

    def _translated_label(self, source: str, object_name: str) -> QLabel:
        label = QLabel(source)
        label.setObjectName(object_name)
        self._translations[label] = (source, None)
        return label

    def _register_translation(
        self, widget: QWidget, source: str, tip_source: str
    ) -> None:
        """Enrol a control in the retranslation pass with full a11y metadata.

        Product buttons must carry text, tooltip, accessible name and accessible
        description in every language; ``tests/test_ui/test_ui_layout_resilience``
        audits this across all views.
        """
        widget.setText(source)
        widget.setToolTip(tip_source)
        widget.setAccessibleName(source)
        widget.setAccessibleDescription(tip_source)
        self._translations[widget] = (source, tip_source)

    def set_language(self, language: str) -> None:
        self._language = normalize_language(language)
        for widget, (label_source, tip_source) in self._translations.items():
            label = translate(label_source, self._language)
            widget.setText(label)
            if tip_source is not None:
                tip = translate(tip_source, self._language)
                widget.setToolTip(tip)
                widget.setAccessibleName(label)
                widget.setAccessibleDescription(tip)
        self._panel.set_language(self._language)
