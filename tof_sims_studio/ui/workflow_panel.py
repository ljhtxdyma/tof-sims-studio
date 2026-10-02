"""Truthful dataset and background-analysis status for the workspace sidebar."""
from __future__ import annotations

from qtpy.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from tof_sims_studio.ui.i18n import normalize_language, translate


class WorkflowPanel(QWidget):
    """Show only states emitted by real load and analysis completion events."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._language = "en"
        self.setObjectName("WorkflowPanel")
        self.setMinimumWidth(170)
        self.setMaximumWidth(235)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(7)

        self._title = QLabel()
        self._title.setObjectName("PanelEyebrow")
        self._subtitle = QLabel()
        self._subtitle.setObjectName("PanelSubtitle")
        self._subtitle.setWordWrap(True)
        layout.addWidget(self._title)
        layout.addWidget(self._subtitle)

        status = QFrame()
        status.setObjectName("RunStateCard")
        status_layout = QVBoxLayout(status)
        status_layout.setContentsMargins(8, 8, 8, 8)
        status_layout.setSpacing(4)
        self._run_state = QLabel()
        self._run_state.setObjectName("RunState")
        self._run_state.setProperty("state", "idle")
        self._run_summary = QLabel()
        self._run_summary.setObjectName("MutedText")
        self._run_summary.setWordWrap(True)
        status_layout.addWidget(self._run_state)
        status_layout.addWidget(self._run_summary)
        layout.addWidget(status)

        self._evidence_hint = QLabel()
        self._evidence_hint.setObjectName("MutedText")
        self._evidence_hint.setWordWrap(True)
        layout.addWidget(self._evidence_hint)
        layout.addStretch(1)
        self.retranslate_ui()

    def mark_dataset_loaded(self, *, name: str, cycles: int, mode: str) -> None:
        self._set_run_state("DATA READY", "ready")
        self._run_summary.setText(f"{name} | {cycles} cycles | {mode}")

    def mark_analysis_running(self, summary: str) -> None:
        self._set_run_state("ANALYZING", "running")
        self._run_summary.setText(summary)

    def mark_analysis_complete(self, status: str) -> None:
        normalized = str(status or "").strip().upper()
        if normalized in {"FAILED", "ERROR", "CANCELLED", "CANCELED"}:
            state = "failed"
        elif normalized in {"SUCCESS", "COMPLETE", "COMPLETED", "PASS", "PASSED"}:
            state = "complete"
        else:
            state = "warning"
        self._set_run_state(normalized or "UNKNOWN", state)

    def _set_run_state(self, text: str, state: str) -> None:
        self._run_state.setText(self._tr(text))
        self._run_state.setProperty("state", state)
        self._run_state.style().unpolish(self._run_state)
        self._run_state.style().polish(self._run_state)

    def set_language(self, language: str) -> None:
        self._language = normalize_language(language)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self._title.setText(self._tr("ANALYSIS STATUS"))
        self._subtitle.setText(self._tr("Current dataset and analysis run"))
        self._evidence_hint.setText(
            self._tr("Parameters and evidence are shown in Results & Activity.")
        )
        self._run_state.setText(self._tr(self._run_state.text() or "STANDBY"))
        if not self._run_summary.text():
            self._run_summary.setText(self._tr("No RAW dataset loaded"))

    def _tr(self, text: str) -> str:
        return translate(text, self._language)
