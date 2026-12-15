"""Main application window."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING
import time
import numpy as np
from qtpy.QtCore import QSettings, QStandardPaths, Qt, QTimer
from qtpy.QtGui import QColor
from qtpy.QtWidgets import (
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QApplication,
    QCheckBox,
    QComboBox,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QSlider,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
    QDoubleSpinBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QInputDialog,
)

from tof_sims_studio import APP_NAME
from tof_sims_studio.app_controller import ApplicationController
from tof_sims_studio.core.operation_journal import OperationJournal
from tof_sims_studio.core.operation_record import OperationIssue, OperationRecord
from tof_sims_studio.core.peak_edit_history import PeakEditHistory
from tof_sims_studio.core.peaklist import Peak, PeakList
from tof_sims_studio.ui.app_identity import application_icon
from tof_sims_studio.ui.help_dialogs import (
    about_text,
    show_about_dialog,
    show_interaction_help,
)
from tof_sims_studio.ui.image_tools_handlers import ImageToolsMixin
from tof_sims_studio.ui.multivariate_handlers import MultivariateMixin
from tof_sims_studio.ui.spectral_tools_handlers import SpectralToolsMixin
from tof_sims_studio.ui.mass_calibration_dialog import MassCalibrationDialog
from tof_sims_studio.ui.menu_builder import build_menus
from tof_sims_studio.ui.volume_controls_panel import build_volume_controls_panel
from tof_sims_studio.ui.spectrum_panel import SpectrumPanel
from tof_sims_studio.ui.project_explorer import ProjectExplorer
from tof_sims_studio.ui.properties_panel import PropertiesPanel
from tof_sims_studio.ui.theme import apply_instrument_theme
from tof_sims_studio.ui.workflow_panel import WorkflowPanel
from tof_sims_studio.ui.view_command_bar import ViewCommandBar
from tof_sims_studio.ui.context_action_bar import ContextActionBar
from tof_sims_studio.ui.file_list_panel import FileListPanel
from tof_sims_studio.ui.form_dialog import prompt_form
from tof_sims_studio.ui.results_dialogs import (
    show_integration_table_dialog,
)
from tof_sims_studio.ui.roi_crop_dialog import prompt_roi_crop_options
from tof_sims_studio.ui.views.spectrum_view import SpectrumView
from tof_sims_studio.ui.views.peaks_view import PeaksView
from tof_sims_studio.ui.views.canvas_host_view import CanvasHostView
from tof_sims_studio.ui.i18n import Literal, normalize_language, translate
from tof_sims_studio.workers.auto_analysis_worker import (
    AutoAnalysisWorker,
    PluginHealthWorker,
)

if TYPE_CHECKING:
    from tof_sims_studio.core.volume import VolumeDataSource
    from tof_sims_studio.ui.napari_canvas import NapariCanvas


def _is_depth_profile_memory_limit_message(message: str) -> bool:
    normalized = str(message or "").lower()
    return (
        "full depth profile cube" in normalized
        or "in-memory reader limit" in normalized
        or "streaming depth profile analysis pipeline" in normalized
    )


class MainWindow(QMainWindow, ImageToolsMixin, SpectralToolsMixin, MultivariateMixin):
    """TOF-SIMS Studio main window."""

    def __init__(
        self,
        parent: QWidget | None = None,
        language: str = "en",
        persist_language: bool = False,
        state_root: Path | None = None,
    ):
        super().__init__(parent)
        self._language = normalize_language(language)
        self._persist_language = persist_language
        self._state_root_override = (
            Path(state_root).expanduser().resolve() if state_root is not None else None
        )
        self._persist_session_state = bool(
            persist_language
            or self._state_root_override is not None
            or os.environ.get("TOF_SIMS_STUDIO_STATE_DIR")
        )
        self._settings = self._open_settings()
        self._translatable_widgets: list[tuple[object, str, str]] = []
        self._translatable_tabs: list[tuple[QTabWidget, int, str]] = []
        self._active_path: Path | None = None
        self._loading_previous_path: Path | None = None
        self._loading_in_progress = False
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(960, 600)
        apply_instrument_theme(self)

        icon = application_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)

        # Controller
        self._controller = ApplicationController(self)
        self._controller.dataset_loaded.connect(self._on_dataset_loaded)
        self._controller.metadata_loaded.connect(self._on_metadata_loaded)
        self._controller.total_spectrum_ready.connect(self._on_total_spectrum_ready)
        self._controller.total_spectrum_summary_ready.connect(
            self._on_total_spectrum_summary_ready
        )
        self._controller.dataset_replaced.connect(self._on_dataset_replaced)
        self._controller.error_occurred.connect(self._on_error)
        self._controller.progress_update.connect(self._on_progress)
        self._controller.analysis_complete.connect(self._on_analysis_complete)
        self._controller.annotation_ready.connect(self._on_annotation_ready)
        self._controller.annotation_progress.connect(self._on_annotation_progress)
        self._controller.worker_state_changed.connect(self._update_action_states)

        self._napari_canvas: NapariCanvas | None = None
        self._napari_unavailable_reason: str | None = None
        self._viewer_failure_reported = False
        self._volume_source: VolumeDataSource | None = None
        self._volume_compare_source: VolumeDataSource | None = None
        self._current_volume_data: np.ndarray | None = None
        self._current_volume_context: dict[str, str] | None = None
        # Last Ctrl+left-drag box selection on the main spectrum (lo, hi);
        # consumed by the Spawn Sub-Spectrum command.
        self._last_box_selection: tuple[float, float] | None = None
        # Exact masses of saturation-suspect lock references (amber ppm cell).
        self._saturation_suspect_masses: tuple[float, ...] = ()
        # Live references keep spawned sub-spectrum windows alive (non-modal).
        self._subspectrum_dialogs: list = []
        self._volume_peak_list: QListWidget
        self._volume_compare_peak_combo: QComboBox
        self._volume_downsample_combo: QComboBox
        self._volume_crop_combo: QComboBox
        self._volume_log_check: QCheckBox
        self._volume_status: QLabel
        self._auto_analysis_worker: AutoAnalysisWorker | None = None
        self._run_busy_in_progress = False
        self._plugin_health_worker: PluginHealthWorker | None = None
        self._analysis_operation_context: dict[str, dict[str, object]] = {}
        self._image_tab_layout: QVBoxLayout | None = None
        # Bound to SpectrumView.panel when the instrument shell is built.  Do
        # not construct a second, unused Matplotlib canvas during startup.
        self._spectrum_panel: SpectrumPanel
        self._annotated_peaks: list[dict] = []
        self._peak_list = None
        self._peak_edit_history: PeakEditHistory | None = None
        self._peak_table: QTableWidget | None = None
        self._depth_panel: SpectrumPanel | None = None
        self._depth_summary_cache: object | None = None
        self._depth_cache_key: tuple | None = None
        self._depth_curve_requests: list[dict] = []
        self._depth_worker: object | None = None
        self._depth_sputter_rate_nm_per_s: float = 0.0
        self._spectrum_overlay_mode: bool = False
        self._depth_overlay_mode: bool = False
        self._dead_time_ns: float = 0.0
        self._map_btn: QPushButton | None = None
        self._depth_btn: QPushButton | None = None
        self._peak3d_btn: QPushButton | None = None
        # Calibrated spectrum + Peak-ID (box-select -> candidate formulas) state
        self._spec_mass_axis: np.ndarray | None = None
        self._spec_intensity: np.ndarray | None = None
        self._spec_polarity: str = "Positive"
        self._last_calibration_report: dict[str, object] | None = None
        # Unlike the last audit record, this is the cumulative RAW -> displayed
        # mass transform, including consecutive manual fits.
        self._display_mass_calibration: dict = {"status": "not_applied"}
        self._candidate_table: QTableWidget | None = None
        self._candidate_label: QLabel | None = None
        self._candidates: list = []
        self._selected_peak_mass: float | None = None
        # Debounced Peak-ID: selecting a peak row re-ranks formula candidates
        # for that mass so the candidates panel is never an empty dead end.
        self._candidate_debounce = QTimer(self)
        self._candidate_debounce.setSingleShot(True)
        self._candidate_debounce.setInterval(150)
        self._candidate_debounce.timeout.connect(
            self._auto_rank_selected_peak_candidates
        )
        self._assign_btn: QPushButton | None = None
        self._ion_volume_cache: tuple | None = None
        self._ion_volume_worker: object | None = None
        self._cross_section_worker: object | None = None
        self._retired_window_workers: list[object] = []
        self._ion_volume_mode: str = "map"
        self._ion_volume_label: str = ""
        self._dataset_generation = 0
        self._data_status = QLabel()
        self._mode_status = QLabel()
        self._qc_status = QLabel()
        self._cal_status = QLabel()
        self._ui_actions: dict[str, object] = {}
        self._ui_action_handlers: dict[str, object] = {}
        self._view_actions: dict[str, object] = {}
        self._volume_buttons: dict[str, QPushButton] = {}
        self._volume_button_handlers: dict[str, object] = {}

        self._project_explorer = ProjectExplorer()
        self._project_explorer.set_root_path(self._default_project_root())
        self._properties_panel = PropertiesPanel()
        self._properties_panel.evidence_mass_selected.connect(
            self._on_evidence_mass_selected
        )
        self._properties_panel.peak_selected.connect(self._on_peak_review_selected)
        self._properties_panel.peak_activated.connect(self._on_peak_activated)
        self._properties_panel.peak_candidate_assign_requested.connect(
            self._assign_review_candidate
        )
        self._operation_journal = self._load_operation_journal()
        self._recover_interrupted_operations()
        self._properties_panel.replace_operations(self._operation_journal.records)
        self._workflow_panel = WorkflowPanel(self)

        self.setCentralWidget(self._build_instrument_shell())

        self._props_dock = QDockWidget(self)
        self._props_dock.setObjectName("RunInspectorDock")
        self._props_dock.setWidget(self._properties_panel)
        self._props_dock.setMinimumWidth(360)
        self._props_dock.setMaximumWidth(520)
        self._props_dock.setAllowedAreas(Qt.RightDockWidgetArea)
        self._props_dock.setFeatures(
            QDockWidget.DockWidgetMovable
            | QDockWidget.DockWidgetFloatable
            | QDockWidget.DockWidgetClosable
        )
        self.addDockWidget(Qt.RightDockWidgetArea, self._props_dock)
        self.resizeDocks([self._props_dock], [400], Qt.Horizontal)
        self._props_dock.visibilityChanged.connect(
            self._on_results_inspector_visibility_changed
        )
        self._props_dock.hide()

        # Cycle slider (hidden until depth profile data is loaded)
        self._cycle_container: QWidget | None = None
        self._cycle_slider: QSlider | None = None
        self._cycle_label: QLabel | None = None

        # Status bar
        self._status_bar = QStatusBar(self)
        self.setStatusBar(self._status_bar)
        self._cursor_status = QLabel("m/z — | Counts —")
        self._cursor_status.setObjectName("PlotCoordinateReadout")
        self._cursor_status.setMinimumWidth(190)
        self._cursor_status.setAlignment(Qt.AlignCenter)
        self._cursor_status.setAccessibleName("Plot coordinates")
        self._cursor_status.setAccessibleDescription(
            "Live X and Y values under the plot cursor"
        )
        self._status_bar.addPermanentWidget(self._cursor_status)
        self._task_progress = QProgressBar()
        self._task_progress.setObjectName("TaskProgress")
        self._task_progress.setRange(0, 100)
        self._task_progress.setTextVisible(True)
        self._task_progress.setFixedWidth(150)
        self._task_progress.setAccessibleName("Background task progress")
        self._task_progress.hide()
        self._cancel_task_button = QPushButton()
        self._cancel_task_button.setObjectName("TaskCancelButton")
        self._cancel_task_button.setText("Cancel")
        self._cancel_task_button.setToolTip("Cancel the active background task")
        self._cancel_task_button.clicked.connect(self._cancel_active_task)
        self._cancel_task_button.hide()
        self._status_bar.addPermanentWidget(self._task_progress)
        self._status_bar.addPermanentWidget(self._cancel_task_button)
        for label in (self._data_status, self._mode_status, self._qc_status, self._cal_status):
            label.setProperty("role", "statusChip")
            label.setAlignment(Qt.AlignCenter)
            label.setMinimumWidth(64)
            self._status_bar.addPermanentWidget(label)
        self._set_status_chip(self._data_status, "NO DATA", state="neutral")
        self._set_status_chip(self._mode_status, "STANDBY", state="neutral")
        self._set_status_chip(self._qc_status, "QC PENDING", state="warning")
        self._set_status_chip(self._cal_status, "NO CAL", state="neutral")

        # Build the single canonical menu/action registry. The compact command
        # bar delegates to these actions instead of maintaining duplicate paths.
        self._build_menus()
        self._view_bar.bind_actions(self._ui_actions)
        self._context_bar.bind_actions(self._ui_actions)
        self._context_bar.set_context("spectrum")

        # Connect signals
        self._project_explorer.file_selected.connect(self._on_file_selected)
        self._spectrum_panel.mass_selected.connect(self._on_mass_selected)
        self._spectrum_panel.cursor_moved.connect(self._on_plot_cursor_moved)
        self._spectrum_panel.cursor_left.connect(self._clear_plot_cursor_readout)
        self._depth_panel.cursor_moved.connect(self._on_plot_cursor_moved)
        self._depth_panel.cursor_left.connect(self._clear_plot_cursor_readout)
        self.set_language(self._language)
        self.fit_to_available_screen()
        self._restore_session_state()

    def _update_calibration_chip(self) -> None:
        """Keep the persistent calibration chip in sync with the last report.

        Shows the lock-mass RMS when calibration was applied, or a visible
        NOT CALIBRATED state — a novice previously had no way to learn the
        spectrum was uncalibrated short of reading the dock log.
        """
        report = getattr(self, "_last_calibration_report", None)
        if not report:
            self._set_status_chip(self._cal_status, "NO CAL", state="neutral")
            return
        # The stored report is an OperationRecord.to_dict(): RMS lives under
        # results["RMS residual (ppm)"] (manual path mirrors the same key).
        rms = report.get("rms_residual_ppm")
        if rms is None:
            results = report.get("results") or {}
            rms = results.get("RMS residual (ppm)")
        if rms is None:
            self._set_status_chip(self._cal_status, "NOT CALIBRATED", state="warning")
            return
        try:
            rms = float(rms)
        except (TypeError, ValueError):
            self._set_status_chip(self._cal_status, "NOT CALIBRATED", state="warning")
            return
        state = "active" if rms <= 30.0 else "warning"
        self._set_status_chip(self._cal_status, f"CAL {rms:.0f} ppm", state=state)

    @property
    def napari_canvas(self) -> NapariCanvas:
        return self._ensure_napari_canvas()

    @property
    def spectrum_panel(self) -> SpectrumPanel:
        return self._spectrum_panel

    @property
    def project_explorer(self) -> ProjectExplorer:
        return self._project_explorer

    @property
    def properties_panel(self) -> PropertiesPanel:
        return self._properties_panel

    @property
    def workflow_panel(self) -> WorkflowPanel:
        return self._workflow_panel

    @property
    def controller(self) -> ApplicationController:
        return self._controller

    @property
    def language(self) -> str:
        return self._language

    def set_language(self, language: str) -> None:
        # Preserve the semantic status message, not its previous rendering, so
        # a live language switch does not leave mixed-language chrome behind.
        status_message = self._status_bar.currentMessage()
        self._language = normalize_language(language)
        if self._persist_language:
            self._settings.setValue("language", self._language)
        self._project_explorer.set_language(self._language)
        self._properties_panel.set_language(self._language)
        self._workflow_panel.set_language(self._language)
        self._spectrum_panel.set_language(self._language)
        if self._depth_panel is not None:
            self._depth_panel.set_language(self._language)
        if hasattr(self, "_depth_curve_table"):
            self._depth_curve_table.setHorizontalHeaderLabels(
                [self._tr(header) for header in self._DEPTH_CURVE_HEADERS]
            )
        # Single-viewer shell chrome.
        self._view_bar.set_language(self._language)
        self._context_bar.set_language(self._language)
        self._file_list.set_language(self._language)
        self._spectrum_view.set_language(self._language)
        self._peaks_view.set_language(self._language)
        self._images_view.set_language(self._language)
        self._volume_canvas_host.set_language(self._language)
        if hasattr(self, "_platform_dashboard"):
            self._platform_dashboard.retranslate_ui(self._language)
        if hasattr(self, "_qc_dashboard"):
            self._qc_dashboard.retranslate_ui(self._language)
        self.retranslate_ui()
        self._cursor_status.setAccessibleName(self._tr("Plot coordinates"))
        self._cursor_status.setAccessibleDescription(
            self._tr("Live X and Y values under the plot cursor")
        )
        self._clear_plot_cursor_readout()
        if status_message:
            self._status_bar.showMessage(self._tr(status_message))

    def retranslate_ui(self) -> None:
        self._update_window_title()
        self._props_dock.setWindowTitle(self._tr("Results & Activity"))
        self._cancel_task_button.setText(self._tr("Cancel"))
        self._cancel_task_button.setToolTip(
            self._tr("Cancel the active background task")
        )
        self._task_progress.setAccessibleName(self._tr("Background task progress"))
        for target, setter, source in self._translatable_widgets:
            getattr(target, setter)(self._tr(source))
        for tabs, index, source in self._translatable_tabs:
            tabs.setTabText(index, self._tr(source))
        for label in (self._data_status, self._mode_status, self._qc_status):
            source = str(label.property("sourceText") or label.text())
            label.setText(self._tr(source))
        if hasattr(self, "_volume_render_combo"):
            for index, source in enumerate(("Attenuated MIP", "Iso-surface")):
                self._volume_render_combo.setItemText(index, self._tr(source))
        if hasattr(self, "_volume_projection_panel"):
            self._volume_projection_panel.retranslate(self._tr)
        self._update_language_action_checks()

    def _update_window_title(self) -> None:
        """Keep the active dataset identity visible even when sidebars are hidden."""
        title = self._tr(APP_NAME)
        context = ""
        if self._active_path is not None:
            title = f"{title} — {self._active_path.name}"
            context = f" — {self._active_path.name}"
            if self._loading_in_progress:
                title += f" [{self._tr('Loading')}]"
        self.setWindowTitle(title)
        for panel_name in ("_spectrum_panel", "_depth_panel"):
            panel = getattr(self, panel_name, None)
            if panel is not None:
                panel.set_title_context(context)

    def _tr(self, text: str) -> str:
        return translate(text, self._language)

    def _active_dataset_label(self) -> str:
        """Return a stable user-facing dataset identity for audit records."""
        dataset = self._controller.dataset
        source = getattr(getattr(dataset, "metadata", None), "source_path", "")
        if source:
            return Path(str(source)).name
        return self._active_path.name if self._active_path is not None else ""

    def _active_dataset_source(self) -> str:
        dataset = self._controller.dataset
        source = getattr(getattr(dataset, "metadata", None), "source_path", "")
        if source:
            return str(source)
        return str(self._active_path) if self._active_path is not None else ""

    def _dataset_id(self) -> str:
        """Stable-ish identity for the source file, independent of UI edits."""
        return self._source_identity(self._active_dataset_source())

    @staticmethod
    def _source_identity(source: str) -> str:
        """Identify an actual input path without inventing a scientific revision."""
        if not source:
            return ""
        path = Path(source)
        parts = [str(path.resolve()) if path.exists() else str(path)]
        try:
            stat = path.stat()
        except OSError:
            stat = None
        if stat is not None:
            parts.extend((str(stat.st_size), str(stat.st_mtime_ns)))
        return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]

    def _dataset_revision_id(self) -> str:
        """Revision identity for the currently displayed mass/intensity state."""
        dataset_id = self._dataset_id()
        if not dataset_id:
            return ""
        dataset = self._controller.dataset
        axis = getattr(dataset, "mass_axis", None)
        axis_signature = "no-axis"
        if axis is not None:
            values = np.asarray(axis, dtype=float)
            if values.size:
                axis_signature = (
                    f"{values.size}:{float(values[0]):.12g}:"
                    f"{float(values[-1]):.12g}:{float(np.nanmean(values)):.12g}"
                )
            else:
                axis_signature = "empty-axis"
        payload = f"{dataset_id}|generation={self._dataset_generation}|{axis_signature}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def _base_state_root(self) -> Path:
        if self._state_root_override is not None:
            return self._state_root_override
        configured = os.environ.get("TOF_SIMS_STUDIO_STATE_DIR", "").strip()
        if configured:
            return Path(configured).expanduser().resolve()
        location = QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)
        if location:
            return Path(location).resolve() / "session_state"
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            return Path(local_app_data).resolve() / APP_NAME / "session_state"
        return Path.home().resolve() / f".{APP_NAME.replace(' ', '_')}" / "session_state"

    def _workspace_state_root(self) -> Path:
        root_text = ""
        try:
            root_text = str(self._project_explorer.model().rootPath() or "")
        except RuntimeError:
            root_text = ""
        root = Path(root_text).resolve() if root_text else self._default_project_root()
        digest = hashlib.sha256(str(root).casefold().encode("utf-8")).hexdigest()[:16]
        return self._base_state_root() / "workspaces" / digest

    def _operation_journal_path(self) -> Path | None:
        if not self._persist_session_state:
            return None
        return self._workspace_state_root() / "operation_journal.json"

    def _load_operation_journal(self) -> OperationJournal:
        path = self._operation_journal_path()
        if path is None or not path.exists():
            return OperationJournal()
        try:
            return OperationJournal.load(path)
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "operation journal load failed from %s: %s", path, exc
            )
            return OperationJournal()

    def _save_operation_journal(self) -> None:
        path = self._operation_journal_path()
        if path is None:
            return
        try:
            self._operation_journal.save(path)
        except OSError as exc:
            logging.getLogger(__name__).warning(
                "operation journal save failed to %s: %s", path, exc
            )

    def _recover_interrupted_operations(self) -> None:
        changed = False
        for record in self._operation_journal.records:
            if record.lifecycle != "running":
                continue
            try:
                self._operation_journal.cancel(
                    record.request_id,
                    reason="Application was closed before this operation finished.",
                )
                changed = True
            except (KeyError, ValueError):
                continue
        if changed:
            self._save_operation_journal()

    def _enrich_operation_record(self, record: OperationRecord) -> OperationRecord:
        if record.operation_key.startswith("volume_"):
            return replace(record, **self._volume_operation_context(record))
        updates: dict[str, object] = {}
        dataset_label = self._active_dataset_label()
        dataset_id = self._dataset_id()
        dataset_source = self._active_dataset_source()
        revision_id = self._dataset_revision_id()
        if not record.dataset and dataset_label:
            updates["dataset"] = dataset_label
        if not record.dataset_id and dataset_id:
            updates["dataset_id"] = dataset_id
        if not record.dataset_source and dataset_source:
            updates["dataset_source"] = dataset_source
        if not record.input_revision_id and revision_id:
            updates["input_revision_id"] = revision_id
        if (
            not record.output_revision_id
            and record.lifecycle in {"completed", "failed", "cancelled"}
            and revision_id
        ):
            updates["output_revision_id"] = revision_id
        return replace(record, **updates) if updates else record

    def _volume_operation_context(self, record: OperationRecord) -> dict[str, str]:
        """Keep standalone volume inputs separate from the loaded RAW dataset."""
        key = record.operation_key
        if key in {
            "volume_mesh_export", "volume_make_model", "volume_turntable_export",
            "volume_view_preset_save", "volume_view_preset_load",
        }:
            return dict(getattr(self, "_current_volume_context", None) or {
                "dataset": "", "dataset_source": "", "dataset_id": "",
                "input_revision_id": "", "output_revision_id": "",
            })
        if key in {"volume_source_open", "volume_compare_source_open"}:
            source = str(dict(record.parameters).get("Source") or "")
        else:
            source = str(getattr(self._volume_source, "source_path", "") or "")
        # H5/NPZ volume readers do not expose mass/intensity revision IDs.
        # Their file identity is evidence; the unrelated RAW revision is not.
        return {
            "dataset": Path(source).name if source else "",
            "dataset_source": source,
            "dataset_id": self._source_identity(source),
            "input_revision_id": "",
            "output_revision_id": "",
        }

    def _publish_operation(
        self,
        record: OperationRecord,
        *,
        reveal: bool = False,
        source_context: dict[str, str] | None = None,
    ) -> None:
        """Persist a scientific result to the journal and the panel.

        ``reveal`` defaults to False: forcing the Results dock open on every
        operation caused constant layout jumps and shrank the plot on first
        load. Errors still force the reveal (see ``_publish_failure``); normal
        results badge the dock instead so the user can open it when ready.
        """
        record = self._enrich_operation_record(record)
        if source_context is not None:
            # Long exports keep the source captured when they started.
            fields = (
                "dataset", "dataset_source", "dataset_id",
                "input_revision_id", "output_revision_id",
            )
            record = replace(record, **{
                key: source_context.get(key, "") for key in fields
            })
        try:
            self._operation_journal.append(record)
        except ValueError:
            logging.getLogger(__name__).warning(
                "duplicate operation request ignored in journal: %s",
                record.request_id,
            )
        else:
            self._save_operation_journal()
        self._properties_panel.publish_operation(record)
        if not reveal:
            return
        self._reveal_results_inspector()

    def _publish_failure(
        self,
        *,
        operation_key: str,
        title: str,
        message: str,
        parameters: dict[str, object] | None = None,
        source_context: dict[str, str] | None = None,
    ) -> None:
        record = OperationRecord.create(
            operation_key=operation_key,
            title=title,
            status="error",
            lifecycle="failed",
            summary=str(message),
            dataset=self._active_dataset_label(),
            parameters=parameters or {},
            results={"Error": str(message)},
            issues=(
                OperationIssue.create(
                    severity="error",
                    code=f"{operation_key}_failed",
                    message=str(message),
                ),
            ),
        )
        if source_context is None:
            self._publish_operation(record)
        else:
            self._publish_operation(record, source_context=source_context)

    def _publish_ui_record(
        self,
        *,
        operation_key: str,
        title: str,
        status: str,
        summary: str,
        parameters: dict[str, object] | None = None,
        results: dict[str, object] | None = None,
        evidence_columns: tuple[str, ...] = (),
        evidence_rows: tuple[tuple[object, ...], ...] = (),
        notes: tuple[str, ...] = (),
        provenance: dict[str, object] | None = None,
        issues: tuple[OperationIssue | dict[str, object], ...] = (),
        reveal: bool = True,
        source_context: dict[str, str] | None = None,
    ) -> OperationRecord:
        """Publish a visible audit record for an interactive UI action."""
        record = OperationRecord.create(
            operation_key=operation_key,
            title=title,
            status=status,
            summary=summary,
            dataset=self._active_dataset_label(),
            parameters=parameters or {},
            results=results or {},
            evidence_columns=evidence_columns,
            evidence_rows=evidence_rows,
            notes=notes,
            provenance=provenance or {},
            issues=issues,
        )
        if source_context is None:
            self._publish_operation(record, reveal=reveal)
        else:
            self._publish_operation(record, reveal=reveal, source_context=source_context)
        return record

    def _publish_cancelled_operation(self, reason: str) -> None:
        record = OperationRecord.create(
            operation_key="background_task",
            title="Background Task",
            status="info",
            lifecycle="cancelled",
            summary=reason,
            dataset=self._active_dataset_label(),
            issues=(
                OperationIssue.create(
                    severity="info",
                    code="task_cancelled",
                    message=reason,
                ),
            ),
        )
        self._publish_operation(record)

    def _reveal_results_inspector(self) -> None:
        """Show one full-height information column to the right of the main view."""
        files_action = getattr(self, "_files_panel_action", None)
        if files_action is not None and files_action.isChecked():
            files_action.setChecked(False)
        else:
            self._set_files_panel_visible(False)
        self._props_dock.show()
        self._props_dock.raise_()
        if not self._props_dock.isFloating():
            self.resizeDocks([self._props_dock], [400], Qt.Horizontal)

    def _on_results_inspector_visibility_changed(self, visible: bool) -> None:
        """Keep the two optional information surfaces from squeezing the plot."""
        inspector_action = getattr(self, "_inspector_action", None)
        if inspector_action is not None and inspector_action.isChecked() != visible:
            blocked = inspector_action.blockSignals(True)
            try:
                inspector_action.setChecked(visible)
            finally:
                inspector_action.blockSignals(blocked)
        if not visible:
            return
        files_action = getattr(self, "_files_panel_action", None)
        if files_action is not None and files_action.isChecked():
            files_action.setChecked(False)
        else:
            self._set_files_panel_visible(False)

    def _bind_text(self, widget, source: str, setter: str = "setText"):
        getattr(widget, setter)(self._tr(source))
        self._translatable_widgets.append((widget, setter, source))
        return widget

    def _menu_action(
        self,
        menu,
        key: str,
        label: str,
        handler,
        *,
        shortcut=None,
        tip=None,
    ):
        """Create one registered, testable action for every functional command."""
        if key in self._ui_actions:
            raise ValueError(f"duplicate UI action key: {key}")
        action = menu.addAction("")
        action.setObjectName(f"UiAction_{key}")
        action.setData(key)
        action.triggered.connect(
            lambda _checked=False, action_key=key: self._dispatch_ui_action(action_key)
        )
        self._ui_actions[key] = action
        self._ui_action_handlers[key] = handler
        self._bind_text(action, label)
        if shortcut:
            action.setShortcut(shortcut)
        if tip:
            self._bind_text(action, tip, setter="setStatusTip")
            self._bind_text(action, tip, setter="setToolTip")
        return action

    def _register_existing_action(self, key: str, action, *, tip: str) -> None:
        """Add a Qt-owned toggle/language action to the same audit registry."""
        if key in self._ui_actions:
            raise ValueError(f"duplicate UI action key: {key}")
        action.setObjectName(f"UiAction_{key}")
        action.setData(key)
        self._bind_text(action, tip, setter="setStatusTip")
        self._bind_text(action, tip, setter="setToolTip")
        self._ui_actions[key] = action

    def _dispatch_ui_action(self, key: str) -> None:
        handler = self._ui_action_handlers.get(key)
        if handler is not None:
            try:
                handler()
            except Exception as exc:
                logging.getLogger(__name__).exception("UI action failed: %s", key)
                message = f"{self._tr('Operation failed')}: {exc}"
                self._properties_panel.log(message)
                self._status_bar.showMessage(message)
                self._publish_failure(
                    operation_key=key,
                    title=str(key).replace("_", " ").title(),
                    message=str(exc),
                    parameters={"UI action": key},
                )

    def _dispatch_volume_action(self, key: str) -> None:
        handler = self._volume_button_handlers.get(key)
        if handler is not None:
            try:
                handler()
            except Exception as exc:
                logging.getLogger(__name__).exception("Volume action failed: %s", key)
                message = f"{self._tr('Operation failed')}: {exc}"
                self._properties_panel.log(message)
                self._status_bar.showMessage(message)
                self._publish_failure(
                    operation_key=f"volume_{key}",
                    title=str(key).replace("_", " ").title(),
                    message=str(exc),
                    parameters={"Volume action": key},
                )

    def _update_volume_button_states(self) -> None:
        helper_busy = self._run_busy_in_progress
        has_source = self._volume_source is not None and self._volume_peak_list.count() > 0
        has_compare = (
            self._volume_compare_source is not None
            and self._volume_compare_peak_combo.count() > 0
        )
        has_rendered_volume = self._current_volume_data is not None
        states = {
            "open_file": True,
            "open_folder": True,
            "open_compare_file": True,
            "open_compare_folder": True,
            "load": has_source,
            "plot_depth": has_source,
            "make_model": has_rendered_volume,
            "save_view": has_rendered_volume,
            "load_view": has_source,
            "compare": has_source and has_compare,
            "record": has_rendered_volume,
            "export_mesh": has_rendered_volume,
        }
        for key, button in self._volume_buttons.items():
            button.setEnabled(bool(states.get(key, True)) and not helper_busy)
        for widget_name in (
            "_volume_peak_list",
            "_volume_downsample_combo",
            "_volume_crop_combo",
            "_volume_log_check",
            "_volume_render_combo",
            "_volume_opacity",
            "_volume_iso_lower",
            "_volume_iso_upper",
        ):
            widget = getattr(self, widget_name, None)
            if widget is not None:
                widget.setEnabled(has_source and not helper_busy)
        if hasattr(self, "_volume_compare_peak_combo"):
            self._volume_compare_peak_combo.setEnabled(has_compare and not helper_busy)

    @staticmethod
    def _volume_shape_text(shape: object) -> str:
        if not shape:
            return ""
        try:
            return " x ".join(str(int(value)) for value in shape)  # type: ignore[union-attr]
        except (TypeError, ValueError):
            return str(shape)

    def _volume_source_evidence(
        self,
        source,
        *,
        limit: int = 100,
    ) -> tuple[tuple[str, ...], tuple[tuple[object, ...], ...], tuple[str, ...]]:
        peaks = list(getattr(source, "peaks", ()) or ())
        rows = tuple(
            (
                getattr(peak, "label", ""),
                ""
                if getattr(peak, "mass", None) is None
                else f"{float(getattr(peak, 'mass')):.6f}",
                self._volume_shape_text(getattr(peak, "shape", None)),
                getattr(peak, "source_file", ""),
            )
            for peak in peaks[:limit]
        )
        notes = ()
        if len(peaks) > limit:
            notes = (
                f"Evidence table shows first {limit} of {len(peaks)} peak channels.",
            )
        return (
            ("Peak channel", "Mass (m/z)", "Shape", "Source file"),
            rows,
            notes,
        )

    @staticmethod
    def _volume_source_issues(source) -> tuple[OperationIssue, ...]:
        issues: list[OperationIssue] = []
        skipped = list(getattr(source, "skipped_files", ()) or ())
        if skipped:
            issues.append(
                OperationIssue.create(
                    severity="warning",
                    code="volume_files_skipped",
                    message="Some volume files could not be read.",
                    details={
                        "Skipped files": len(skipped),
                        "First skipped file": str(skipped[0]),
                    },
                )
            )
        if not list(getattr(source, "peaks", ()) or ()):
            issues.append(
                OperationIssue.create(
                    severity="warning",
                    code="volume_no_peak_channels",
                    message="No 3D peak channels were found in this source.",
                )
            )
        return tuple(issues)

    def _current_view_key(self) -> str:
        current = self._view_stack.currentWidget() if hasattr(self, "_view_stack") else None
        for key, widget in getattr(self, "_views", {}).items():
            if widget is current:
                return key
        return "spectrum"

    def _update_action_states(self) -> None:
        """Enable commands only when their required data is actually available."""
        dataset = self._controller.dataset
        auto_running = False
        if self._auto_analysis_worker is not None:
            try:
                auto_running = self._auto_analysis_worker.isRunning()
            except RuntimeError:
                auto_running = False
        window_worker_running = False
        for worker in (
            self._plugin_health_worker,
            self._depth_worker,
            self._ion_volume_worker,
            self._cross_section_worker,
            *self._retired_window_workers,
        ):
            if worker is None:
                continue
            try:
                window_worker_running = bool(worker.isRunning())
            except RuntimeError:
                window_worker_running = False
            if window_worker_running:
                break
        busy = (
            self._run_busy_in_progress
            or self._loading_in_progress
            or auto_running
            or window_worker_running
            or self._controller.has_running_workers
        )
        has_dense_dataset = bool(
            dataset is not None
            and dataset.mass_axis is not None
            and dataset.spectra_cube is not None
        )
        has_spectrum = bool(
            self._spec_mass_axis is not None
            and self._spec_intensity is not None
            and np.asarray(self._spec_mass_axis).size
            and np.asarray(self._spec_intensity).size
        )
        has_image_layers = False
        if self._napari_canvas is not None:
            try:
                has_image_layers = len(self._napari_canvas.viewer.layers) > 0
            except Exception:
                has_image_layers = False
        current_view = self._current_view_key()
        profile_has_data = bool(
            self._depth_panel is not None and self._depth_panel.ax.lines
        )
        active_plot_has_data = (
            (current_view == "spectrum" and has_spectrum)
            or (current_view == "profiles" and profile_has_data)
        )

        requirements = {
            "auto": not busy,
            "auto_folder": not busy,
            "tic_normalize": has_dense_dataset and not busy,
            "mass_filter": has_dense_dataset and not busy,
            "roi_crop": has_dense_dataset and not busy,
            "peak_search": has_dense_dataset and not busy,
            "pca": has_dense_dataset and not busy,
            "kmeans": has_dense_dataset and not busy,
            "mcr": has_dense_dataset and not busy,
            "rgb_overlay": has_dense_dataset and not busy,
            "image_math": has_dense_dataset and not busy,
            "bin_image": has_image_layers and not busy,
            "topographic_strip": has_dense_dataset and not busy,
            "linescan": has_dense_dataset and not busy,
            "export_spectrum": has_spectrum and not busy,
            "plot_reset": active_plot_has_data and not busy,
            "plot_fit_y": active_plot_has_data and not busy,
            "spectrum_log": has_spectrum and not busy,
            "go_to_mass": has_spectrum and not busy,
            "spawn_subspectrum": has_spectrum and not busy,
            "compound_id": has_spectrum and not busy,
            "isotopes": has_spectrum and not busy,
            "mass_calibration": has_spectrum and not busy,
            "batch_peak_integration": bool(self._annotated_peaks) and not busy,
            "clear_spectrum": bool(self._spectrum_panel.ax.lines) and not busy,
            "clear_layers": has_image_layers and not busy,
            "undo_peak_edit": bool(
                self._peak_edit_history and self._peak_edit_history.can_undo
            )
            and not busy,
            "redo_peak_edit": bool(
                self._peak_edit_history and self._peak_edit_history.can_redo
            )
            and not busy,
        }
        exportable_view = (
            (current_view == "spectrum" and bool(self._spectrum_panel.ax.lines))
            or (current_view == "profiles" and profile_has_data)
            or (current_view in {"images", "volume"} and has_image_layers)
        )
        requirements["export_image"] = exportable_view and not busy
        # Streaming-only loads (metadata + 1D spectrum for oversized depth
        # profiles) leave the dense cube absent. Greyed-out commands with no
        # explanation are a dead end — explain the streaming alternative.
        streaming_only = bool(
            dataset is not None
            and not has_dense_dataset
            and getattr(dataset.metadata, "is_depth_profile", False)
        )
        dense_only_reason = None
        if streaming_only and not busy:
            dense_only_reason = self._tr(
                "This depth profile was loaded in streaming mode (too large for "
                "memory). Use Ctrl+D (depth curve) or Ctrl+R (full report) instead."
            )
        for key, enabled in requirements.items():
            action = self._ui_actions.get(key)
            if action is not None:
                action.setEnabled(bool(enabled))
                if dense_only_reason is not None and key in (
                    "peak_search", "tic_normalize", "mass_filter", "roi_crop",
                    "pca", "kmeans", "mcr", "rgb_overlay", "image_math",
                    "topographic_strip", "linescan",
                ):
                    action.setStatusTip(dense_only_reason)
                    action.setToolTip(dense_only_reason)
        if hasattr(self, "_peaks_view"):
            self._peaks_view.set_history_available(
                undo=bool(self._peak_edit_history and self._peak_edit_history.can_undo)
                and not busy,
                redo=bool(self._peak_edit_history and self._peak_edit_history.can_redo)
                and not busy,
            )
        if self._run_busy_in_progress:
            # Worker signals may refresh actions inside the helper event loop.
            for action in self._ui_actions.values():
                action.setEnabled(False)

    def _bind_tab(self, tabs: QTabWidget, index: int, source: str) -> None:
        tabs.setTabText(index, self._tr(source))
        self._translatable_tabs.append((tabs, index, source))

    def _update_language_action_checks(self) -> None:
        if hasattr(self, "_english_action"):
            self._english_action.setChecked(self._language == "en")
        if hasattr(self, "_zh_action"):
            self._zh_action.setChecked(self._language == "zh_CN")

    @staticmethod
    def _default_project_root() -> Path:
        examples = Path.cwd() / "Examples"
        return examples if examples.is_dir() else Path.cwd()

    def fit_to_available_screen(self) -> None:
        """Place the instrument workbench within the primary screen bounds."""
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        # QScreen.availableGeometry() is already expressed in device-
        # independent (logical) pixels. Dividing it by DPR a second time made
        # the window undersized or pushed past the screen at 150/200% scaling.
        available_width = max(1, available.width())
        available_height = max(1, available.height())
        width = max(self.minimumWidth(), min(1500, int(available_width * 0.97)))
        height = max(self.minimumHeight(), min(900, int(available_height * 0.97)))
        self.resize(width, height)
        self.move(
            available.left() + max(0, (available_width - width) // 2),
            available.top() + max(0, (available_height - height) // 2),
        )

    # --- Menu construction ---

    def _build_instrument_shell(self) -> QWidget:
        """Single-viewer shell (native TOF-DR paradigm): an icon command bar drives
        one large display switched between Spectrum / Images / Profiles / 3D /
        Peaks, with a narrow open-files list on the right."""
        shell = QWidget()
        shell.setObjectName("InstrumentShell")
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._view_bar = ViewCommandBar()
        self._view_bar.view_selected.connect(self._show_main_view)
        self._view_bar.tool_triggered.connect(self._on_view_tool)
        layout.addWidget(self._view_bar)

        self._context_bar = ContextActionBar()
        layout.addWidget(self._context_bar)

        body = QSplitter(Qt.Horizontal)
        body.setObjectName("WorkbenchSplitter")
        body.setHandleWidth(5)
        self._workbench_splitter = body

        # Log/Fit live in the responsive context bar in the main workbench.
        # SpectrumView keeps its small strip for standalone reuse and tests.
        self._spectrum_view = SpectrumView(show_toolbar=False)
        self._spectrum_view.tool_triggered.connect(self._on_spectrum_tool)
        # The no-data page's primary button reuses the canonical Open command
        # rather than opening a second file-loading path.
        self._spectrum_view.open_requested.connect(
            lambda: self._dispatch_ui_action("open")
        )
        self._spectrum_view.recent_file_requested.connect(self._open_recent_file)
        self._spectrum_panel = self._spectrum_view.panel
        self._peaks_view = PeaksView()
        self._peak_table = self._peaks_view.peak_table
        self._candidate_table = self._peaks_view.candidate_table
        self._assign_btn = self._peaks_view.assign_button
        self._images_view = CanvasHostView(title="Images", ndisplay=2)
        # Profiles reuse the existing depth tab (creates self._depth_panel + controls).
        self._profiles_view = self._build_depth_tab()
        # 3D view: existing volume controls (left) + the shared canvas host (right).
        volume_controls = self._build_volume_viewer_tab()
        self._volume_canvas_host = CanvasHostView(title="3D Volume", ndisplay=3)
        from tof_sims_studio.ui.volume_projections import VolumeProjectionPanel

        self._volume_projection_panel = VolumeProjectionPanel()
        self._volume_projection_panel.set_volume(None, tr=self._tr)
        # Keep the projection strip narrow so the canvas still owns most of
        # the view width at small window sizes (layout-resilience contract).
        self._volume_projection_panel.setMinimumWidth(180)
        self._volume_projection_panel.setMaximumWidth(220)
        self._volume_view = QSplitter(Qt.Horizontal)
        self._volume_view.setHandleWidth(5)
        self._volume_view.addWidget(volume_controls)
        self._volume_view.addWidget(self._volume_canvas_host)
        self._volume_view.addWidget(self._volume_projection_panel)
        self._volume_view.setStretchFactor(0, 0)
        self._volume_view.setStretchFactor(1, 1)
        self._volume_view.setStretchFactor(2, 0)
        self._volume_view.setSizes([280, 620, 200])
        # Platform dashboard: capability matrix + plugin health. Pure presentation,
        # no canvas -- built from the declarative capability registry.
        from tof_sims_studio.ui.platform_dashboard import PlatformDashboardWidget
        from tof_sims_studio.platform.capabilities import default_platform_capabilities

        self._platform_dashboard = PlatformDashboardWidget()
        self._platform_dashboard.set_capabilities(default_platform_capabilities())
        self._platform_dashboard.refresh_requested.connect(self._run_plugin_health_probe)
        # QC dashboard: surfaces the QC JSON the pipeline writes (annotation QC,
        # intake QC, reference comparison). Pure-presentation; fed by
        # _on_auto_analysis_result reading qc/*.json from the result package.
        from tof_sims_studio.ui.qc_dashboard import QCDashboardWidget

        self._qc_dashboard = QCDashboardWidget()
        self._views: dict[str, QWidget] = {
            "spectrum": self._spectrum_view,
            "images": self._images_view,
            "profiles": self._profiles_view,
            "volume": self._volume_view,
            "peaks": self._peaks_view,
            "platform": self._platform_dashboard,
            "qc": self._qc_dashboard,
        }
        self._view_stack = QStackedWidget()
        self._view_stack.setObjectName("ViewStack")
        for key in ("spectrum", "images", "profiles", "volume", "peaks", "platform", "qc"):
            self._view_stack.addWidget(self._views[key])

        self._file_list = FileListPanel()
        self._file_list.file_activated.connect(self._on_file_selected)

        # Optional workspace context stays out of the main scientific canvas
        # until the user explicitly opens the sidebar.
        self._sidebar_tabs = QTabWidget()
        self._sidebar_tabs.setObjectName("WorkspaceSidebar")
        self._sidebar_tabs.setMaximumWidth(300)
        self._sidebar_tabs.tabBar().setExpanding(True)
        self._sidebar_tabs.tabBar().setUsesScrollButtons(False)
        self._sidebar_tabs.tabBar().setElideMode(Qt.ElideRight)
        self._sidebar_tabs.addTab(self._project_explorer, "")
        self._sidebar_tabs.addTab(self._file_list, "")
        self._sidebar_tabs.addTab(self._workflow_panel, "")
        self._bind_tab(self._sidebar_tabs, 0, "Project")
        self._bind_tab(self._sidebar_tabs, 1, "Recent")
        self._bind_tab(self._sidebar_tabs, 2, "Status")
        self._sidebar_tabs.setCurrentWidget(self._file_list)
        self._sidebar_tabs.hide()
        self._file_list.hide()

        body.addWidget(self._view_stack)
        body.addWidget(self._sidebar_tabs)
        body.setStretchFactor(0, 1)
        body.setStretchFactor(1, 0)
        body.setCollapsible(0, False)
        body.setCollapsible(1, True)
        body.setSizes([1, 0])
        layout.addWidget(body, stretch=1)

        self._peaks_view.peak_row_selected.connect(self._on_peak_row_selected)
        self._peaks_view.peak_activated.connect(self._on_peak_activated)
        self._peaks_view.assign_requested.connect(self._assign_selected_candidate)
        self._peaks_view.assign_formula_requested.connect(self._on_assign_formula)
        self._peaks_view.add_peak_requested.connect(self._on_add_manual_peak)
        self._peaks_view.delete_requested.connect(self._on_delete_peak)
        self._peaks_view.flag_requested.connect(self._on_flag_peak)
        self._peaks_view.undo_requested.connect(self._undo_peak_edit)
        self._peaks_view.redo_requested.connect(self._redo_peak_edit)
        self._peaks_view.mapping_requested.connect(self._generate_mapping_for_selected)
        self._peaks_view.depth_requested.connect(self._generate_depth_for_selected)
        self._peaks_view.volume_requested.connect(self._generate_3d_for_selected)
        self._peaks_view.properties_edited.connect(self._on_peak_properties_edited)
        self._peaks_view.window_panel.mass_selected.connect(
            self._on_peak_window_dragged
        )
        self._peaks_view.window_panel.window_bounds_changed.connect(
            self._on_peak_window_bounds_changed
        )
        self._map_btn = self._peaks_view.map_button
        self._depth_btn = self._peaks_view.depth_button
        self._peak3d_btn = self._peaks_view.volume_button
        return shell

    def _show_main_view(self, key: str) -> None:
        """Switch the single main display; reparent the shared napari canvas into
        the Images / 3D host on demand."""
        view = self._views.get(key)
        if view is None:
            return
        for host in (self._images_view, self._volume_canvas_host):
            host.release_canvas()
        host = {"images": self._images_view, "volume": self._volume_canvas_host}.get(key)
        if host is not None:
            try:
                canvas = self._ensure_napari_canvas()
                if isinstance(canvas, QWidget):
                    host.take_canvas(canvas)
                canvas.viewer.dims.ndisplay = host.ndisplay
            except Exception as exc:  # no GPU/OpenGL/remote desktop: keep shell alive
                message = "Image and 3D viewer unavailable on this system."
                host.show_unavailable(message)
                if not self._viewer_failure_reported:
                    import logging

                    logging.getLogger(__name__).warning(
                        "napari viewer unavailable: %s", exc
                    )
                    self._properties_panel.log(self._tr(message))
                    self._viewer_failure_reported = True
                self._status_bar.showMessage(self._tr(message))
        self._view_stack.setCurrentWidget(view)
        self._view_bar.set_active_view(key)
        self._context_bar.set_context(key)
        self._context_bar.setVisible(bool(self._context_bar.action_keys_for(key)))
        self._clear_plot_cursor_readout()
        self._cursor_status.setVisible(key in {"spectrum", "profiles"})
        action = self._view_actions.get(key)
        if action is not None:
            action.setChecked(True)
        if self._ui_actions:
            self._update_action_states()

    def _on_view_tool(self, key: str) -> None:
        # The compact command bar is only a second presentation of the same
        # canonical QAction. This keeps shortcut, menu and button behavior equal.
        action = self._ui_actions.get(key)
        if action is not None:
            action.trigger()

    def _active_plot_panel(self) -> SpectrumPanel | None:
        view_key = self._current_view_key()
        if view_key == "spectrum":
            return self._spectrum_panel
        if view_key == "profiles":
            return self._depth_panel
        return None

    def _reset_active_plot_view(self) -> None:
        panel = self._active_plot_panel()
        if panel is None:
            return
        panel.reset_view()
        self._status_bar.showMessage(self._tr("Plot view reset to full data"))

    def _fit_active_plot_y(self) -> None:
        panel = self._active_plot_panel()
        if panel is None:
            return
        if panel.fit_visible_y():
            self._status_bar.showMessage(self._tr("Y axis fitted to visible data"))

    def _on_plot_cursor_moved(self, x_value: float, y_value: float) -> None:
        if self._current_view_key() == "spectrum":
            text = f"m/z {x_value:.4f}  |  {self._tr('Counts')} {y_value:.4g}"
        else:
            text = (
                f"X {x_value:.4g}  |  {self._tr('Intensity')} {y_value:.4g}"
            )
        self._cursor_status.setText(text)

    def _clear_plot_cursor_readout(self) -> None:
        if not hasattr(self, "_cursor_status"):
            return
        if self._current_view_key() == "spectrum":
            self._cursor_status.setText(f"m/z —  |  {self._tr('Counts')} —")
        elif self._current_view_key() == "profiles":
            self._cursor_status.setText(f"X —  |  {self._tr('Intensity')} —")
        else:
            self._cursor_status.clear()

    def _on_spectrum_tool(self, key: str) -> None:
        if key == "log":
            enabled = self._spectrum_view.log_scale
            action = self._ui_actions.get("spectrum_log")
            if action is not None:
                action.setChecked(enabled)
            message = self._tr(
                "Logarithmic Y axis enabled"
                if enabled
                else "Linear Y axis enabled"
            )
            self._status_bar.showMessage(message)
            return
        if key == "fit":
            self._status_bar.showMessage(self._tr("Spectrum axes fitted to data"))
            return
        if key == "marks":
            enabled = self._spectrum_view.panel.peak_marks_enabled
            self._status_bar.showMessage(self._tr(
                "Integer peak marks shown"
                if enabled
                else "Integer peak marks hidden"
            ))
            return
        if key == "expand":
            factor = self._spectrum_view.panel.y_expander
            self._status_bar.showMessage(self._tr(
                "Low-intensity region expanded ×10"
                if factor > 1.0
                else "Intensity expander off"
            ))

    _DEPTH_CURVE_HEADERS = ("Curve", "m/z", "LoMass", "HiMass", "ROI")

    def _build_depth_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        self._depth_panel = SpectrumPanel(
            peak_selection_enabled=False,
            x_minimum=0.0,
            title_source="Profiles",
            x_label_source="Distance / cycle",
            y_label_source="Intensity (counts)",
            empty_message_source=(
                "No depth curve yet.\n\n"
                "Select a peak in the Peaks view (or on the spectrum), then use "
                "Analyze > Depth Curve for Selected Peak (Ctrl+D). Set a sputter "
                "rate (Analyze > Set Sputter Rate) to show depth in nm."
            ),
        )
        # TOF-DR Profiles keeps a per-curve table next to the plot so every
        # curve's integration window (LoMass/HiMass) and ROI stay auditable.
        self._depth_curve_entries: list[dict[str, object]] = []
        self._depth_curve_table = QTableWidget(0, len(self._DEPTH_CURVE_HEADERS))
        self._depth_curve_table.setObjectName("DepthCurveTable")
        self._depth_curve_table.setHorizontalHeaderLabels(
            [self._tr(header) for header in self._DEPTH_CURVE_HEADERS]
        )
        self._depth_curve_table.verticalHeader().hide()
        self._depth_curve_table.setAlternatingRowColors(True)
        self._depth_curve_table.setShowGrid(False)
        self._depth_curve_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._depth_curve_table.setSelectionBehavior(QTableWidget.SelectRows)
        # Without an explicit resize mode the columns shared the width evenly
        # and clipped both headers ("HiMass" -> "HiMa") and the ROI column.
        depth_header = self._depth_curve_table.horizontalHeader()
        depth_header.setSectionResizeMode(QHeaderView.ResizeToContents)
        depth_header.setSectionResizeMode(0, QHeaderView.Stretch)
        depth_header.setMinimumSectionSize(48)
        depth_split = QSplitter(Qt.Horizontal)
        depth_split.setObjectName("DepthSplitter")
        depth_split.setHandleWidth(7)
        depth_split.setChildrenCollapsible(False)
        depth_split.addWidget(self._depth_curve_table)
        depth_split.addWidget(self._depth_panel)
        depth_split.setStretchFactor(0, 0)
        depth_split.setStretchFactor(1, 1)
        depth_split.setSizes([360, 900])
        layout.addWidget(depth_split, stretch=1)
        return tab

    def _rebuild_depth_curve_table(self) -> None:
        """Refresh the Profiles curve table from ``self._depth_curve_entries``."""
        table = self._depth_curve_table
        table.setRowCount(0)
        for entry in self._depth_curve_entries:
            row = table.rowCount()
            table.insertRow(row)
            label_item = QTableWidgetItem(str(entry.get("label") or ""))
            color = str(entry.get("color") or "").strip()
            if color:
                label_item.setForeground(QColor(color))
            mass = entry.get("mass")
            lo = entry.get("lo")
            hi = entry.get("hi")
            values = (
                f"{float(mass):.4f}" if mass is not None else "—",
                f"{float(lo):.4f}" if lo is not None else "—",
                f"{float(hi):.4f}" if hi is not None else "—",
                self._tr(str(entry.get("roi") or "Full")),
            )
            table.setItem(row, 0, label_item)
            for column, value in enumerate(values, start=1):
                table.setItem(row, column, QTableWidgetItem(value))

    def _label_depth_curve_end(self, label: str, color: str) -> None:
        """Tag the right end of the newest depth curve like TOF-DR does."""
        ax = self._depth_panel.ax
        if not ax.lines:
            return
        line = ax.lines[-1]
        xdata = np.asarray(line.get_xdata(), dtype=float)
        ydata = np.asarray(line.get_ydata(), dtype=float)
        if xdata.size == 0 or not np.isfinite(ydata[-1]):
            return
        ax.annotate(
            label,
            xy=(float(xdata[-1]), float(ydata[-1])),
            xytext=(-5, 0),
            textcoords="offset points",
            color=color,
            fontsize=8,
            ha="right",
            va="center",
            fontproperties=self._depth_panel._font_properties,
        )

    # --- Interactive peak workflow ---

    def _on_annotation_progress(self, message: str) -> None:
        if message == "Annotation cancelled":
            self._finish_task_progress()
        self._status_bar.showMessage(self._tr(message))

    def _on_annotation_ready(self, annotation) -> None:
        self._finish_task_progress()
        calibration = dict(annotation.calibration or {})
        self._spec_polarity = annotation.polarity or "Positive"
        from tof_sims_studio.pipeline.report_volume import compose_mass_calibration

        display_calibration = calibration or {"status": "not_applied"}
        if calibration.get("status") == "rejected":
            # Older annotation payloads retain a rejected fit as evidence;
            # their displayed coordinates still use the original mass axis.
            display_calibration = {
                "status": "not_applied", "rejected_calibration": calibration,
            }
        try:
            # Validate even metadata-only datasets, whose controller has no
            # dense axis for _sync_automatic_calibration to inspect.
            compose_mass_calibration(None, display_calibration)
            axis_sync = self._sync_automatic_calibration(calibration)
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            self._on_error(str(exc))
            return
        self._retire_window_worker("_ion_volume_worker")
        self._ion_volume_cache = None
        # Automatic annotation is rebuilt from the original RAW-header axis.
        self._invalidate_depth_curves()
        self._display_mass_calibration = deepcopy(display_calibration)

        # Applying the transform emits dataset_replaced synchronously, which
        # invalidates stale derived state.  Install the worker's calibrated
        # spectrum and peak list only after that revision transition completes.
        annotation_peak_list = getattr(annotation, "peak_list", None)
        restored_peak_list = self._load_peak_list_state()
        if restored_peak_list is not None:
            self._set_peak_list(restored_peak_list)
            self._annotated_peaks = [
                peak.to_dict() for peak in restored_peak_list.peaks
            ]
            self._properties_panel.log(self._tr("Peak list restored from previous review."))
        else:
            self._set_peak_list(annotation_peak_list)
            self._annotated_peaks = list(annotation.peaks)
            if self._peak_list is not None:
                self._annotated_peaks = [
                    peak.to_dict() for peak in self._peak_list.peaks
                ]
        self._spec_mass_axis = np.asarray(annotation.mass_axis, dtype=float)
        self._spec_intensity = np.asarray(annotation.intensity, dtype=float)
        self._spectrum_panel.plot_annotated(
            annotation.mass_axis,
            annotation.intensity,
            self._annotated_peaks,
            title="Calibrated total spectrum",
        )
        if self._peak_list is not None:
            self._saturation_suspect_masses = self._saturation_suspects_from(
                calibration
            )
            self._peaks_view.set_saturation_suspects(self._saturation_suspect_masses)
            self._peaks_view.load_peak_list(self._peak_list)
            self._properties_panel.peak_review.load_peak_list(self._peak_list)
        else:
            self._saturation_suspect_masses = self._saturation_suspects_from(
                calibration
            )
            self._fill_peak_table(annotation.peaks)
        if calibration.get("status") == "applied":
            rms = calibration.get("rms_residual_ppm")
            message = self._tr("Mass calibration applied")
            if isinstance(rms, (int, float)):
                message += f" (RMS ~{rms:.1f} ppm)"
            self._properties_panel.log(message)
        else:
            self._properties_panel.log(
                self._tr("Mass calibration not applied (insufficient lock masses)")
            )
            self._last_calibration_report = None
            self._update_calibration_chip()
        calibration_record = self._automatic_calibration_record(
            calibration,
            peak_count=len(annotation.peaks),
            controller_axis_sync=axis_sync,
        )
        # A rejected fit is still preserved in History, but it must not become
        # the provenance claimed by later peak searches, filters or exports.
        if calibration.get("status") == "applied":
            self._last_calibration_report = calibration_record.to_dict()
        self._update_calibration_chip()
        # Interactive runs never produce qc/*.json; seed the QC dashboard with
        # the live calibration so its calibration section is not stuck on
        # "Not available". A result-package report wins and is kept.
        if hasattr(self, "_qc_dashboard") and not self._qc_dashboard.has_report():
            self._qc_dashboard.set_qc_report(
                {"annotation": {"mass_calibration": calibration}}
            )
            # The chip belongs to the same truth as the dashboard: interactive
            # calibration evidence is now visible in the QC view.
            self._set_status_chip(self._qc_status, "QC LIVE", state="active")
        self._publish_operation(calibration_record)
        self._status_bar.showMessage(self._tr("Spectrum calibrated and annotated."))
        self._update_action_states()

    def _sync_automatic_calibration(self, calibration: dict[str, object]) -> str:
        """Apply one worker calibration to the controller's effective mass axis.

        Annotation workers operate on a high-resolution spectrum built from the
        vendor RAW header, while ion images and later analyses use the
        controller dataset.  Both must receive the same square-root transform.
        """
        if calibration.get("status") != "applied":
            return "Vendor header retained"
        dataset = self._controller.dataset
        if dataset is None or dataset.mass_axis is None:
            return "Display-only (no dense mass axis)"

        from tof_sims_studio.core.annotation.calibration import MassCalibrationFit

        slope = float(calibration["sqrt_slope"])
        intercept = float(calibration["sqrt_intercept"])
        rms = float(calibration.get("rms_residual_ppm", 0.0) or 0.0)
        if not np.isfinite(slope) or slope <= 0.0 or not np.isfinite(intercept):
            raise ValueError("automatic calibration coefficients are invalid")
        transform_id = f"automatic-lock-mass:{slope.hex()}:{intercept.hex()}"
        already_applied = self._controller.has_applied_mass_transform(transform_id)
        fit = MassCalibrationFit(
            sqrt_slope=slope,
            sqrt_intercept=intercept,
            rms_residual_ppm=rms,
            n_points=int(calibration.get("matched_lock_count", 0) or 0),
            residuals_da=(),
        )
        changed = self._controller.apply_mass_calibration(
            fit,
            transform_id=transform_id,
        )
        if already_applied:
            return "Already synchronized"
        return "Synchronized" if changed else "Already aligned"

    def _automatic_calibration_record(
        self,
        calibration: dict[str, object],
        *,
        peak_count: int,
        controller_axis_sync: str = "Not checked",
    ) -> OperationRecord:
        """Convert lock-mass output into a persistent, row-level audit result."""
        from tof_sims_studio.core.annotation.calibration import apply_sqrt_mass_model

        applied = calibration.get("status") == "applied"
        slope = calibration.get("sqrt_slope")
        intercept = calibration.get("sqrt_intercept")
        try:
            slope_value = float(slope)
            intercept_value = float(intercept)
            has_fit = np.isfinite(slope_value) and np.isfinite(intercept_value)
        except (TypeError, ValueError):
            slope_value = 1.0
            intercept_value = 0.0
            has_fit = False

        def calibrated_mass(observed: float) -> float:
            if not has_fit:
                return observed
            return float(apply_sqrt_mass_model(slope_value, intercept_value, observed))

        evidence_rows: list[tuple[object, ...]] = []
        for included, entry in (
            *((True, row) for row in calibration.get("matched_locks", ()) or ()),
            *((False, row) for row in calibration.get("excluded_locks", ()) or ()),
        ):
            observed = float(entry.get("observed_mass", 0.0))
            exact = float(entry.get("exact_mass", 0.0))
            corrected = calibrated_mass(observed)
            residual_da = exact - corrected
            residual_ppm = residual_da / exact * 1.0e6 if exact else 0.0
            fit_state = "Used" if included and applied else (
                "Candidate" if included else "Excluded"
            )
            evidence_rows.append(
                (
                    fit_state,
                    str(entry.get("label", "")),
                    f"{observed:.6f}",
                    f"{exact:.6f}",
                    f"{corrected:.6f}" if has_fit else "-",
                    f"{residual_da * 1.0e3:+.3f}",
                    f"{residual_ppm:+.2f}",
                    str(entry.get("reason", "")),
                )
            )

        matched = int(calibration.get("matched_lock_count", 0) or 0)
        excluded = len(calibration.get("excluded_locks", ()) or ())
        reason = str(calibration.get("reason", ""))
        if applied:
            summary = "Automatic lock-mass calibration applied; every reference and residual is shown below."
            status = "success"
        else:
            summary = "Automatic lock-mass calibration was not applied; the vendor-header mass axis was retained."
            status = "warning"
        results: dict[str, object] = {
            "Calibration status": "Applied" if applied else "Not applied",
            "Controller mass axis": controller_axis_sync,
            "Matched references": matched,
            "Excluded references": excluded,
        }
        for label, key in (
            ("Slope", "sqrt_slope"),
            ("Intercept", "sqrt_intercept"),
            ("RMS residual (ppm)", "rms_residual_ppm"),
            ("RMS residual (Da)", "rms_residual_da"),
            ("Maximum residual (Da)", "max_abs_residual_da"),
        ):
            value = calibration.get(key)
            if value is not None:
                results[label] = value
        notes = []
        if reason:
            notes.append(f"Reason: {reason}")
        if excluded:
            notes.append(
                "Excluded references were not used in the fit; their residuals remain visible for review."
            )
        return OperationRecord.create(
            operation_key="automatic_mass_calibration",
            title="Automatic Mass Calibration",
            status=status,
            summary=summary,
            dataset=self._active_dataset_label(),
            parameters={
                "Mode": "Automatic lock-mass",
                "Model": calibration.get("model", "linear_sqrt_mass"),
                "Polarity": self._spec_polarity,
                "Detected peaks": peak_count,
            },
            results=results,
            evidence_columns=(
                "Fit",
                "Reference",
                "Observed m/z",
                "Exact m/z",
                "Calibrated m/z",
                "Residual (mDa)",
                "Residual (ppm)",
                "Reason",
            ),
            evidence_rows=evidence_rows,
            notes=notes,
            provenance={
                "Algorithm": "Robust square-root TOF lock-mass calibration",
                "Source mass axis": "Vendor RAW header",
                "Downstream result": "Calibrated spectrum and formula annotation",
            },
        )

    @staticmethod
    def _saturation_suspects_from(calibration: dict[str, object]) -> tuple[float, ...]:
        """Exact masses of lock references dropped as detector-saturation
        suspects (dominant intensity). Their peaks keep the biased mass error
        on purpose -- the peak table flags them with ⚠ instead of hiding it."""
        masses: list[float] = []
        for entry in calibration.get("excluded_locks", ()) or ():
            if str(entry.get("reason", "")) != "dominant_peak_intensity_excluded":
                continue
            try:
                masses.append(float(entry.get("exact_mass")))
            except (TypeError, ValueError):
                continue
        return tuple(masses)

    def _fill_peak_table(self, peaks: list[dict]) -> None:
        if self._peak_table is None:
            return
        suspects = getattr(self, "_saturation_suspect_masses", ())
        self._peak_table.setRowCount(0)
        for peak in peaks:
            row = self._peak_table.rowCount()
            self._peak_table.insertRow(row)
            ppm = peak.get("mass_error_ppm")
            ppm_text = (
                f"{ppm:+.1f}" if isinstance(ppm, (int, float)) and ppm == ppm else "-"
            )
            mass_value = float(peak.get("mass", 0.0))
            saturation_suspect = ppm_text != "-" and any(
                abs(mass_value - suspect) <= 0.02 for suspect in suspects
            )
            values = [
                f"{float(peak.get('mass', 0.0)):.4f}",
                str(peak.get("ion_label") or ""),
                str(peak.get("formula") or ""),
                str(peak.get("confidence") or "-"),
                ppm_text,
                f"{float(peak.get('snr', 0.0)):.0f}",
                f"{float(peak.get('fwhm_da', peak.get('fwhm', 0.0))) * 1000:.1f}",
                str(peak.get("status") or "unassigned"),
                str(peak.get("provenance") or "auto"),
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col in (0, 4, 5, 6):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                elif col in (3, 7):
                    item.setTextAlignment(Qt.AlignCenter)
                else:  # ion label -> left
                    item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                if col == 4 and saturation_suspect:
                    # Amber cell instead of a ⚠ glyph (tofu in the table font).
                    item.setBackground(QColor("#fff3cd"))
                self._peak_table.setItem(row, col, item)

    # -- manual curation (workbench) ------------------------------------------
    def _bind_peak_edit_history(self, peak_list: PeakList | None) -> None:
        if peak_list is None:
            self._peak_edit_history = None
        elif (
            self._peak_edit_history is None
            or self._peak_edit_history.peak_list is not peak_list
        ):
            self._peak_edit_history = PeakEditHistory(peak_list)
        self._update_action_states()

    def _set_peak_list(self, peak_list: PeakList | None) -> None:
        self._peak_list = peak_list
        self._bind_peak_edit_history(peak_list)

    def _peak_history(self) -> PeakEditHistory | None:
        if self._peak_list is None:
            return None
        self._bind_peak_edit_history(self._peak_list)
        return self._peak_edit_history

    def _peak_list_path(self) -> Path | None:
        if not self._persist_session_state:
            return None
        source = self._active_dataset_source()
        if not source:
            return None
        raw = Path(source)
        source_key = self._dataset_id() or hashlib.sha256(
            str(raw).encode("utf-8")
        ).hexdigest()[:16]
        safe_stem = "".join(
            char if char.isalnum() or char in {"-", "_"} else "_"
            for char in (raw.stem or "dataset")
        )
        return self._workspace_state_root() / "peak_lists" / f"{safe_stem}-{source_key}.json"

    def _persist_peak_list(self) -> None:
        if self._peak_list is None:
            return
        path = self._peak_list_path()
        if path is None:
            return
        temporary: Path | None = None
        try:
            from uuid import uuid4

            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
            payload = {
                "schema": "tof-sims-studio-peak-list-state-v1",
                "dataset_id": self._dataset_id(),
                "dataset_source": self._active_dataset_source(),
                "dataset_revision_id": self._dataset_revision_id(),
                "peak_list": self._peak_list.to_dict(),
            }
            with temporary.open("x", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            os.replace(temporary, path)
        except OSError as exc:
            logging.getLogger(__name__).warning("peak list save failed: %s", exc)
            message = f"{self._tr('Peak list was not saved')}: {exc}"
            self._properties_panel.log(message)
            self._status_bar.showMessage(message)
        finally:
            if temporary is not None:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass

    def _load_peak_list_state(self) -> PeakList | None:
        path = self._peak_list_path()
        if path is None or not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict) and "peak_list" in payload:
                saved_dataset_id = str(payload.get("dataset_id") or "")
                if saved_dataset_id and saved_dataset_id != self._dataset_id():
                    return None
                peak_payload = payload.get("peak_list")
            else:
                peak_payload = payload
            if not isinstance(peak_payload, dict):
                return None
            return PeakList.from_dict(peak_payload)
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "peak list state load failed from %s: %s", path, exc
            )
            return None

    def _refresh_peak_list(self) -> None:
        if self._peak_list is not None:
            selected_peak_id = self._peaks_view.current_peak_id()
            self._peaks_view.load_peak_list(self._peak_list)
            self._properties_panel.peak_review.load_peak_list(
                self._peak_list,
                selected_peak_id=selected_peak_id,
            )
            self._annotated_peaks = [
                peak.to_dict() for peak in self._peak_list.peaks
            ]
            if self._spec_mass_axis is not None and self._spec_intensity is not None:
                old_xlim = tuple(map(float, self._spectrum_panel.ax.get_xlim()))
                old_ylim = tuple(map(float, self._spectrum_panel.ax.get_ylim()))
                self._spectrum_panel.plot_annotated(
                    self._spec_mass_axis,
                    self._spec_intensity,
                    self._annotated_peaks,
                    title="Calibrated total spectrum",
                )
                home_xlim, home_ylim = self._spectrum_panel.home_limits
                restore_xlim = (
                    old_xlim
                    if home_xlim is not None
                    and home_xlim[0] <= old_xlim[0] < old_xlim[1] <= home_xlim[1]
                    else None
                )
                restore_ylim = (
                    old_ylim
                    if home_ylim is not None
                    and home_ylim[0] <= old_ylim[0] < old_ylim[1] <= home_ylim[1]
                    else None
                )
                self._spectrum_panel.set_view_limits(
                    xlim=restore_xlim,
                    ylim=restore_ylim,
                )
                selected = self._selected_peak()
                if selected is not None:
                    self._spectrum_panel.highlight_mass(
                        float(selected.get("mass", 0.0))
                    )
            self._persist_peak_list()
        self._update_action_states()

    @staticmethod
    def _candidate_value(candidate: object, *names: str, default: object = "") -> object:
        for name in names:
            if isinstance(candidate, dict) and name in candidate:
                return candidate[name]
            if hasattr(candidate, name):
                return getattr(candidate, name)
        return default

    def _peak_intensity_at_mass(self, mass: float) -> float:
        if self._spec_mass_axis is None or self._spec_intensity is None:
            return 0.0
        axis = np.asarray(self._spec_mass_axis, dtype=float)
        intensity = np.asarray(self._spec_intensity, dtype=float)
        if axis.size == 0 or intensity.size == 0:
            return 0.0
        index = int(np.argmin(np.abs(axis - float(mass))))
        return float(intensity[index])

    def _publish_peak_edit_record(
        self,
        *,
        title: str,
        summary: str,
        peak_id: int | None = None,
        mass: float | None = None,
        formula: str | None = None,
        status: str = "success",
    ) -> None:
        results: dict[str, object] = {
            "Peak count": len(self._peak_list.peaks) if self._peak_list else 0,
        }
        if peak_id is not None:
            results["Peak ID"] = int(peak_id)
        if mass is not None:
            results["m/z"] = float(mass)
        if formula:
            results["Formula"] = formula
        self._publish_operation(
            OperationRecord.create(
                operation_key="peak_edit",
                title=title,
                status=status,
                summary=summary,
                dataset=self._active_dataset_label(),
                parameters={"Edit target": "Authoritative peak list"},
                results=results,
                provenance={
                    "Peak list": "In-memory PeakList with undo/redo history",
                    "Persistence": (
                        "Application session state"
                        if self._persist_session_state
                        else "Not persisted in this test/session"
                    ),
                },
            )
        )

    def _on_assign_formula(self, peak_id: int, formula: str) -> None:
        history = self._peak_history()
        if history is None:
            return
        try:
            peak = history.assign_peak(int(peak_id), formula)
        except (KeyError, ValueError) as exc:
            self._properties_panel.log(
                f"{self._tr('Assignment rejected')}: {exc}"
            )
            return
        self._properties_panel.log(f"{self._tr('Assigned')}: {formula}")
        self._refresh_peak_list()
        self._publish_peak_edit_record(
            title="Assign Peak",
            summary="A manual formula assignment was applied to the selected peak.",
            peak_id=int(peak_id),
            mass=float(peak.mass),
            formula=str(formula),
        )

    def _on_add_manual_peak(self, mz: float) -> None:
        history = self._peak_history()
        if history is None:
            return
        mz = float(mz)
        dataset = self._controller.dataset
        if not np.isfinite(mz) or mz < 0.0:
            self._status_bar.showMessage(
                self._tr("m/z must be finite and non-negative")
            )
            return
        if dataset is not None:
            low, high = dataset.metadata.mass_range_amu
            if not float(low) <= mz <= float(high):
                self._status_bar.showMessage(
                    f"{self._tr('m/z is outside the loaded data range')}: "
                    f"{low:.4f}–{high:.4f}"
                )
                return
        peak = history.add_peak(mz, self._peak_intensity_at_mass(mz))
        self._properties_panel.log(f"{self._tr('Added peak')}: m/z {mz:.4f}")
        self._refresh_peak_list()
        self._publish_peak_edit_record(
            title="Add Manual Peak",
            summary="A manually selected peak was added to the authoritative peak list.",
            peak_id=int(peak.peak_id),
            mass=float(peak.mass),
        )

    def _on_delete_peak(self, peak_id: int) -> None:
        history = self._peak_history()
        if history is None or self._peak_list is None:
            return
        try:
            peak = self._peak_list._get(int(peak_id))
        except KeyError:
            return
        answer = QMessageBox.question(
            self,
            self._tr("Delete Peak"),
            self._tr(
                "Delete peak {peak_id} at m/z {mass:.4f}? This can be undone."
            ).format(peak_id=int(peak_id), mass=float(peak.mass)),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        removed = history.delete_peak(int(peak_id))
        self._properties_panel.log(f"{self._tr('Deleted peak')}: {peak_id}")
        self._refresh_peak_list()
        self._publish_peak_edit_record(
            title="Delete Peak",
            summary="A peak was removed from the authoritative peak list.",
            peak_id=int(peak_id),
            mass=float(removed.mass),
        )

    def _on_flag_peak(self, peak_id: int) -> None:
        history = self._peak_history()
        if history is None or self._peak_list is None:
            return
        try:
            peak = self._peak_list._get(int(peak_id))
            if peak.status == "flagged":
                updated = history.flag_peak(int(peak_id), flagged=False)
                self._properties_panel.log(f"{self._tr('Unflagged peak')}: {peak_id}")
                title = "Unflag Peak"
                summary = "The selected peak was returned to its assignment state."
            else:
                updated = history.flag_peak(int(peak_id), flagged=True)
                self._properties_panel.log(f"{self._tr('Flagged peak')}: {peak_id}")
                title = "Flag Peak"
                summary = "The selected peak was marked for review."
        except KeyError:
            return
        self._refresh_peak_list()
        self._publish_peak_edit_record(
            title=title,
            summary=summary,
            peak_id=int(peak_id),
            mass=float(updated.mass),
            status="warning" if updated.status == "flagged" else "success",
        )

    def _undo_peak_edit(self) -> None:
        history = self._peak_history()
        if history is None or not history.can_undo:
            self._status_bar.showMessage(self._tr("No peak edit to undo"))
            self._update_action_states()
            return
        if not history.undo():
            self._status_bar.showMessage(self._tr("No peak edit to undo"))
            self._update_action_states()
            return
        self._properties_panel.log(self._tr("Peak edit undone"))
        self._status_bar.showMessage(self._tr("Peak edit undone"))
        self._refresh_peak_list()
        self._publish_peak_edit_record(
            title="Undo Peak Edit",
            summary="The most recent peak-list edit was undone.",
            status="info",
        )

    def _redo_peak_edit(self) -> None:
        history = self._peak_history()
        if history is None or not history.can_redo:
            self._status_bar.showMessage(self._tr("No peak edit to redo"))
            self._update_action_states()
            return
        if not history.redo():
            self._status_bar.showMessage(self._tr("No peak edit to redo"))
            self._update_action_states()
            return
        self._properties_panel.log(self._tr("Peak edit redone"))
        self._status_bar.showMessage(self._tr("Peak edit redone"))
        self._refresh_peak_list()
        self._publish_peak_edit_record(
            title="Redo Peak Edit",
            summary="The last undone peak-list edit was reapplied.",
            status="info",
        )

    def _on_peak_row_selected(self) -> None:
        peak = self._selected_peak()
        has = peak is not None
        if peak is not None:
            selected_mass = float(peak.get("mass", 0.0))
            self._spectrum_panel.highlight_mass(selected_mass)
            if (
                self._selected_peak_mass is None
                or abs(self._selected_peak_mass - selected_mass) > 0.02
            ):
                self._candidates = []
                if self._candidate_table is not None:
                    self._candidate_table.setRowCount(0)
                    self._candidate_table.clearSelection()
                self._peaks_view.set_candidate_assignment_available(False)
            self._selected_peak_mass = selected_mass
            # Selecting a peak is the analyst saying "identify this one" — rank
            # its formula candidates right away (debounced for keyboard sweeps).
            self._candidate_debounce.start()
            self._update_selected_peak_panels(peak)
        else:
            self._candidate_debounce.stop()
            self._spectrum_panel.highlight_mass(None)
            self._peaks_view.clear_peak_properties()
            self._peaks_view.clear_peak_window()
        dataset = self._controller.dataset
        is_depth = self._is_raw_depth_dataset(dataset)
        has_cube = bool(dataset and dataset.spectra_cube is not None)
        if self._map_btn is not None:
            self._map_btn.setEnabled(has and (has_cube or is_depth))
        if self._depth_btn is not None:
            self._depth_btn.setEnabled(has and is_depth)
        if self._peak3d_btn is not None:
            self._peak3d_btn.setEnabled(has and is_depth)
        blocked_reason = self._raw_event_unavailable_reason(dataset)
        for button in (self._depth_btn, self._peak3d_btn):
            if button is not None:
                button.setToolTip(blocked_reason)
        for key, enabled in (
            ("generate_mapping", has and (has_cube or is_depth)),
            ("generate_depth", has and is_depth),
            ("generate_3d", has and is_depth),
        ):
            action = self._ui_actions.get(key)
            if action is not None:
                action.setEnabled(enabled)
                if key in {"generate_depth", "generate_3d"}:
                    action.setToolTip(blocked_reason or action.text())

    def _auto_rank_selected_peak_candidates(self) -> None:
        """Fill the Formula candidates panel for the currently selected peak.

        Selection is intent enough: the analyst should not have to discover a
        separate Compound-ID command just to see what a known peak could be.
        Runs after a short debounce so arrow-key sweeps rank only the final
        row; a stale result (selection moved on meanwhile) is dropped.
        """
        peak = self._selected_peak()
        axis = self._spec_mass_axis
        intensity = self._spec_intensity
        if peak is None or axis is None or intensity is None:
            return
        # currentRow() survives clearSelection(); only a real selection counts.
        selection_model = self._peaks_view.peak_table.selectionModel()
        if selection_model is None or not selection_model.hasSelection():
            return
        measured = float(peak.get("mass", 0.0))
        if not math.isfinite(measured) or measured <= 0.0:
            return
        if (
            self._selected_peak_mass is None
            or abs(self._selected_peak_mass - measured) > 0.02
        ):
            return
        from tof_sims_studio.core.annotation.formula import rank_formula_candidates

        context_masses = None
        if self._peak_list is not None:
            context_masses = [float(p.mass) for p in self._peak_list.peaks]
        try:
            candidates = rank_formula_candidates(
                measured,
                polarity=self._spec_polarity,
                tolerance_da=0.05,
                mass_axis=np.asarray(axis, dtype=float),
                spectrum=np.asarray(intensity, dtype=float),
                max_candidates=12,
                context_peak_masses=context_masses,
            )
        except Exception:
            logging.getLogger(__name__).exception(
                "auto candidate ranking failed for m/z %.4f", measured
            )
            return
        current = self._selected_peak()
        if current is None or abs(float(current.get("mass", 0.0)) - measured) > 0.02:
            return
        self._candidates = list(candidates)
        self._fill_candidate_table(measured, self._candidates)

    def _update_selected_peak_panels(self, peak: dict) -> None:
        """Refresh the TOF-DR-style peak window + properties for *peak*."""
        if self._spec_mass_axis is not None and self._spec_intensity is not None:
            self._peaks_view.show_peak_window(
                self._spec_mass_axis, self._spec_intensity, peak
            )
        self._peaks_view.show_peak_properties(peak)

    def _on_peak_properties_edited(self, peak_id: int, changes: dict) -> None:
        """Apply a properties-pane edit to the authoritative PeakList (undoable)."""
        history = self._peak_history()
        if history is None or self._peak_list is None or not changes:
            return
        try:
            peak = self._peak_list._get(int(peak_id))
        except KeyError:
            return
        current_lo, current_hi = peak.integration_window()
        new_lo = float(changes.get(
            "lo_mass", peak.lo_mass if peak.lo_mass is not None else current_lo
        ))
        new_hi = float(changes.get(
            "hi_mass", peak.hi_mass if peak.hi_mass is not None else current_hi
        ))
        new_rsf = float(changes.get("rsf", peak.rsf))
        if not (0.0 < new_lo < new_hi) or not math.isfinite(new_rsf) or new_rsf <= 0.0:
            self._status_bar.showMessage(self._tr(
                "Invalid peak properties: need 0 < Mass Low < Mass High and RSF > 0"
            ))
            # Revert the editor to the authoritative values.
            self._peaks_view.show_peak_properties(peak.to_dict())
            return

        def _mutate(peaks: PeakList) -> Peak:
            target = peaks._get(int(peak_id))
            if "lo_mass" in changes or "hi_mass" in changes:
                # An analyst-set window is explicit from now on (no longer
                # re-derived from the detected shape).
                target.lo_mass = new_lo
                target.hi_mass = new_hi
            if "rsf" in changes:
                target.rsf = new_rsf
            for field in ("use_imaging", "use_profiling", "use_volume"):
                if field in changes:
                    setattr(target, field, bool(changes[field]))
            if "species_color" in changes:
                target.species_color = str(changes["species_color"])
            return target

        updated = history.apply("update", _mutate)
        self._refresh_peak_list()
        self._publish_peak_edit_record(
            title="Update Peak",
            summary="Peak window/RSF/output properties updated.",
            peak_id=int(peak_id),
            mass=float(updated.mass),
        )

    def _on_peak_window_dragged(self, center: float, tolerance: float) -> None:
        """A drag across the zoomed peak window sets its integration bounds."""
        peak = self._selected_peak()
        if peak is None or tolerance <= 0:
            return
        self._on_peak_properties_edited(
            int(peak["peak_id"]),
            {
                "lo_mass": float(center) - float(tolerance),
                "hi_mass": float(center) + float(tolerance),
            },
        )

    def _on_peak_window_bounds_changed(self, lo: float, hi: float) -> None:
        """A dragged red boundary line re-frames the selected peak's window."""
        peak = self._selected_peak()
        if peak is None:
            return
        self._on_peak_properties_edited(
            int(peak["peak_id"]),
            {"lo_mass": float(lo), "hi_mass": float(hi)},
        )

    def _on_peak_review_selected(self, peak_id: int) -> None:
        if int(peak_id) < 0:
            if self._selected_peak_mass is not None:
                self._spectrum_panel.highlight_mass(float(self._selected_peak_mass))
            return
        if self._peak_list is None:
            return
        try:
            peak = self._peak_list._get(int(peak_id))
        except KeyError:
            return
        if self._peak_table is not None:
            blocked = self._peak_table.blockSignals(True)
            try:
                for row in range(self._peak_table.rowCount()):
                    item = self._peak_table.item(row, 0)
                    if item is not None and item.data(Qt.UserRole) == int(peak_id):
                        self._peak_table.setCurrentCell(row, 0)
                        self._peak_table.selectRow(row)
                        break
            finally:
                self._peak_table.blockSignals(blocked)
        self._selected_peak_mass = float(peak.mass)
        self._spectrum_panel.highlight_mass(float(peak.mass))

    def _on_peak_activated(self, peak_id: int) -> None:
        if int(peak_id) < 0:
            if self._selected_peak_mass is not None:
                self._show_main_view("spectrum")
                self._spectrum_panel.highlight_mass(float(self._selected_peak_mass))
            return
        if self._peak_list is None:
            return
        try:
            peak = self._peak_list._get(int(peak_id))
        except KeyError:
            return
        mass = float(peak.mass)
        half_width = max(0.5, float(peak.fwhm_da) * 12.0)
        self._show_main_view("spectrum")
        self._spectrum_panel.set_view_limits(
            xlim=(max(0.0, mass - half_width), mass + half_width)
        )
        self._spectrum_panel.highlight_mass(mass)
        self._status_bar.showMessage(
            f"{self._tr('Spectrum centered at m/z {mass:.4f}').format(mass=mass)}"
        )

    def _on_evidence_mass_selected(self, mass: float) -> None:
        """Link a row in Results & Activity back to the active spectrum."""
        if self._spec_mass_axis is None or self._spec_intensity is None:
            self._status_bar.showMessage(self._tr("Load a spectrum first."))
            return
        axis = np.asarray(self._spec_mass_axis, dtype=float)
        finite = axis[np.isfinite(axis) & (axis >= 0.0)]
        if finite.size < 2:
            self._status_bar.showMessage(self._tr("No valid mass range is available."))
            return
        low, high = float(np.min(finite)), float(np.max(finite))
        target = float(mass)
        if not np.isfinite(target) or target < low or target > high:
            self._status_bar.showMessage(
                f"{self._tr('m/z is outside the loaded data range')}: {low:.4f}–{high:.4f}"
            )
            return

        full_span = high - low
        width = min(full_span, max(0.5, min(4.0, full_span * 0.04)))
        left, right = target - width / 2.0, target + width / 2.0
        if left < low:
            right += low - left
            left = low
        if right > high:
            left -= right - high
            right = high
        if not self._spectrum_panel.set_view_limits(
            xlim=(max(low, left), min(high, right))
        ):
            return
        self._selected_peak_mass = target
        self._show_main_view("spectrum")
        self._spectrum_panel.highlight_mass(target)
        self._spectrum_panel.fit_visible_y()
        self._status_bar.showMessage(
            self._tr("Evidence row centered at m/z {mass:.4f}").format(mass=target)
        )

    def _selected_peak(self) -> dict | None:
        if self._peak_table is None:
            return None
        if self._peak_list is not None and hasattr(self, "_peaks_view"):
            peak_id = self._peaks_view.current_peak_id()
            if peak_id is None:
                return None
            for peak in self._peak_list.peaks:
                if int(peak.peak_id) == int(peak_id):
                    return peak.to_dict()
            return None
        model = self._peak_table.selectionModel()
        rows = model.selectedRows() if model is not None else []
        if not rows:
            return None
        # Legacy fallback for annotation results that do not provide a PeakList.
        item = self._peak_table.item(rows[0].row(), 0)
        if item is None or not self._annotated_peaks:
            return None
        try:
            mz = float(item.text())
        except (TypeError, ValueError):
            index = rows[0].row()
            return (
                self._annotated_peaks[index]
                if 0 <= index < len(self._annotated_peaks)
                else None
            )
        return min(
            self._annotated_peaks,
            key=lambda p: abs(float(p.get("mass", 0.0)) - mz),
        )

    @staticmethod
    def _is_raw_depth_dataset(dataset) -> bool:
        """Only PHI RAW sources support streaming the original event records."""
        return bool(
            dataset is not None and dataset.metadata.is_depth_profile
            and Path(str(dataset.metadata.source_path or "")).suffix.lower() == ".raw"
            and dataset.raw_event_compatible
        )

    def _raw_event_unavailable_reason(self, dataset) -> str:
        if dataset is not None and not dataset.raw_event_compatible:
            return self._tr(
                "Exact RAW depth and 3D are unavailable after preprocessing. "
                "Mapping uses the current histogram cube. Reopen the original RAW, "
                "or export a cropped RAW and open that file."
            )
        return ""

    def _generate_mapping_for_selected(self) -> None:
        peak = self._selected_peak()
        if peak is None:
            return
        mass, tolerance = self._peak_integration_mass_tolerance(peak)
        label = str(peak.get("ion_label") or peak.get("formula") or f"m/z {mass:.3f}")
        dataset = self._controller.dataset
        # Single-cycle spectrum: direct ion image from the in-memory cube.
        if (
            dataset is not None and dataset.spectra_cube is not None
            and not self._is_raw_depth_dataset(dataset)
        ):
            cycle = self._current_cycle()
            image = self._controller.get_ion_image(mass, tolerance, cycle)
            if image is None:
                return
            try:
                self._show_main_view("images")
                canvas = self._ensure_napari_canvas()
                canvas.add_image(
                    image,
                    name=f"{label} (cycle {cycle})",
                    colormap="hot",
                    **self._image_layer_calibration(),
                )
                self._properties_panel.log(f"{self._tr('Mapping')}: {label}  (cycle {cycle})")
                if not dataset.raw_event_compatible:
                    self._status_bar.showMessage(self._tr(
                        "Mapping uses the current preprocessed histogram cube and its stored mass resolution."
                    ))
                    self._properties_panel.log(self._status_bar.currentMessage())
                self._update_action_states()
            except Exception as exc:
                self._log_viewer_unavailable(exc)
            return
        # Depth profile: stream a per-cycle ion volume (napari slider = cycle picker).
        if self._is_raw_depth_dataset(dataset):
            from tof_sims_studio.core.peaklist import peak_window_from_mapping

            self._start_ion_volume(
                mass, label, mode="map", tolerance=tolerance,
                display_bounds=peak_window_from_mapping(peak),
            )

    @staticmethod
    def _peak_integration_mass_tolerance(peak: dict) -> tuple[float, float]:
        """Resolve (center, half-width) for peak-driven image/depth integration.

        Prefers the peak's TOF-DR-style integration window (explicit bounds, or
        derived from the detected FWHM). Peaks without window information keep
        the legacy ±0.25 Da behaviour so old annotation payloads never silently
        change their integrated counts.
        """
        from tof_sims_studio.core.peaklist import peak_window_from_mapping

        window = peak_window_from_mapping(peak)
        if window is None:
            return float(peak.get("mass", 0.0)), 0.25
        lo, hi = window
        return (lo + hi) / 2.0, (hi - lo) / 2.0

    def _start_ion_volume(
        self, mass: float, label: str, mode: str, tolerance: float = 0.25,
        *, display_bounds=None,
    ) -> None:
        dataset = self._controller.dataset
        if not self._is_raw_depth_dataset(dataset):
            reason = self._raw_event_unavailable_reason(dataset)
            if reason:
                self._status_bar.showMessage(reason)
            return
        mass, tolerance = float(mass), float(tolerance)
        calibration = deepcopy(self._display_mass_calibration)
        display_bounds = tuple(display_bounds) if display_bounds is not None else None
        cache_key = (
            self._dataset_generation,
            str(dataset.metadata.source_path),
            mass,
            tolerance,
            json.dumps(calibration, sort_keys=True, default=str),
            display_bounds,
        )
        if self._ion_volume_cache is not None and self._ion_volume_cache[0] == cache_key:
            self._show_ion_volume(self._ion_volume_cache[1], label, mode)
            return
        if self._ion_volume_worker is not None and self._ion_volume_worker.isRunning():
            self._status_bar.showMessage(self._tr("Background analysis is still running"))
            return
        self._status_bar.showMessage(self._tr("Streaming per-cycle ion volume..."))
        from tof_sims_studio.workers.ion_volume_worker import IonVolumeWorker

        self._ion_volume_mode = mode
        self._ion_volume_label = label
        generation = self._dataset_generation
        worker = IonVolumeWorker(
            dataset.metadata.source_path, mass, tolerance, parent=self,
            calibration=calibration, display_bounds=display_bounds,
        )
        self._ion_volume_worker = worker
        worker.result_ready.connect(
            lambda volume, w=worker, g=generation, k=cache_key: self._on_ion_volume_ready_for_request(
                w, g, volume, k
            )
        )
        worker.error_occurred.connect(
            lambda message, w=worker, g=generation: self._on_aux_worker_error(
                w, g, message
            )
        )
        worker.finished.connect(self._on_window_worker_finished)
        self._ion_volume_worker.progress_update.connect(
            lambda message, w=worker, g=generation: self._on_aux_worker_progress(
                w, g, message
            )
        )
        self._ion_volume_worker.start()

    def _on_ion_volume_ready_for_request(self, worker, generation: int, volume, cache_key) -> None:
        if worker is not self._ion_volume_worker or generation != self._dataset_generation:
            return
        dataset = self._controller.dataset
        if (
            dataset is None
            or cache_key[1] != str(dataset.metadata.source_path)
            or cache_key[4] != json.dumps(self._display_mass_calibration, sort_keys=True, default=str)
        ):
            return
        self._ion_volume_cache = (cache_key, volume)
        evidence = getattr(worker, "integration_evidence", None)
        if evidence:
            integration = evidence["integration"]
            counts = evidence["tic_by_cycle"]
            self._publish_operation(OperationRecord.create(
                operation_key="ion_volume",
                title="3D volume" if self._ion_volume_mode == "3d" else "Per-cycle mapping",
                status="warning" if evidence.get("warnings") else "success",
                summary=self._ion_volume_label,
                parameters={
                    "Mass (amu)": cache_key[2],
                    "Tolerance (m/z)": cache_key[3],
                    "Mass interval": integration["display_window"],
                    "Source mass axis": integration["source_window"],
                    "Calibration": integration["calibration"],
                },
                results={"Counts": sum(counts), "Cycles": len(counts)},
                evidence_columns=("Cycle (zero-based)", "Counts"),
                evidence_rows=list(zip(evidence["cycle_indices"], counts)),
                notes=evidence.get("warnings", ()),
                provenance={"Source": str(dataset.metadata.source_path), "Evidence": evidence},
            ))
        self._on_ion_volume_ready(volume)

    def _on_aux_worker_error(self, worker, generation: int, message: str) -> None:
        if generation == self._dataset_generation and worker in (
            self._ion_volume_worker,
            self._depth_worker,
        ):
            self._on_error(message)

    def _on_aux_worker_progress(self, worker, generation: int, message: str) -> None:
        if generation == self._dataset_generation and worker in (
            self._ion_volume_worker,
            self._depth_worker,
        ):
            self._on_annotation_progress(message)

    def _on_ion_volume_ready(self, volume) -> None:
        for warning in getattr(volume, "warnings", ()):
            self._properties_panel.log(f"{self._tr('Warning')}: {warning}")
        self._show_ion_volume(volume, self._ion_volume_label, self._ion_volume_mode)

    def _show_ion_volume(self, volume, label: str, mode: str) -> None:
        try:
            segmentation = getattr(volume, "segmentation", {}) or {}
            estimated = segmentation.get("status") == "estimated"
            display_label = (
                f"{label} [{self._tr('Estimated cycle segmentation')}]"
                if estimated
                else label
            )
            self._show_main_view("volume" if mode == "3d" else "images")
            canvas = self._ensure_napari_canvas()
            calibration = self._image_layer_calibration()
            cycle_units = ("cycle", *(calibration.get("units", ("px", "px"))))
            cycle_scale = (1.0, *(calibration.get("scale", (1.0, 1.0))))
            axis_labels = (
                "Cycle",
                "Y (µm)" if calibration else "Y (px)",
                "X (µm)" if calibration else "X (px)",
            )
            if mode == "3d":
                canvas.add_volume(
                    volume.volume,
                    name=f"{display_label} volume",
                    colormap="hot",
                    scale=cycle_scale,
                    units=cycle_units,
                    axis_labels=axis_labels,
                )
            else:
                canvas.add_image(
                    volume.volume,
                    name=f"{display_label} volume",
                    colormap="hot",
                    scale=cycle_scale,
                    units=cycle_units,
                    axis_labels=axis_labels,
                )
                canvas.viewer.dims.ndisplay = 2
            if mode == "3d":
                self._current_volume_data = np.asarray(volume.volume)
                self._current_volume_context = {
                    "dataset": self._active_dataset_label(),
                    "dataset_source": self._active_dataset_source(),
                    "dataset_id": self._dataset_id(),
                    "input_revision_id": self._dataset_revision_id(),
                    "output_revision_id": self._dataset_revision_id(),
                }
                self._update_volume_projections(volume.volume, label=display_label)
                self._update_volume_button_states()
            if estimated:
                self._properties_panel.log(
                    self._tr("Cycle boundaries are estimated, not measured.")
                )
            if mode == "3d":
                self._properties_panel.log(f"{self._tr('3D volume')}: {label}")
            else:
                self._properties_panel.log(
                    f"{self._tr('Per-cycle mapping')}: {label} "
                    + self._tr("(use the cycle slider)")
                )
            self._update_action_states()
        except Exception as exc:
            self._log_viewer_unavailable(exc)

    def _log_viewer_unavailable(self, exc) -> None:
        import logging

        if not self._viewer_failure_reported:
            logging.getLogger(__name__).warning(
                "ion-image viewer unavailable: %s", exc
            )
            self._properties_panel.log(
                self._tr("Image viewer unavailable on this system.")
            )
            self._viewer_failure_reported = True
        self._status_bar.showMessage(
            self._tr("Image viewer unavailable on this system.")
        )

    def _on_set_sputter_rate(self) -> None:
        """Let the user set the sputter erosion rate to convert cycles → depth (nm)."""
        from qtpy.QtWidgets import QInputDialog

        rate, accepted = QInputDialog.getDouble(
            self,
            self._tr("Set Sputter Rate..."),
            self._tr("Sputter Rate (nm/s)")
            + "\n"
            + self._tr(
                "Enter the erosion rate in nm/s.\nLeave 0 to use sputter time (s) instead of depth (nm)."
            ),
            self._depth_sputter_rate_nm_per_s,
            0.0,
            1000.0,
            4,
        )
        if not accepted:
            return
        self._depth_sputter_rate_nm_per_s = float(rate)
        # Every overlaid curve must move to the same physical axis together.
        requests = list(self._depth_curve_requests)
        if requests:
            overlay_mode = self._depth_overlay_mode
            self._depth_panel.clear_spectrum()
            self._depth_curve_requests = []
            try:
                self._depth_overlay_mode = True
                for request in requests:
                    self._plot_depth_curve_for_peak(**request)
            finally:
                self._depth_overlay_mode = overlay_mode
        self._status_bar.showMessage(
            self._tr("Sputter Rate (nm/s)") + f": {rate}"
            if rate > 0
            else self._tr("Depth axis reset to sputter time / cycle")
        )

    def _on_set_dead_time(self) -> None:
        """Record a detector dead-time parameter without changing intensities."""
        from qtpy.QtWidgets import QInputDialog

        dt, accepted = QInputDialog.getDouble(
            self,
            self._tr("Dead Time Parameter (record only)..."),
            self._tr("Dead Time (ns)")
            + "\n"
            + self._tr(
                "Record the detector dead time in ns.\n"
                "This parameter is saved only; no intensity correction is applied."
            ),
            self._dead_time_ns,
            0.0,
            500.0,
            2,
        )
        if not accepted:
            return
        self._dead_time_ns = float(dt)
        self._status_bar.showMessage(
            self._tr("Dead time recorded: {value} ns; no intensity correction applied.").format(value=dt)
        )

    def _generate_depth_for_selected(self) -> None:
        peak = self._selected_peak()
        dataset = self._controller.dataset
        if peak is None or not self._is_raw_depth_dataset(dataset):
            reason = self._raw_event_unavailable_reason(dataset)
            if reason:
                self._status_bar.showMessage(reason)
            return
        from tof_sims_studio.core.peaklist import peak_window_from_mapping

        try:
            mass = float(peak["mass"])
            window = peak_window_from_mapping(peak) or (mass - 0.4, mass + 0.4)
            key = (*self._depth_request_context(), *window)
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            self._on_error(str(exc))
            return
        had_depth_worker = self._depth_worker is not None
        self._retire_window_worker("_depth_worker")
        if self._depth_summary_cache is not None and key == self._depth_cache_key:
            if had_depth_worker:
                self._finish_task_progress()
            self._plot_depth_curve_for_peak(peak, request_key=key)
            return
        self._status_bar.showMessage(self._tr("Streaming depth profile..."))
        from tof_sims_studio.workers.depth_worker import DepthProfileWorker

        raw_path = dataset.metadata.source_path
        generation = self._dataset_generation
        worker = DepthProfileWorker(
            raw_path, parent=self, windows=[("selected", *window)],
            calibration=self._display_mass_calibration,
        )
        self._depth_worker = worker
        worker.result_ready.connect(
            lambda summary, w=worker, k=key, p=deepcopy(peak): self._on_depth_summary_ready_for_request(
                w, k, p, summary
            )
        )
        worker.error_occurred.connect(
            lambda message, w=worker, g=generation: self._on_aux_worker_error(
                w, g, message
            )
        )
        worker.finished.connect(self._on_window_worker_finished)
        self._depth_worker.progress_update.connect(
            lambda message, w=worker, g=generation: self._on_aux_worker_progress(
                w, g, message
            )
        )
        # Real per-cycle percent on the status-bar progress bar (was text-only).
        worker.progress_percent.connect(
            lambda percent, w=worker, g=generation: self._on_streaming_percent(w, g, percent)
        )
        self._task_progress.setRange(0, 100)
        self._task_progress.setValue(0)
        self._task_progress.show()
        self._cancel_task_button.show()
        self._depth_worker.start()

    def _on_streaming_percent(self, worker, generation: int, percent: int) -> None:
        """Update the status-bar progress bar for a streaming worker."""
        if generation != self._dataset_generation:
            return
        if worker in (
            self._depth_worker,
            self._ion_volume_worker,
            self._cross_section_worker,
        ):
            self._task_progress.setValue(max(0, min(100, percent)))

    def _depth_request_context(self) -> tuple:
        dataset = self._controller.dataset
        return (
            self._dataset_generation,
            str(dataset.metadata.source_path) if dataset is not None else "",
            json.dumps(self._display_mass_calibration, sort_keys=True, default=str),
        )

    def _on_depth_summary_ready_for_request(self, worker, key: tuple, peak: dict, summary) -> None:
        if worker is not self._depth_worker or key[:3] != self._depth_request_context():
            return
        self._finish_task_progress()
        self._depth_summary_cache = summary
        self._depth_cache_key = key
        for warning in getattr(summary, "warnings", ()):
            self._properties_panel.log(f"{self._tr('Warning')}: {warning}")
        evidence = getattr(worker, "integration_evidence", None)
        if evidence:
            integration = evidence["integration"]
            counts = np.asarray(summary.counts_by_cycle["selected"])
            self._publish_operation(OperationRecord.create(
                operation_key="depth_profile",
                title="Depth profile",
                status="warning" if evidence.get("warnings") else "success",
                summary=str(peak.get("ion_label") or peak.get("formula") or peak["mass"]),
                parameters={
                    "Mass interval": integration["display_windows"]["selected"],
                    "Source mass axis": integration["source_windows"]["selected"],
                    "Calibration": integration["calibration"],
                },
                results={"Counts": int(counts.sum()), "Cycles": int(counts.size)},
                evidence_columns=("Cycle (zero-based)", "Counts"),
                evidence_rows=list(zip(evidence["cycle_indices"], counts.tolist())),
                notes=evidence.get("warnings", ()),
                provenance={"Source": key[1], "Evidence": evidence},
            ))
        self._plot_depth_curve_for_peak(peak, summary=summary, request_key=key)

    def _plot_depth_curve_for_peak(self, peak: dict, *, summary=None, request_key=None) -> None:
        summary = summary if summary is not None else self._depth_summary_cache
        if summary is None or self._depth_panel is None:
            return
        request_key = request_key or self._depth_request_context()
        mass = float(peak.get("mass", 0.0))
        label = str(peak.get("ion_label") or peak.get("formula") or f"m/z {mass:.3f}")
        from tof_sims_studio.core.peaklist import peak_window_from_mapping

        peak_window = peak_window_from_mapping(peak)
        # Plot unmodified event counts. Log-axis handling belongs to the panel;
        # adding pseudocounts here changes both exported data and interfaces.
        curve = np.asarray(summary.counts_by_cycle["selected"], dtype=float)
        cycles = np.arange(curve.size)
        # Convert to a physical axis when the header provides sputter timing.
        from tof_sims_studio.core.analysis.depth_axis import (
            cycle_to_sputter_time,
            detect_interfaces,
            sputter_time_to_depth,
        )

        sputter_interval = float(getattr(summary, "sputter_interval_s", 0.0) or 0.0)
        rate = getattr(self, "_depth_sputter_rate_nm_per_s", 0.0)
        if rate > 0 and sputter_interval > 0:
            x_axis = sputter_time_to_depth(
                cycle_to_sputter_time(curve.size, sputter_interval), rate
            )
            x_label = "Depth (nm)"
        elif sputter_interval > 0:
            x_axis = cycle_to_sputter_time(curve.size, sputter_interval)
            x_label = "Sputter time (s)"
        else:
            x_axis = cycles.astype(float)
            x_label = "Sputter cycle"
        self._depth_panel.set_axis_labels(x_label, "Intensity (counts)")
        # Mark heuristic interface candidates; they are not confirmed layers.
        interfaces = detect_interfaces(curve, depth_axis=x_axis)
        segmentation = getattr(summary, "segmentation", {}) or {}
        title_parts: list[str | Literal] = ["Depth profile", Literal(f": {label}")]
        if segmentation.get("status") == "estimated":
            title_parts += [Literal(" - "), "Estimated cycle segmentation"]
            self._status_bar.showMessage(
                self._tr("Cycle boundaries are estimated, not measured.")
            )
        self._depth_panel.set_log_scale(True)
        overlaying = (
            self._depth_overlay_mode
            and self._depth_panel._current_mass_axis is not None
            and bool(self._depth_curve_requests)
            and self._depth_curve_requests[-1]["request_key"][:3] == request_key[:3]
        )
        request = {"peak": deepcopy(peak), "summary": summary,
                   "request_key": request_key or self._depth_request_context()}
        entry: dict[str, object] = {
            "label": label,
            "mass": float(peak.get("mass", 0.0)),
            "roi": "Full",
        }
        if peak_window is not None:
            entry["lo"] = float(peak_window[0])
            entry["hi"] = float(peak_window[1])
        if overlaying:
            # Overlay this ion's curve on the existing depth plot.
            _depth_colors = ["#e74c3c", "#2ecc71", "#f39c12", "#9b59b6", "#1abc9c"]
            color = _depth_colors[len(self._depth_panel._overlay_lines) % len(_depth_colors)]
            entry["color"] = color
            self._depth_panel.overlay_spectrum(x_axis, curve, color=color, label=None)
            self._label_depth_curve_end(label, color)
            self._depth_curve_entries.append(entry)
            self._depth_curve_requests.append(request)
        else:
            entry["color"] = "#0b76b7"
            self._depth_panel.plot_spectrum(x_axis, curve, title=title_parts)
            self._label_depth_curve_end(label, "#0b76b7")
            self._depth_curve_entries = [entry]
            self._depth_curve_requests = [request]
        self._rebuild_depth_curve_table()
        # Mark interface candidates with vertical lines.
        if interfaces.cycle_indices.size > 0 and hasattr(self._depth_panel, "ax"):
            for depth_val in interfaces.depth_values:
                self._depth_panel.ax.axvline(
                    depth_val, color="red", linestyle="--", alpha=0.6, linewidth=0.8
                )
            candidate_message = (
                f"{self._tr('Interface candidates at')}: "
                f"{', '.join(f'{d:.1f}' for d in interfaces.depth_values)} {x_label.split('(')[-1].rstrip(')') if '(' in x_label else x_label}"
            )
            self._properties_panel.log(candidate_message)
            self._status_bar.showMessage(candidate_message)
        self._show_main_view("profiles")
        self._properties_panel.log(f"{self._tr('Depth curve')}: {label}")

    def _generate_3d_for_selected(self) -> None:
        peak = self._selected_peak()
        dataset = self._controller.dataset
        if peak is None or not self._is_raw_depth_dataset(dataset):
            self._status_bar.showMessage(
                self._raw_event_unavailable_reason(dataset)
                or self._tr("3D requires a depth-profile dataset.")
            )
            return
        from tof_sims_studio.core.peaklist import peak_window_from_mapping

        mass, tolerance = self._peak_integration_mass_tolerance(peak)
        label = str(peak.get("ion_label") or peak.get("formula") or f"m/z {mass:.3f}")
        self._start_ion_volume(
            mass, label, mode="3d", tolerance=tolerance,
            display_bounds=peak_window_from_mapping(peak),
        )

    def _build_volume_viewer_tab(self) -> QWidget:
        return build_volume_controls_panel(self)

    def _ensure_napari_canvas(self) -> NapariCanvas:
        if self._napari_canvas is not None:
            return self._napari_canvas
        if self._napari_unavailable_reason is not None:
            raise RuntimeError(self._napari_unavailable_reason)
        from tof_sims_studio.ui.napari_canvas import NapariCanvas

        # One shared canvas; the active CanvasHostView reparents it in on view
        # switch. Created parented + hidden so it never flashes as its own window.
        try:
            self._napari_canvas = NapariCanvas(self)
        except Exception as exc:
            self._napari_unavailable_reason = str(exc) or type(exc).__name__
            raise
        self._napari_canvas.pixel_clicked.connect(self._on_pixel_clicked)
        # Keep the TOF-DR-style Cts/Max/Scale info strip in sync with the
        # active layer (selection changes, insert/remove, data updates).
        selection = self._napari_canvas.viewer.layers.selection.events
        selection.active.connect(self._on_active_layer_changed)
        layers = self._napari_canvas.viewer.layers.events
        layers.inserted.connect(self._on_active_layer_changed)
        layers.removed.connect(self._on_active_layer_changed)
        self._napari_canvas.hide()
        return self._napari_canvas

    def _on_active_layer_changed(self, _event=None) -> None:
        self._update_image_layer_info()

    def _update_image_layer_info(self) -> None:
        """TOF-DR-style per-image Cts/Max/Scale caption for the active layer."""
        host = getattr(self, "_images_view", None)
        canvas = getattr(self, "_napari_canvas", None)
        if host is None:
            return
        layer = None
        if canvas is not None:
            layer = getattr(canvas.viewer.layers.selection, "active", None)
        data = getattr(layer, "data", None)
        if layer is None or data is None or not hasattr(data, "shape"):
            host.set_info("")
            return
        arr = np.asarray(data)
        total = float(np.nansum(arr)) if arr.size else 0.0
        maximum = float(np.nanmax(arr)) if arr.size else 0.0
        shape_text = "×".join(str(int(n)) for n in arr.shape[-2:])
        scale_text = ""
        try:
            pixel_size = float(tuple(layer.scale)[-1])
            from tof_sims_studio.ui.napari_canvas import NapariCanvas

            unit = NapariCanvas._display_unit(
                tuple(getattr(layer, "units", ("px", "px")))[-1]
            )
            if pixel_size and pixel_size != 1.0:
                scale_text = f" · Scale: {pixel_size:.3g} {unit}/px"
        except (TypeError, ValueError, IndexError):
            pass
        host.set_info(
            f"{layer.name} — Cts: {total:,.0f} · Max: {maximum:,.0f} · "
            f"{shape_text} px{scale_text}"
        )

    def _build_menus(self) -> None:
        build_menus(self)

    def _about_text(self) -> str:
        return about_text()

    def _show_interaction_help(self) -> None:
        show_interaction_help(self, self._current_view_key(), self._language)

    def _show_header_info(self) -> None:
        """Show the RAW header parameters in categorized tables."""
        dataset = self._controller.dataset
        if dataset is None or not dataset.metadata.source_path:
            self._status_bar.showMessage(self._tr("Load a RAW file first."))
            return
        from pathlib import Path

        from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
        from tof_sims_studio.ui.header_info_dialog import HeaderInfoDialog

        raw_path = Path(dataset.metadata.source_path)
        if not raw_path.exists():
            self._status_bar.showMessage(self._tr("File not found"))
            return
        fields = PhiRawReader().read_header(raw_path)
        dialog = HeaderInfoDialog(fields, raw_path.name, self)
        dialog.exec()

    def _show_about_dialog(self) -> None:
        show_about_dialog(self, self._language)

    def _set_status_chip(self, label: QLabel, text: str, state: str = "active") -> None:
        label.setProperty("sourceText", text)
        label.setText(self._tr(text))
        label.setProperty("state", state)
        label.style().unpolish(label)
        label.style().polish(label)

    # --- File operations ---

    def _open_file_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            self._tr("Open TOF-SIMS Data File"),
            "",
            self._tr("TOF-SIMS Data (*.raw *.imzML *.h5 *.hdf5 *.npz);;RAW Files (*.raw);;imzML Files (*.imzML);;3D Volumes (*.h5 *.hdf5 *.npz);;All Files (*)"),
        )
        if path:
            self._open_data_path(Path(path))

    def _open_data_path(self, path: Path) -> None:
        """Route a user-selected data file (dialog, drag-drop, recent) to the
        correct loader: 3D volume containers vs. spectrum datasets."""
        if self._run_busy_in_progress:
            self._status_bar.showMessage(
                self._tr("Another operation is still running. Wait for it to finish.")
            )
            return
        if not path.exists():
            QMessageBox.warning(
                self,
                self._tr("File not found"),
                self._tr("The file no longer exists:\n{path}").format(path=path),
            )
            return
        if self._is_volume_path(path):
            self._load_volume_source(path)
        else:
            self._start_loading_file(path)

    # --- Drag-and-drop file opening ---

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        """Accept file drops that look like supported data files."""
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and url.toLocalFile().lower().endswith(
                    (".raw", ".imzml", ".h5", ".hdf5", ".npz")
                ):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802
        """Open the first supported dropped file."""
        for url in event.mimeData().urls():
            if url.isLocalFile():
                path = Path(url.toLocalFile())
                if path.suffix.lower() in (".raw", ".imzml", ".h5", ".hdf5", ".npz"):
                    self._open_data_path(path)
                    event.acceptProposedAction()
                    return
        event.ignore()

    def _open_volume_file_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            self._tr("Open 3D Volume"),
            "",
            self._tr("3D Volumes (*.h5 *.hdf5 *.npz);;All Files (*)"),
        )
        if path:
            self._load_volume_source(Path(path))

    def _open_volume_folder_dialog(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self,
            self._tr("Open NPZ Volume Folder"),
            "",
        )
        if path:
            self._load_volume_source(Path(path))

    def _set_project_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, self._tr("Select Project Folder"), "")
        if path:
            self._project_explorer.set_root_path(Path(path))
            self._operation_journal = self._load_operation_journal()
            self._recover_interrupted_operations()
            self._properties_panel.replace_operations(self._operation_journal.records)
            self._set_files_panel_visible(True)
            self._sidebar_tabs.setCurrentWidget(self._project_explorer)

    def _on_file_selected(self, path: Path) -> None:
        path = Path(path)
        if getattr(self, "_active_path", None) == path:
            # Re-selecting the already-active file (e.g. from the file list) must
            # not reload it — that would loop with add_file's selection signal.
            self._remember_open_file(path)
            return
        self._remember_open_file(path)
        if self._is_volume_path(path):
            self._load_volume_source(path)
            return
        self._start_loading_file(path)

    def _start_loading_file(self, path: Path) -> None:
        """Enter a locked loading state before replacing the active document."""
        if not self._loading_in_progress:
            self._loading_previous_path = self._active_path
        self._active_path = Path(path)
        self._loading_in_progress = True
        self._loading_failed_path = str(path)
        # Recording happens on success, not here: a file that fails to open is
        # not a useful shortcut, and an unopenable entry would persist forever.
        self._update_window_title()
        self._task_progress.setRange(0, 100)
        self._task_progress.setValue(0)
        self._task_progress.show()
        self._cancel_task_button.show()
        self._view_stack.setEnabled(False)
        self._set_status_chip(self._mode_status, "LOADING", state="warning")
        self._update_action_states()
        self._controller.load_file(Path(path))

    def _remember_open_file(self, path: Path) -> None:
        """Remember *path* without overriding the user's sidebar preference."""
        if getattr(self, "_files_panel_action", None) is not None:
            if self._files_panel_action.isChecked():
                self._sidebar_tabs.setCurrentWidget(self._file_list)
        signals_blocked = self._file_list.blockSignals(True)
        try:
            self._file_list.add_file(path)
        finally:
            self._file_list.blockSignals(signals_blocked)

    def _set_files_panel_visible(self, visible: bool) -> None:
        """Show/hide the open-file panel while preserving useful splitter sizes."""
        files_action = getattr(self, "_files_panel_action", None)
        if files_action is not None and files_action.isChecked() != visible:
            blocked = files_action.blockSignals(True)
            try:
                files_action.setChecked(visible)
            finally:
                files_action.blockSignals(blocked)
        if visible and not self._props_dock.isHidden():
            self._props_dock.hide()
        self._sidebar_tabs.setVisible(visible)
        self._file_list.setVisible(visible)
        splitter = getattr(self, "_workbench_splitter", None)
        if splitter is None:
            return
        if not visible:
            splitter.setSizes([1, 0])
            return
        total_width = max(splitter.width(), sum(splitter.sizes()), 1000)
        panel_width = min(220, max(150, total_width // 6))
        splitter.setSizes([max(1, total_width - panel_width), panel_width])

    @staticmethod
    def _is_volume_path(path: Path) -> bool:
        suffix = path.suffix.lower()
        if suffix in {".h5", ".hdf5", ".npz"}:
            return True
        return path.is_dir() and any(path.glob("*.npz"))

    def _load_volume_source(self, path: Path) -> None:
        from tof_sims_studio.core.volume import open_volume_data_source

        try:
            source = open_volume_data_source(path)
        except Exception as exc:
            message = f"{self._tr('3D volume open failed')}: {exc}"
            self._properties_panel.log(message)
            self._status_bar.showMessage(message)
            self._publish_failure(
                operation_key="volume_source_open",
                title="3D Volume Source",
                message=str(exc),
                parameters={"Source": str(path)},
            )
            return

        replacing_event_worker = self._depth_worker is not None or self._ion_volume_worker is not None
        self._invalidate_depth_curves()
        self._retire_window_worker("_ion_volume_worker")
        self._ion_volume_cache = None
        if replacing_event_worker:
            self._finish_task_progress()
        self._volume_source = source
        self._active_path = Path(path)
        self._update_window_title()
        self._current_volume_data = None
        self._current_volume_context = None
        self._update_volume_projections()
        self._volume_peak_list.clear()
        for peak in source.peaks:
            mass_text = f"m/z {peak.mass:.4f}" if peak.mass is not None else "m/z n/a"
            item = QListWidgetItem(f"{peak.label}    {mass_text}")
            item.setData(Qt.UserRole, peak.key)
            self._volume_peak_list.addItem(item)

        if self._volume_peak_list.count():
            self._volume_peak_list.setCurrentRow(0)
        source_name = path.name if path.name else str(path)
        status = (
            f"3D volume source loaded: {source_name} | "
            f"{len(source.peaks)} peaks | {source.ion_mode}"
        )
        self._volume_status.setText(status)
        self._properties_panel.log(status)
        self._show_main_view("volume")
        self._status_bar.showMessage(status)
        evidence_columns, evidence_rows, evidence_notes = self._volume_source_evidence(
            source
        )
        issues = self._volume_source_issues(source)
        self._publish_ui_record(
            operation_key="volume_source_open",
            title="3D Volume Source",
            status="warning" if issues else "success",
            summary=f"Loaded {len(source.peaks)} 3D peak channel(s) from {source_name}.",
            parameters={"Source": str(path)},
            results={
                "Peak channels": len(source.peaks),
                "Ion mode": source.ion_mode,
                "Skipped files": len(getattr(source, "skipped_files", ()) or ()),
            },
            evidence_columns=evidence_columns,
            evidence_rows=evidence_rows,
            notes=evidence_notes,
            provenance={"Reader": type(source).__name__},
            issues=issues,
        )
        self._update_volume_button_states()

    def _open_volume_compare_file_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            self._tr("Open B 3D Volume"),
            "",
            self._tr("3D Volumes (*.h5 *.hdf5 *.npz);;All Files (*)"),
        )
        if path:
            self._load_volume_compare_source(Path(path))

    def _open_volume_compare_folder_dialog(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self,
            self._tr("Open B NPZ Volume Folder"),
            "",
        )
        if path:
            self._load_volume_compare_source(Path(path))

    def _load_volume_compare_source(self, path: Path) -> None:
        from tof_sims_studio.core.volume import open_volume_data_source

        try:
            source = open_volume_data_source(path)
        except Exception as exc:
            message = f"{self._tr('B 3D volume open failed')}: {exc}"
            self._properties_panel.log(message)
            self._status_bar.showMessage(message)
            self._publish_failure(
                operation_key="volume_compare_source_open",
                title="3D Compare Source",
                message=str(exc),
                parameters={"Source": str(path), "Role": "B"},
            )
            return

        self._volume_compare_source = source
        self._volume_compare_peak_combo.clear()
        for peak in source.peaks:
            mass_text = f"{peak.mass:.4f} amu" if peak.mass is not None else "mass n/a"
            self._volume_compare_peak_combo.addItem(f"{peak.label}    {mass_text}", peak.key)
        status = f"B 3D volume source loaded: {path.name} | {len(source.peaks)} peaks"
        self._volume_status.setText(status)
        self._properties_panel.log(status)
        self._status_bar.showMessage(status)
        evidence_columns, evidence_rows, evidence_notes = self._volume_source_evidence(
            source
        )
        issues = self._volume_source_issues(source)
        self._publish_ui_record(
            operation_key="volume_compare_source_open",
            title="3D Compare Source",
            status="warning" if issues else "success",
            summary=f"Loaded {len(source.peaks)} B-side 3D peak channel(s) from {path.name}.",
            parameters={"Source": str(path), "Role": "B"},
            results={
                "Peak channels": len(source.peaks),
                "Ion mode": source.ion_mode,
                "Skipped files": len(getattr(source, "skipped_files", ()) or ()),
            },
            evidence_columns=evidence_columns,
            evidence_rows=evidence_rows,
            notes=evidence_notes,
            provenance={"Reader": type(source).__name__},
            issues=issues,
        )
        self._update_volume_button_states()

    def _on_export_iso_mesh(self) -> None:
        """Extract the current 3D volume's iso-surface as a triangle mesh and save
        it as PLY (the open equivalent of an official TOF-DR .3DM model)."""
        data = getattr(self, "_current_volume_data", None)
        if data is None:
            message = self._tr("Load a 3D volume first.")
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_mesh_export",
                title="Iso-Surface Mesh Export",
                status="warning",
                summary="No rendered 3D volume is available for mesh export.",
                results={"Required state": "Rendered 3D volume"},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_not_rendered",
                        message="Load a 3D volume first.",
                    ),
                ),
            )
            return
        source_context = dict(self._current_volume_context or {})
        from tof_sims_studio.core.volume import (
            default_iso_threshold,
            iso_surface_mesh,
            write_mesh_ply,
        )

        path, _ = QFileDialog.getSaveFileName(
            self,
            self._tr("Export iso-surface mesh"),
            "iso_surface.ply",
            "PLY mesh (*.ply)",
        )
        if not path:
            return

        def _extract():
            threshold = default_iso_threshold(data)
            vmin, vmax = float(np.min(data)), float(np.max(data))
            if not (vmin < threshold < vmax):  # degenerate -> fall back to mid-range
                threshold = vmin + 0.5 * (vmax - vmin)
            verts, faces = iso_surface_mesh(data, threshold)
            write_mesh_ply(verts, faces, path)
            return len(verts), len(faces), threshold

        result = self._run_busy(
            self._tr("Extracting iso-surface mesh..."),
            _extract,
            error_title="Export Iso-Surface Mesh",
            fail_message="Mesh export failed",
            operation_key="volume_mesh_export",
            failure_parameters={"Output path": str(path)},
            failure_source_context=source_context,
        )
        if result is None:
            return
        n_verts, n_faces, threshold = result
        message = self._tr("Mesh exported: {v} vertices, {f} faces").format(
            v=n_verts, f=n_faces
        )
        self._status_bar.showMessage(message)
        self._properties_panel.log(message)
        self._publish_ui_record(
            operation_key="volume_mesh_export",
            title="Iso-Surface Mesh Export",
            status="success",
            summary=f"Exported iso-surface mesh to {Path(path).name}.",
            parameters={
                "Output path": str(path),
                "Iso threshold": float(threshold),
            },
            results={
                "Vertices": int(n_verts),
                "Faces": int(n_faces),
                "Format": "PLY",
            },
            provenance={
                "Source": "Current rendered 3D volume",
                "Algorithm": "Iso-surface extraction",
            },
            source_context=source_context,
        )

    def _volume_render_kwargs(self, data) -> dict:
        """Rendering kwargs for add_volume from the viewer's mode + opacity controls."""
        opacity = float(self._volume_opacity.value())
        if self._volume_render_combo.currentData() == "iso":
            from tof_sims_studio.core.volume import dual_threshold_iso_model

            lower = (
                float(self._volume_iso_lower.value())
                if hasattr(self, "_volume_iso_lower")
                else 20.0
            )
            _model, threshold, _ceiling = dual_threshold_iso_model(
                data, lower, 100.0
            )
            return {
                "rendering": "iso",
                "opacity": opacity,
                "iso_threshold": threshold,
            }
        return {"rendering": "attenuated_mip", "opacity": opacity}

    def _update_volume_projections(self, data=None, label: str = "") -> None:
        """Push the current volume into the orthogonal projection panel."""
        panel = getattr(self, "_volume_projection_panel", None)
        if panel is None:
            return
        panel.set_volume(data, label=label, tr=self._tr)

    def _make_iso_model(self) -> None:
        """TOF-DR "Make Model": frame the object with dual thresholds and render
        the iso-surface model of the current 3D volume."""
        data = getattr(self, "_current_volume_data", None)
        if data is None or np.asarray(data).size == 0:
            message = self._tr("Load a 3D volume first.")
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_make_model",
                title="Iso-Surface Model",
                status="warning",
                summary="No rendered 3D volume is available for modelling.",
                results={"Required state": "Rendered 3D volume"},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_not_rendered",
                        message="Load a 3D volume first.",
                    ),
                ),
            )
            return
        lower = float(self._volume_iso_lower.value())
        upper = float(self._volume_iso_upper.value())
        from tof_sims_studio.core.volume import dual_threshold_iso_model

        try:
            model, threshold, ceiling = dual_threshold_iso_model(data, lower, upper)
        except ValueError:
            message = self._tr("Lower threshold must be below the upper threshold.")
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_make_model",
                title="Iso-Surface Model",
                status="warning",
                summary="Invalid dual thresholds for the iso-surface model.",
                parameters={
                    "Lower threshold (%)": lower,
                    "Upper threshold (%)": upper,
                },
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_threshold_order",
                        message="Lower threshold must be below the upper threshold.",
                    ),
                ),
            )
            return

        label = self._current_volume_label()
        try:
            canvas = self._ensure_napari_canvas()
            self._clear_viewer_layers_safely()
            canvas.add_volume(
                model,
                name=f"{label} model",
                contrast_limits=(float(np.min(model)), ceiling),
                rendering="iso",
                opacity=float(self._volume_opacity.value()),
                iso_threshold=threshold,
            )
        except Exception as exc:
            message = f"{self._tr('Iso-surface model failed')}: {exc}"
            self._properties_panel.log(message)
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_failure(
                operation_key="volume_make_model",
                title="Iso-Surface Model",
                message=str(exc),
                parameters={
                    "Lower threshold (%)": lower,
                    "Upper threshold (%)": upper,
                },
            )
            return
        self._update_volume_projections(model, label=label)
        voxel_count = int(np.count_nonzero(np.asarray(data) >= threshold))
        message = self._tr("Iso-surface model built: {label}").format(label=label)
        self._volume_status.setText(message)
        self._properties_panel.log(message)
        self._status_bar.showMessage(message)
        self._publish_ui_record(
            operation_key="volume_make_model",
            title="Iso-Surface Model",
            status="success",
            summary=f"Built iso-surface model for {label}.",
            parameters={
                "Lower threshold (%)": lower,
                "Upper threshold (%)": upper,
                "Opacity": float(self._volume_opacity.value()),
            },
            results={
                "Iso threshold": float(threshold),
                "Upper ceiling": float(ceiling),
                "Voxels above threshold": voxel_count,
            },
            provenance={
                "Source": "Current rendered 3D volume",
                "Algorithm": "Dual-threshold iso-surface",
            },
        )

    def _current_volume_label(self) -> str:
        item = (
            self._volume_peak_list.currentItem()
            if hasattr(self, "_volume_peak_list")
            else None
        )
        if item is not None:
            return str(item.text()).split("    ")[0]
        return self._tr("Volume")

    def _load_selected_volume(self) -> None:
        if self._volume_source is None:
            message = self._tr("No 3D volume source loaded.")
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_channel_load",
                title="3D Volume Channel",
                status="warning",
                summary="No 3D volume source is loaded.",
                results={"Required state": "3D volume source"},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_source_missing",
                        message="No 3D volume source loaded.",
                    ),
                ),
            )
            return

        item = self._volume_peak_list.currentItem()
        if item is None and self._volume_peak_list.count():
            self._volume_peak_list.setCurrentRow(0)
            item = self._volume_peak_list.currentItem()
        if item is None:
            message = self._tr("No 3D peak channel selected.")
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_channel_load",
                title="3D Volume Channel",
                status="warning",
                summary="No 3D peak channel is selected.",
                results={"Available channels": self._volume_peak_list.count()},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_channel_missing",
                        message="No 3D peak channel selected.",
                    ),
                ),
            )
            return

        key = str(item.data(Qt.UserRole) or item.text())
        peak = self._volume_source.peak_by_label(key)
        label = peak.label if peak is not None else key
        try:
            display = self._prepared_volume_display(self._volume_source, key)
            canvas = self._ensure_napari_canvas()
            self._clear_viewer_layers_safely()
            canvas.add_volume(
                display.data,
                name=label,
                contrast_limits=display.contrast_limits,
                **self._volume_render_kwargs(display.data),
            )
            self._current_volume_data = display.data
            self._current_volume_context = self._volume_operation_context(
                OperationRecord.create(operation_key="volume_channel_load", title="",
                                       status="success", summary="")
            )
            self._update_volume_projections(display.data, label=label)
        except Exception as exc:
            message = f"{self._tr('3D volume load failed')}: {exc}"
            self._properties_panel.log(message)
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_failure(
                operation_key="volume_channel_load",
                title="3D Volume Channel",
                message=str(exc),
                parameters={"Peak channel": label, "Source key": key},
            )
            return

        message = (
            f"3D volume loaded: {label} | "
            f"shape {display.data.shape[0]} x {display.data.shape[1]} x {display.data.shape[2]}"
        )
        self._volume_status.setText(message)
        self._properties_panel.log(message)
        self._show_main_view("volume")
        self._status_bar.showMessage(message)
        render_mode = str(self._volume_render_combo.currentData() or "")
        self._publish_ui_record(
            operation_key="volume_channel_load",
            title="3D Volume Channel",
            status="success",
            summary=f"Rendered 3D channel {label}.",
            parameters={
                "Peak channel": label,
                "Source key": key,
                "Crop fraction": self._volume_crop_fraction(),
                "Downsample": self._volume_downsample_factor(),
                "Log intensity": self._volume_log_check.isChecked(),
                "Rendering": render_mode,
                "Opacity": float(self._volume_opacity.value()),
            },
            results={
                "Shape": self._volume_shape_text(display.data.shape),
                "Contrast low": float(display.contrast_limits[0]),
                "Contrast high": float(display.contrast_limits[1]),
                "Peak mass": "" if peak is None or peak.mass is None else peak.mass,
            },
            evidence_columns=("Peak channel", "Mass (m/z)", "Shape", "Source file"),
            evidence_rows=(
                (
                    label,
                    "" if peak is None or peak.mass is None else f"{peak.mass:.6f}",
                    self._volume_shape_text(display.data.shape),
                    "" if peak is None else peak.source_file,
                ),
            ),
            provenance={
                "Reader": type(self._volume_source).__name__,
                "Viewer": "napari" if self._napari_canvas is not None else "lazy canvas",
            },
        )
        self._update_volume_button_states()

    def _plot_selected_volume_depth_profile(self) -> None:
        if self._volume_source is None:
            message = self._tr("No 3D volume source loaded.")
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_depth_profile",
                title="3D Depth Profile",
                status="warning",
                summary="No 3D volume source is loaded.",
                results={"Required state": "3D volume source"},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_source_missing",
                        message="No 3D volume source loaded.",
                    ),
                ),
            )
            return
        item = self._volume_peak_list.currentItem()
        if item is None and self._volume_peak_list.count():
            self._volume_peak_list.setCurrentRow(0)
            item = self._volume_peak_list.currentItem()
        if item is None:
            message = self._tr("No 3D peak channel selected.")
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_depth_profile",
                title="3D Depth Profile",
                status="warning",
                summary="No 3D peak channel is selected.",
                results={"Available channels": self._volume_peak_list.count()},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_channel_missing",
                        message="No 3D peak channel selected.",
                    ),
                ),
            )
            return
        key = str(item.data(Qt.UserRole) or item.text())
        peak = self._volume_source.peak_by_label(key)
        label = peak.label if peak is not None else key
        try:
            profile = self._volume_source.depth_profile(
                key,
                crop_fraction=self._volume_crop_fraction(),
            )
        except Exception as exc:
            message = f"{self._tr('Depth profile failed')}: {exc}"
            self._properties_panel.log(message)
            self._status_bar.showMessage(message)
            self._publish_failure(
                operation_key="volume_depth_profile",
                title="3D Depth Profile",
                message=str(exc),
                parameters={"Peak channel": label, "Source key": key},
            )
            return

        x_axis = np.arange(profile.size, dtype=float)
        y_axis = np.asarray(profile, dtype=float)
        positive = y_axis[y_axis > 0]
        floor = float(positive.min()) if positive.size else 1.0
        y_axis = np.clip(y_axis, floor, None)
        if self._depth_panel is None:
            return
        self._depth_panel.plot_spectrum(
            x_axis,
            y_axis,
            title=["Depth profile", Literal(f": {label}")],
            color="#0b6fa4",
        )
        self._depth_panel.set_axis_labels("Cycle / slice", "Intensity (counts)")
        self._depth_panel.set_log_scale(True)
        self._label_depth_curve_end(label, "#0b6fa4")
        self._depth_curve_entries = [
            {"label": label, "mass": None, "roi": "3D volume", "color": "#0b6fa4"}
        ]
        # Imported-volume curves are a separate source/axis from RAW requests.
        self._retire_window_worker("_depth_worker")
        self._depth_curve_requests = []
        self._rebuild_depth_curve_table()
        self._show_main_view("profiles")
        message = f"Depth profile plotted: {label}"
        self._properties_panel.log(message)
        self._status_bar.showMessage(message)
        raw_profile = np.asarray(profile, dtype=float)
        preview = tuple(
            (int(index), float(value))
            for index, value in enumerate(raw_profile[:64])
        )
        notes = ()
        if raw_profile.size > len(preview):
            notes = (f"Evidence table shows first {len(preview)} of {raw_profile.size} slices.",)
        self._publish_ui_record(
            operation_key="volume_depth_profile",
            title="3D Depth Profile",
            status="success",
            summary=f"Plotted depth profile for {label}.",
            parameters={
                "Peak channel": label,
                "Source key": key,
                "Crop fraction": self._volume_crop_fraction(),
                "Display Y scale": "log",
            },
            results={
                "Slices": int(raw_profile.size),
                "Total intensity": float(np.nansum(raw_profile)),
                "Maximum slice intensity": float(np.nanmax(raw_profile))
                if raw_profile.size
                else 0.0,
                "Positive floor": floor,
            },
            evidence_columns=("Slice", "Intensity"),
            evidence_rows=preview,
            notes=notes,
            provenance={"Reader": type(self._volume_source).__name__},
        )

    def _load_compare_volume_overlay(self) -> None:
        if self._volume_source is None or self._volume_compare_source is None:
            message = self._tr("Open both A and B 3D volume sources first.")
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_compare_overlay",
                title="3D A/B Overlay",
                status="warning",
                summary="Both A and B 3D volume sources are required for overlay.",
                results={
                    "A source loaded": self._volume_source is not None,
                    "B source loaded": self._volume_compare_source is not None,
                },
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_compare_source_missing",
                        message="Open both A and B 3D volume sources first.",
                    ),
                ),
            )
            return
        item = self._volume_peak_list.currentItem()
        if item is None and self._volume_peak_list.count():
            self._volume_peak_list.setCurrentRow(0)
            item = self._volume_peak_list.currentItem()
        b_key = self._volume_compare_peak_combo.currentData()
        if item is None or b_key is None:
            message = self._tr("Select A and B peak channels first.")
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_compare_overlay",
                title="3D A/B Overlay",
                status="warning",
                summary="A and B peak channels must both be selected.",
                results={
                    "A channels": self._volume_peak_list.count(),
                    "B channels": self._volume_compare_peak_combo.count(),
                },
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_compare_channel_missing",
                        message="Select A and B peak channels first.",
                    ),
                ),
            )
            return

        a_key = str(item.data(Qt.UserRole) or item.text())
        b_key = str(b_key)
        a_peak = self._volume_source.peak_by_label(a_key)
        b_peak = self._volume_compare_source.peak_by_label(b_key)
        a_label = a_peak.label if a_peak is not None else a_key
        b_label = b_peak.label if b_peak is not None else b_key
        try:
            a_display = self._prepared_volume_display(self._volume_source, a_key)
            b_display = self._prepared_volume_display(self._volume_compare_source, b_key)
            canvas = self._ensure_napari_canvas()
            self._clear_viewer_layers_safely()
            canvas.add_volume(
                a_display.data,
                name=f"A: {a_label}",
                colormap="magma",
                contrast_limits=a_display.contrast_limits,
                opacity=0.62,
            )
            canvas.add_volume(
                b_display.data,
                name=f"B: {b_label}",
                colormap="green",
                contrast_limits=b_display.contrast_limits,
                opacity=0.58,
            )
            self._current_volume_data = a_display.data
            self._current_volume_context = self._volume_operation_context(
                OperationRecord.create(operation_key="volume_compare_overlay", title="",
                                       status="success", summary="")
            )
            self._update_volume_projections(
                a_display.data, label=f"A: {a_label} / B: {b_label}"
            )
        except Exception as exc:
            message = f"{self._tr('A/B overlay failed')}: {exc}"
            self._properties_panel.log(message)
            self._status_bar.showMessage(message)
            self._publish_failure(
                operation_key="volume_compare_overlay",
                title="3D A/B Overlay",
                message=str(exc),
                parameters={"A channel": a_label, "B channel": b_label},
            )
            return

        message = f"A/B overlay loaded: {a_label} vs {b_label}"
        self._volume_status.setText(message)
        self._properties_panel.log(message)
        self._show_main_view("volume")
        self._status_bar.showMessage(message)
        self._publish_ui_record(
            operation_key="volume_compare_overlay",
            title="3D A/B Overlay",
            status="success",
            summary=f"Loaded A/B overlay: {a_label} vs {b_label}.",
            parameters={
                "A channel": a_label,
                "B channel": b_label,
                "Crop fraction": self._volume_crop_fraction(),
                "Downsample": self._volume_downsample_factor(),
                "Log intensity": self._volume_log_check.isChecked(),
            },
            results={
                "A shape": self._volume_shape_text(a_display.data.shape),
                "B shape": self._volume_shape_text(b_display.data.shape),
                "A colormap": "magma",
                "B colormap": "green",
            },
            evidence_columns=("Role", "Peak channel", "Mass (m/z)", "Shape", "Source file"),
            evidence_rows=(
                (
                    "A",
                    a_label,
                    "" if a_peak is None or a_peak.mass is None else f"{a_peak.mass:.6f}",
                    self._volume_shape_text(a_display.data.shape),
                    "" if a_peak is None else a_peak.source_file,
                ),
                (
                    "B",
                    b_label,
                    "" if b_peak is None or b_peak.mass is None else f"{b_peak.mass:.6f}",
                    self._volume_shape_text(b_display.data.shape),
                    "" if b_peak is None else b_peak.source_file,
                ),
            ),
            provenance={
                "A reader": type(self._volume_source).__name__,
                "B reader": type(self._volume_compare_source).__name__,
            },
        )
        self._update_volume_button_states()

    def _record_volume_turntable_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            self._tr("Record 3D Turntable"),
            "",
            self._tr("GIF (*.gif);;MP4 (*.mp4);;All Files (*)"),
        )
        if not path:
            return
        try:
            frames = self._ensure_napari_canvas().record_turntable(path)
        except Exception as exc:
            message = f"{self._tr('Turntable export failed')}: {exc}"
            self._properties_panel.log(message)
            self._status_bar.showMessage(message)
            self._publish_failure(
                operation_key="volume_turntable_export",
                title="3D Turntable Export",
                message=str(exc),
                parameters={"Output path": str(path)},
            )
            return
        message = f"{self._tr('Turntable exported')}: {path} ({frames} frames)"
        self._properties_panel.log(message)
        self._status_bar.showMessage(message)
        self._publish_ui_record(
            operation_key="volume_turntable_export",
            title="3D Turntable Export",
            status="success",
            summary=f"Exported 3D turntable animation to {Path(path).name}.",
            parameters={"Output path": str(path)},
            results={"Frames": int(frames), "Format": Path(path).suffix.lower()},
            provenance={"Viewer": "napari"},
        )

    def _prepared_volume_display(self, source, key: str):
        from tof_sims_studio.core.volume import preprocess_volume_for_display

        volume = source.get_volume(
            key,
            crop_fraction=self._volume_crop_fraction(),
        )
        return preprocess_volume_for_display(
            volume,
            downsample=self._volume_downsample_factor(),
            log_scale=self._volume_log_check.isChecked(),
        )

    def _save_volume_camera_preset(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            self._tr("Save 3D View Preset"),
            "",
            self._tr("JSON (*.json);;All Files (*)"),
        )
        if not path:
            return
        try:
            self._ensure_napari_canvas().save_camera_preset(path)
        except Exception as exc:
            self._log_viewer_unavailable(exc)
            self._publish_failure(
                operation_key="volume_view_preset_save",
                title="3D View Preset Save",
                message=str(exc),
                parameters={"Preset path": str(path)},
            )
            return
        self._properties_panel.log(f"{self._tr('Saved 3D view preset')}: {path}")
        self._publish_ui_record(
            operation_key="volume_view_preset_save",
            title="3D View Preset Save",
            status="success",
            summary=f"Saved 3D view preset to {Path(path).name}.",
            parameters={"Preset path": str(path)},
            results={"Format": "JSON"},
            provenance={"Viewer": "napari camera state"},
        )

    def _load_volume_camera_preset(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            self._tr("Load 3D View Preset"),
            "",
            self._tr("JSON (*.json);;All Files (*)"),
        )
        if not path:
            return
        try:
            self._ensure_napari_canvas().load_camera_preset(path)
        except Exception as exc:
            self._log_viewer_unavailable(exc)
            self._publish_failure(
                operation_key="volume_view_preset_load",
                title="3D View Preset Load",
                message=str(exc),
                parameters={"Preset path": str(path)},
            )
            return
        self._properties_panel.log(f"{self._tr('Loaded 3D view preset')}: {path}")
        self._publish_ui_record(
            operation_key="volume_view_preset_load",
            title="3D View Preset Load",
            status="success",
            summary=f"Loaded 3D view preset from {Path(path).name}.",
            parameters={"Preset path": str(path)},
            results={"Format": "JSON"},
            provenance={"Viewer": "napari camera state"},
        )

    def _volume_downsample_factor(self) -> int:
        text = self._volume_downsample_combo.currentText().strip().lower().replace("x", "")
        try:
            return max(1, int(text))
        except ValueError:
            return 1

    def _volume_crop_fraction(self) -> float:
        text = self._volume_crop_combo.currentText().strip().replace("%", "")
        try:
            return max(0.01, min(1.0, float(text) / 100.0))
        except ValueError:
            return 1.0

    def _auto_analyze_dialog(self) -> None:
        raw_path = self._current_raw_path()
        if raw_path is None:
            selected_path, _ = QFileDialog.getOpenFileName(
                self,
                self._tr("Select RAW File for Auto Analysis"),
                "",
                self._tr("RAW Files (*.raw);;All Files (*)"),
            )
            if not selected_path:
                return
            raw_path = Path(selected_path)

        output_root = QFileDialog.getExistingDirectory(
            self,
            self._tr("Select Analysis Output Folder"),
            str(raw_path.parent),
        )
        if not output_root:
            return

        self._run_auto_analysis(raw_path, Path(output_root))

    def _current_raw_path(self) -> Path | None:
        dataset = self._controller.dataset
        source = getattr(getattr(dataset, "metadata", None), "source_path", "")
        path = Path(source) if source else self._active_path
        if path is None or path.suffix.lower() != ".raw" or not path.exists():
            return None
        return path

    def _auto_analyze_folder_dialog(self) -> None:
        input_root = QFileDialog.getExistingDirectory(
            self,
            self._tr("Select RAW Input Folder"),
            "",
        )
        if not input_root:
            return

        output_root = QFileDialog.getExistingDirectory(
            self,
            self._tr("Select Batch Output Folder"),
            "",
        )
        if not output_root:
            return

        self._run_batch_auto_analysis(Path(input_root), Path(output_root))

    def _run_auto_analysis(self, raw_path: Path, output_root: Path) -> None:
        if self._auto_analysis_worker and self._auto_analysis_worker.isRunning():
            self._properties_panel.log(self._tr("Auto analysis is already running"))
            return
        source_scope = (
            "Auto analysis reads the original RAW file. Current cropping, "
            "normalization and mass filtering are not included."
        )
        self._status_bar.showMessage(self._tr(source_scope))
        self._properties_panel.log(self._tr(source_scope))
        self._publish_ui_record(
            operation_key="auto_analysis_source",
            title="Auto analysis",
            status="info",
            summary=source_scope,
            parameters={"Source": str(raw_path), "Current preprocessing included": False},
            provenance={"Source": str(raw_path), "Input": "Original RAW event records"},
        )
        self._task_progress.setRange(0, 0)
        self._task_progress.show()
        self._cancel_task_button.show()
        self._set_status_chip(self._qc_status, "ANALYZING", state="warning")
        self._workflow_panel.mark_analysis_running(f"{raw_path.name} | single")
        self._auto_analysis_worker = AutoAnalysisWorker("single", raw_path, output_root, self)
        self._auto_analysis_worker.result_ready.connect(self._on_auto_analysis_result)
        self._auto_analysis_worker.error_occurred.connect(self._on_auto_analysis_error)
        self._auto_analysis_worker.finished.connect(self._on_window_worker_finished)
        self._auto_analysis_worker.start()
        self._update_action_states()

    def _run_batch_auto_analysis(self, input_root: Path, output_root: Path) -> None:
        if self._auto_analysis_worker and self._auto_analysis_worker.isRunning():
            self._properties_panel.log(self._tr("Auto analysis is already running"))
            return
        self._status_bar.showMessage(self._tr("Running batch auto analysis..."))
        self._task_progress.setRange(0, 0)
        self._task_progress.show()
        self._cancel_task_button.show()
        self._set_status_chip(self._qc_status, "BATCH", state="warning")
        self._workflow_panel.mark_analysis_running(f"{input_root.name} | batch")
        self._auto_analysis_worker = AutoAnalysisWorker("batch", input_root, output_root, self)
        self._auto_analysis_worker.result_ready.connect(self._on_auto_analysis_result)
        self._auto_analysis_worker.error_occurred.connect(self._on_auto_analysis_error)
        self._auto_analysis_worker.finished.connect(self._on_window_worker_finished)
        self._auto_analysis_worker.start()
        self._update_action_states()

    def _on_auto_analysis_result(self, mode: str, result) -> None:
        # Cancelling retires the worker but cannot stop it mid-run, so a retired
        # worker still emits its result. Without this guard the cancelled run is
        # logged as a completed analysis and its QC is loaded into the dashboard.
        if self.sender() is not self._auto_analysis_worker:
            return
        self._finish_task_progress()
        if mode == "single":
            report_path = result.package.root / result.package.report
            status = result.status.value
            self._properties_panel.log(f"{self._tr('Auto analysis')} {status}: {report_path}")
            self._status_bar.showMessage(f"{self._tr('Auto analysis')} {status}")
            # Surface the QC JSON the pipeline just wrote (annotation / intake /
            # reference) into the QC dashboard. Each file is optional and any
            # read error degrades to a "not available" section, never a crash.
            self._load_qc_dashboard(result.package.root)
            self._show_main_view("qc")
            # The whole point of the run was the report — offer to open it
            # instead of leaving a path string in the status bar.
            if status == "completed" and report_path.exists():
                answer = QMessageBox.question(
                    self,
                    self._tr("Analysis complete"),
                    self._tr(
                        "The report package was written.\n\n{path}\n\nOpen the report folder?"
                    ).format(path=result.package.root),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.Yes,
                )
                if answer == QMessageBox.Yes:
                    self._open_path_in_file_manager(result.package.root)
        else:
            status = result.status
            self._properties_panel.log(
                f"{self._tr('Batch auto analysis')} {status}: {result.report_path}"
            )
            self._status_bar.showMessage(f"{self._tr('Batch auto analysis')} {status}")
        self._set_status_chip(self._qc_status, str(status).upper(), state="active")
        self._workflow_panel.mark_analysis_complete(str(status))
        self._update_action_states()

    @staticmethod
    def _open_path_in_file_manager(path) -> None:
        """Open a folder/file in the OS file manager (Explorer on Windows)."""
        import subprocess
        import sys as _sys

        try:
            if _sys.platform == "win32":
                subprocess.Popen(["explorer", str(path)])  # noqa: S603, S607
            elif _sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])  # noqa: S603, S607
            else:
                subprocess.Popen(["xdg-open", str(path)])  # noqa: S603, S607
        except OSError:
            pass  # best-effort convenience; failure is not worth a dialog

    def _load_qc_dashboard(self, package_root) -> None:
        """Read qc/*.json from a result package and feed the QC dashboard.

        Missing or malformed JSON degrades gracefully to a "not available"
        section; the completion handler never raises on QC read errors.
        """
        import json

        qc_dir = package_root / "qc"
        report: dict[str, dict | None] = {"annotation": None, "intake": None, "reference": None}
        for key, filename in (
            ("annotation", "peak_annotation.json"),
            ("intake", "qc_summary.json"),
            ("reference", "reference_comparison.json"),
        ):
            path = qc_dir / filename
            try:
                if path.exists():
                    report[key] = json.loads(path.read_text(encoding="utf-8"))
            except Exception as exc:  # malformed JSON -> leave section as None
                self._properties_panel.log(
                    f"{self._tr('Warnings')}: QC {filename}: {exc}"
                )
        self._qc_dashboard.set_qc_report(report)

    def _on_auto_analysis_error(self, mode: str, message: str) -> None:
        # Same reason as _on_auto_analysis_result: a retired worker's late failure
        # must not overwrite the state of whatever the user started afterwards.
        if self.sender() is not self._auto_analysis_worker:
            return
        self._finish_task_progress()
        label = "Auto analysis failed" if mode == "single" else "Batch auto analysis failed"
        self._properties_panel.log(f"{self._tr(label)}: {message}")
        self._status_bar.showMessage(self._tr(label))
        self._set_status_chip(self._qc_status, "FAILED", state="danger")
        self._workflow_panel.mark_analysis_complete("failed")
        self._update_action_states()

    def _plugin_health_dialog(self) -> None:
        """Open the Platform dashboard view (repurposed from the old modal dialog).

        Switches to the ``platform`` view and probes plugin runtimes if the
        dashboard's plugin table is still in its placeholder state. Re-probing
        on every menu open is avoided so an already-loaded report is preserved.
        """
        self._show_main_view("platform")
        if self._platform_dashboard.plugin_table_is_empty():
            self._run_plugin_health_probe()

    def _run_plugin_health_probe(self) -> None:
        """Spin up ``PluginHealthWorker`` and route the result into the dashboard.

        Reuses the worker unchanged. Bound to the dashboard's
        ``refresh_requested`` signal and to the Tools menu action.
        """
        if self._plugin_health_worker and self._plugin_health_worker.isRunning():
            self._status_bar.showMessage(self._tr("Checking..."))
            self._platform_dashboard.set_status_message(self._tr("Checking..."))
            return
        self._status_bar.showMessage(self._tr("Checking..."))
        self._platform_dashboard.set_status_message(self._tr("Checking..."))
        self._plugin_health_worker = PluginHealthWorker(self)
        self._plugin_health_worker.result_ready.connect(self._show_plugin_health_report)
        self._plugin_health_worker.error_occurred.connect(self._on_plugin_health_error)
        self._plugin_health_worker.finished.connect(self._on_window_worker_finished)
        self._plugin_health_worker.start()

    def _show_plugin_health_report(self, report) -> None:
        self._platform_dashboard.set_plugin_report(report)
        self._platform_dashboard.set_status_message(self._tr("Plugin health check complete"))
        self._status_bar.showMessage(self._tr("Plugin health check complete"))
        available, total = self._platform_dashboard.plugin_summary()
        missing = max(total - available, 0)
        evidence_rows = tuple(
            (
                str(entry.get("plugin_id", "")),
                str(entry.get("package_name", "") or ""),
                "yes" if entry.get("available") else "no",
                str(entry.get("version", "") or ""),
                str(entry.get("adapter", "") or ""),
                ", ".join(str(item) for item in entry.get("capabilities", []) or ()),
                str(entry.get("message", "") or ""),
            )
            for entry in list(report)
        )
        self._publish_ui_record(
            operation_key="plugin_health_check",
            title="Plugin Health Check",
            status="info" if missing else "success",
            summary=f"Checked {total} optional plugin runtime(s); {available} available.",
            parameters={"Refresh mode": "live environment probe"},
            results={
                "Available plugins": available,
                "Missing plugins": missing,
                "Total plugins": total,
                "Enabled by default": 0,
            },
            evidence_columns=(
                "Plugin",
                "Package",
                "Available",
                "Version",
                "Adapter",
                "Capabilities",
                "Message",
            ),
            evidence_rows=evidence_rows,
            notes=(
                "Optional plugins remain disabled by default until representative data validation.",
            ),
            provenance={"Source": "PluginHealthWorker", "Cache": "bypassed"},
        )

    def _on_plugin_health_error(self, message: str) -> None:
        self._properties_panel.log(f"{self._tr('Plugin health check failed')}: {message}")
        self._status_bar.showMessage(self._tr("Plugin health check failed"))
        self._platform_dashboard.set_status_message(self._tr("Plugin health check failed"))
        self._publish_failure(
            operation_key="plugin_health_check",
            title="Plugin Health Check",
            message=message,
            parameters={"Refresh mode": "live environment probe"},
        )

    # --- Spectral tools: navigation / Mass Calculator / Isotopes / Compound ID ---

    def _on_calibration_dialog(self) -> None:
        """Open a spectrum-linked calibration workspace and preserve its evidence."""
        dialog = MassCalibrationDialog(
            mass_axis=self._spec_mass_axis,
            intensity=self._spec_intensity,
            annotated_peaks=self._annotated_peaks,
            language=self._language,
            dataset_label=self._active_dataset_label(),
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted or dialog.fit is None:
            return

        fit = dialog.fit
        from tof_sims_studio.pipeline.report_volume import compose_mass_calibration

        try:
            display_calibration = compose_mass_calibration(
                self._display_mass_calibration,
                {"status": "applied", "source": "manual", "model": "linear_sqrt_mass",
                 "sqrt_slope": fit.sqrt_slope, "sqrt_intercept": fit.sqrt_intercept},
            )
        except (TypeError, ValueError, OverflowError) as exc:
            self._on_error(str(exc))
            return
        pairs = dialog.reference_pairs()
        dataset_label = self._active_dataset_label()
        dataset = self._controller.dataset
        controller_has_axis = bool(dataset is not None and dataset.mass_axis is not None)
        axis_source = (
            "Dataset mass axis" if controller_has_axis else "Streamed display mass axis"
        )

        references = tuple(getattr(fit, "references", ()) or ())
        evidence_rows: list[tuple[object, ...]] = []
        if references:
            for reference in references:
                evidence_rows.append(
                    (
                        reference.formula,
                        f"{float(reference.observed_mass):.6f}",
                        f"{float(reference.exact_mass):.6f}",
                        f"{float(reference.calibrated_mass):.6f}",
                        f"{float(reference.residual_da) * 1.0e3:+.3f}",
                        f"{float(reference.residual_ppm):+.2f}",
                    )
                )
        else:
            from tof_sims_studio.core.annotation.calibration import apply_sqrt_mass_model
            from tof_sims_studio.core.annotation.formula import formula_mass

            for observed, formula in pairs:
                exact = float(formula_mass(formula))
                calibrated = float(
                    apply_sqrt_mass_model(
                        float(fit.sqrt_slope), float(fit.sqrt_intercept), observed
                    )
                )
                residual_da = exact - calibrated
                residual_ppm = residual_da / exact * 1.0e6 if exact else 0.0
                evidence_rows.append(
                    (
                        formula,
                        f"{observed:.6f}",
                        f"{exact:.6f}",
                        f"{calibrated:.6f}",
                        f"{residual_da * 1.0e3:+.3f}",
                        f"{residual_ppm:+.2f}",
                    )
                )

        residual_ppm_values = [
            abs(float(row[5])) for row in evidence_rows if row[5] not in ("", "-")
        ]
        exact_values = [float(row[2]) for row in evidence_rows]

        self._invalidate_peak_analysis()
        if controller_has_axis:
            # dataset_replaced synchronously redraws from the calibrated
            # controller axis; do not apply the fit to the display a second time.
            self._controller.apply_mass_calibration(fit)
        elif self._spec_mass_axis is not None:
            self._spec_mass_axis = np.asarray(fit.apply(self._spec_mass_axis), dtype=float)
            if self._spec_intensity is not None:
                self._spectrum_panel.plot_spectrum(
                    self._spec_mass_axis,
                    self._spec_intensity,
                    title="Recalibrated spectrum",
                )
            self._update_action_states()

        if controller_has_axis or self._spec_mass_axis is not None:
            self._display_mass_calibration = display_calibration
        rms_ppm = float(fit.rms_residual_ppm)
        record = OperationRecord.create(
            operation_key="manual_mass_calibration",
            title="Mass Calibration",
            status="success" if rms_ppm <= 100.0 else "warning",
            summary="Mass calibration applied; the fitted references, coefficients, and residuals are preserved below.",
            dataset=dataset_label,
            parameters={
                "Mode": "Manual reference peaks",
                "Model": "sqrt(m_exact) = slope × sqrt(m_observed) + intercept",
                "Calibration target": axis_source,
                "Reference count": int(fit.n_points),
                "Calibration list": (
                    Path(dialog.list_source).name if dialog.list_source else "-"
                ),
            },
            results={
                "Slope": float(fit.sqrt_slope),
                "Intercept": float(fit.sqrt_intercept),
                "Correlation": float(getattr(fit, "correlation", 0.0)),
                "RMS residual (ppm)": rms_ppm,
                "Maximum residual (ppm)": max(residual_ppm_values, default=0.0),
                "Reference mass range": (
                    f"{min(exact_values):.6f}-{max(exact_values):.6f} m/z"
                    if exact_values
                    else "-"
                ),
                "Peak assignments invalidated": "Yes",
            },
            evidence_columns=(
                "Formula",
                "Observed m/z",
                "Exact m/z",
                "Calibrated m/z",
                "Residual (mDa)",
                "Residual (ppm)",
            ),
            evidence_rows=evidence_rows,
            notes=(
                "Existing peak assignments were cleared because the mass coordinate system changed.",
                "Run Peak Search again before generating ion maps, profiles, or 3D peak volumes.",
            ),
            provenance={
                "Algorithm": "Least-squares square-root TOF calibration",
                "Reference source": "User-reviewed calibration table",
                "Output": "New calibrated mass-axis revision",
            },
        )
        self._last_calibration_report = record.to_dict()
        self._update_calibration_chip()
        # Manual calibration is an explicit dialog action: the user applied a
        # fit precisely to inspect the reference/residual evidence, so reveal.
        self._publish_operation(record, reveal=True)
        self._properties_panel.log(
            self._tr("Peak annotations cleared; rerun Peak Search after recalibration.")
        )
        self._status_bar.showMessage(
            self._tr("Mass calibration applied ({rms:.1f} ppm)").format(rms=rms_ppm)
        )

    # --- Batch Peak Integration (Job Wizard) ---

    def _annotated_peak_windows(self, tolerance: float):
        """Build integration windows from the current annotated peak list."""
        from tof_sims_studio.core.analysis.peak_integration import PeakWindow

        windows = []
        for peak in self._annotated_peaks:
            mass = float(peak.get("mass", 0.0))
            label = str(peak.get("ion_label") or peak.get("formula") or f"m/z {mass:.3f}")
            windows.append(PeakWindow(label, mass - tolerance, mass + tolerance))
        return windows

    def _on_batch_peak_integration(self) -> None:
        """Integrate the current peak list across a batch of RAW files (Job Wizard)."""
        from tof_sims_studio.core.analysis.peak_integration import batch_integrate_peaks

        if not self._annotated_peaks:
            self._status_bar.showMessage(
                self._tr("Annotate a spectrum first (Analyze or Peak Search).")
            )
            return
        tolerance, ok = QInputDialog.getDouble(
            self,
            self._tr("Batch Peak Integration"),
            self._tr("Integration half-window (m/z):"),
            0.25,
            0.001,
            100.0,
            3,
        )
        if not ok:
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            self._tr("Select RAW files to integrate"),
            "",
            "PHI RAW (*.raw);;All files (*.*)",
        )
        if not paths:
            return
        windows = self._annotated_peak_windows(tolerance)
        table = self._run_busy(
            self._tr("Integrating {n} peaks across {f} files...").format(
                n=len(windows), f=len(paths)
            ),
            lambda: batch_integrate_peaks([Path(p) for p in paths], windows),
            error_title="Batch Peak Integration",
            fail_message="Batch peak integration failed",
        )
        if table is None:
            return
        self._show_batch_integration_results(table)

    def _show_batch_integration_results(
        self, table, *, title: str = "Batch Peak Integration", value_fmt=None
    ) -> None:
        self._status_bar.showMessage(self._tr("Batch peak integration complete"))
        show_integration_table_dialog(
            self,
            table,
            title=title,
            value_fmt=value_fmt,
            language=self._language,
            on_exported=lambda path: self._status_bar.showMessage(
                self._tr("Exported: {p}").format(p=path)
            ),
        )

    def _on_cross_sample_comparison(self) -> None:
        """Auto cross-sample comparison: consensus peaks + normalized matrix."""
        from tof_sims_studio.core.analysis.peak_integration import cross_sample_comparison

        paths, _ = QFileDialog.getOpenFileNames(
            self,
            self._tr("Select RAW files to compare"),
            "",
            "PHI RAW (*.raw);;All files (*.*)",
        )
        if not paths:
            return
        if len(paths) < 2:
            self._status_bar.showMessage(self._tr("Select at least two files to compare."))
            return
        table = self._run_busy(
            self._tr("Comparing {n} samples...").format(n=len(paths)),
            lambda: cross_sample_comparison([Path(p) for p in paths], tolerance=0.25),
            error_title="Cross-Sample Comparison",
            fail_message="Cross-sample comparison failed",
        )
        if table is None:
            return
        self._show_batch_integration_results(
            table,
            title="Cross-Sample Comparison",
            value_fmt=lambda v: f"{v * 100:.1f}%",
        )

    # --- Image Viewer operations: RGB / Math / Topo strip / Linescan ---

    def _require_dataset(self) -> bool:
        dataset = self._controller.dataset
        if dataset is None:
            self._status_bar.showMessage(self._tr("Load a dataset first."))
            return False
        if dataset.mass_axis is None or dataset.spectra_cube is None:
            self._status_bar.showMessage(
                self._tr("This operation requires in-memory spectral image data.")
            )
            return False
        return True

    def _run_busy(
        self,
        message: str,
        fn,
        *,
        error_title: str,
        fail_message: str,
        operation_key: str | None = None,
        failure_parameters: dict[str, object] | None = None,
        failure_source_context: dict[str, str] | None = None,
    ):
        """Run a long operation off the UI thread with a wait cursor + status.

        Returns the operation's result, or None if it raised (in which case a
        warning is shown and ``fail_message`` is set on the status bar). The
        callable runs on a worker thread while this thread keeps pumping the
        Qt event loop for repainting. Document commands are temporarily locked
        and nested helper calls are rejected; the prior state is restored after
        the operation, then refreshed against existing asynchronous workers.
        """
        import threading

        wait_message = self._tr("Another operation is still running. Wait for it to finish.")
        if self._run_busy_in_progress:
            self._status_bar.showMessage(wait_message)
            return None
        previous_message = self._status_bar.currentMessage()
        central = self.centralWidget()
        central_enabled = central.isEnabled() if central is not None else False
        action_states = [(action, action.isEnabled()) for action in self._ui_actions.values()]
        self._run_busy_in_progress = True
        had_error = False
        cursor_set = False
        try:
            self._status_bar.showMessage(message)
            QApplication.setOverrideCursor(Qt.WaitCursor)
            cursor_set = True
            if central is not None:
                central.setEnabled(False)
            self._update_action_states()
            self._update_volume_button_states()
            outcome: dict[str, object] = {"done": False, "result": None, "error": None}

            def _worker():
                try:
                    outcome["result"] = fn()
                except Exception as exc:  # captured, surfaced on the UI thread
                    outcome["error"] = exc
                finally:
                    outcome["done"] = True

            thread = threading.Thread(target=_worker, daemon=True)
            thread.start()
            # Paint and process worker signals without accepting a second
            # document or analysis command into this nested event loop.
            while not outcome["done"]:
                QApplication.processEvents()
                thread.join(0.02)
            thread.join()
            error = outcome["error"]
            if error is not None:
                raise error
            return outcome["result"]
        except Exception as exc:  # surfaced to the user, not swallowed silently
            had_error = True
            QMessageBox.warning(self, self._tr(error_title), str(exc))
            self._status_bar.showMessage(self._tr(fail_message))
            if operation_key is not None:
                failure_kwargs = {
                    "operation_key": operation_key, "title": error_title,
                    "message": str(exc), "parameters": failure_parameters,
                }
                if failure_source_context is not None:
                    failure_kwargs["source_context"] = failure_source_context
                self._publish_failure(**failure_kwargs)
            return None
        finally:
            self._run_busy_in_progress = False
            try:
                if central is not None:
                    central.setEnabled(central_enabled)
                for action, enabled in action_states:
                    action.setEnabled(enabled)
                # Existing asynchronous workers remain authoritative after
                # the helper releases its temporary lock.
                self._update_action_states()
                self._update_volume_button_states()
                owned_messages = {
                    message, wait_message, self._tr("Background analysis is still running"),
                }
                if not had_error and self._status_bar.currentMessage() in owned_messages:
                    self._status_bar.showMessage(previous_message)
            finally:
                if cursor_set:
                    QApplication.restoreOverrideCursor()

    def _prompt_form(self, title: str, specs: list[tuple]) -> dict | None:
        return prompt_form(
            self,
            title,
            specs,
            peak_items=self._peak_choice_items(),
            language=self._language,
        )

    # --- Dataset display ---

    def _on_dataset_loaded(self, dataset) -> None:
        self._display_dataset(dataset)
        self._record_recent_file(str(self._active_path or ""))

    def _on_metadata_loaded(self, dataset, message: str) -> None:
        # Metadata-only is still a successful open (large depth profiles take
        # this path), so it belongs in Recent Files.
        self._display_dataset(dataset, load_message=message)
        self._record_recent_file(str(self._active_path or ""))

    def _on_total_spectrum_ready(self, mass_axis, intensity) -> None:
        """Plot a streamed total spectrum for depth-profile / oversized files that
        were loaded metadata-only (no in-memory cube). Best-effort and isolated so
        it can never disrupt the rest of the UI."""
        try:
            self._spec_mass_axis = np.asarray(mass_axis, dtype=float)
            self._spec_intensity = np.asarray(intensity, dtype=float)
            dataset = self._controller.dataset
            label = None
            if dataset is not None:
                self._spec_polarity = dataset.metadata.polarity or "Positive"
                label = Path(dataset.metadata.source_path).stem if dataset.metadata.source_path else None
            if self._spectrum_overlay_mode and self._spectrum_panel._current_mass_axis is not None:
                self._spectrum_panel.overlay_spectrum(
                    self._spec_mass_axis,
                    self._spec_intensity,
                    label=label or "overlay",
                    color="#e74c3c",
                )
            else:
                self._spectrum_panel.plot_spectrum(
                    self._spec_mass_axis,
                    self._spec_intensity,
                    title="Total Spectrum (all cycles, streamed)",
                )
            self._finish_task_progress()
            self._update_action_states()
            self._status_bar.showMessage(
                self._tr(
                    "Streamed total spectrum ready. "
                    "Use Analyze for the full depth-profile result."
                )
            )
            self._publish_ui_record(
                operation_key="stream_total_spectrum", title="Streamed Total Spectrum",
                status="success", summary="The total spectrum was streamed successfully; no dense cube was loaded.",
                results={"Mass bins": int(self._spec_mass_axis.size),
                         "Total counts": float(self._spec_intensity.sum())},
                provenance={"Source view": "Total Spectrum (all cycles, streamed)"},
                reveal=False,
            )
        except Exception:  # display is best-effort; never break the UI
            pass

    def _on_total_spectrum_summary_ready(self, summary) -> None:
        """Annotate the already-streamed spectrum without a second RAW pass."""
        dataset = self._controller.dataset
        if dataset is None:
            return
        self._properties_panel.log(self._tr("Calibrating and annotating spectrum..."))
        self._controller.run_annotation_summary(
            summary,
            polarity=dataset.metadata.polarity,
        )
        worker = self._controller._annotation_worker
        try:
            annotation_running = worker is not None and worker.isRunning()
        except RuntimeError:
            annotation_running = False
        if annotation_running:
            self._task_progress.setRange(0, 0)
            self._task_progress.show()
            self._cancel_task_button.show()
            self._status_bar.showMessage(self._tr("Calibrating and annotating spectrum..."))

    def _on_dataset_replaced(self, dataset) -> None:
        # Any preprocessing changes the scientific document revision. Derived
        # peaks, candidates, maps, profiles and volumes must not silently survive.
        self._dataset_generation += 1
        self._reset_dataset_analysis_state(preserve_calibration=True)
        self._display_dataset(dataset, preserve_analysis=True)

    def _reset_dataset_analysis_state(self, *, preserve_calibration: bool = False) -> None:
        """Clear state that must never cross a dataset boundary."""
        self._invalidate_depth_curves()
        self._retire_window_worker("_ion_volume_worker")
        # A cross-section stream started against the previous dataset must not
        # deliver its XZ image into the new one.
        self._retire_window_worker("_cross_section_worker")
        self._annotated_peaks = []
        self._set_peak_list(None)
        self._candidates = []
        self._selected_peak_mass = None
        self._spec_mass_axis = None
        self._spec_intensity = None
        self._last_box_selection = None
        self._saturation_suspect_masses = ()
        if not preserve_calibration:
            self._last_calibration_report = None
            self._display_mass_calibration = {"status": "not_applied"}
        self._update_calibration_chip()
        self._analysis_operation_context.clear()
        self._depth_summary_cache = None
        self._ion_volume_cache = None
        self._current_volume_data = None
        self._current_volume_context = None
        self._update_volume_projections()
        if self._peak_table is not None:
            self._peak_table.setRowCount(0)
        if self._candidate_table is not None:
            self._candidate_table.setRowCount(0)
            self._candidate_table.clearSelection()
        if hasattr(self, "_peaks_view"):
            self._peaks_view.clear_peak_list()
        if hasattr(self, "_properties_panel"):
            self._properties_panel.clear_peak_review()
        if self._depth_panel is not None:
            self._depth_panel.clear_spectrum()
        if hasattr(self, "_depth_curve_entries"):
            self._depth_curve_entries = []
            self._rebuild_depth_curve_table()
        if hasattr(self, "_qc_dashboard"):
            self._qc_dashboard.set_qc_report(
                {"annotation": None, "intake": None, "reference": None}
            )
        for button in (self._map_btn, self._depth_btn, self._peak3d_btn):
            if button is not None:
                button.setEnabled(False)
        if hasattr(self, "_volume_buttons"):
            self._update_volume_button_states()

    def _invalidate_peak_analysis(self) -> None:
        """Drop peak-derived state after the mass coordinate system changes."""
        self._invalidate_depth_curves()
        self._retire_window_worker("_ion_volume_worker")
        self._ion_volume_cache = None
        self._annotated_peaks = []
        self._set_peak_list(None)
        self._candidates = []
        self._selected_peak_mass = None
        if hasattr(self, "_peaks_view"):
            self._peaks_view.clear_peak_list()
            self._peaks_view.set_candidate_assignment_available(False)
        if hasattr(self, "_properties_panel"):
            self._properties_panel.clear_peak_review()
        if self._candidate_table is not None:
            self._candidate_table.setRowCount(0)
            self._candidate_table.clearSelection()
        for button in (self._map_btn, self._depth_btn, self._peak3d_btn):
            if button is not None:
                button.setEnabled(False)

    def _display_dataset(
        self,
        dataset,
        load_message: str | None = None,
        *,
        preserve_analysis: bool = False,
    ) -> None:
        self._loading_in_progress = False
        self._analysis_operation_context.clear()
        self._finish_task_progress()
        self._view_stack.setEnabled(True)
        if not preserve_analysis:
            self._dataset_generation += 1
            self._reset_dataset_analysis_state()
        source_path = Path(dataset.metadata.source_path)
        self._active_path = source_path
        self._loading_previous_path = None
        self._update_window_title()
        self._remember_open_file(source_path)
        self._set_status_chip(
            self._data_status, dataset.metadata.polarity.upper(), state="info"
        )
        mode = "DEPTH PROFILE" if dataset.metadata.is_depth_profile else "SPECTRUM"
        state = "warning" if dataset.metadata.is_depth_profile else "info"
        self._set_status_chip(self._mode_status, mode, state=state)
        self._set_status_chip(self._qc_status, "QC PENDING", state="warning")
        self._workflow_panel.mark_dataset_loaded(
            name=source_path.name,
            cycles=int(dataset.metadata.n_cycles),
            mode=mode,
        )
        # A surviving slider belongs to the previous dataset. Reset it without
        # firing cycle callbacks, before indexing or publishing a new spectrum.
        if dataset.spectra_cube is not None and dataset.mass_axis is not None:
            self._setup_cycle_slider(dataset)
        else:
            self._hide_cycle_slider()

        self._properties_panel.display_metadata({
            self._tr("Instrument"): dataset.metadata.instrument,
            self._tr("Polarity"): dataset.metadata.polarity,
            self._tr("Image Size"): f"{dataset.image_shape[0]} x {dataset.image_shape[1]}",
            self._tr("Mass Range"): f"{dataset.metadata.mass_range_amu[0]:.1f} - {dataset.metadata.mass_range_amu[1]:.1f} m/z",
            self._tr("Cycles"): dataset.metadata.n_cycles,
            self._tr("Depth Profile"): self._tr("Yes") if dataset.metadata.is_depth_profile else self._tr("No"),
        })

        if not preserve_analysis:
            dense_loaded = dataset.spectra_cube is not None and dataset.mass_axis is not None
            file_size = source_path.stat().st_size if source_path.exists() else None
            notes = (load_message,) if load_message else ()
            self._publish_operation(
                OperationRecord.create(
                    operation_key="data_import",
                    title="Data Import",
                    status="success" if dense_loaded else "warning",
                    summary=(
                        "Dataset import completed with an in-memory spectra cube."
                        if dense_loaded
                        else "Only dataset metadata was imported; no dense spectrum cube is available."
                    ),
                    dataset=source_path.name,
                    parameters={
                        "Source file": str(source_path),
                        "Load mode": "Dense spectra cube" if dense_loaded else "Metadata only",
                        "Requested format": source_path.suffix.lower() or "unknown",
                    },
                    results={
                        "Instrument": dataset.metadata.instrument,
                        "Polarity": dataset.metadata.polarity,
                        "Image shape": f"{dataset.image_shape[0]} x {dataset.image_shape[1]}",
                        "Cycles": int(dataset.metadata.n_cycles),
                        "Mass range": (
                            f"{dataset.metadata.mass_range_amu[0]:.6f}-"
                            f"{dataset.metadata.mass_range_amu[1]:.6f} m/z"
                        ),
                        "Mass bins": (
                            int(dataset.mass_axis.size)
                            if dataset.mass_axis is not None
                            else "Streamed"
                        ),
                        "Source file size (bytes)": file_size,
                    },
                    notes=notes,
                    provenance={
                        "Parser": "PHI RAW reader" if source_path.suffix.lower() == ".raw" else "Application reader registry",
                        "Source mass axis": ("Vendor RAW header" if source_path.suffix.lower() == ".raw"
                                             else "Original input mass axis"),
                    },
                )
            )

        # Kick off calibration + formula annotation when an in-memory spectrum is
        # available. Metadata-only depth-profile loads receive a streamed total
        # spectrum from LoadWorker and should not start a second RAW scan here.
        raw_source = getattr(dataset.metadata, "source_path", "") or ""
        has_spectrum_data = dataset.spectra_cube is not None and dataset.mass_axis is not None
        if (
            not preserve_analysis
            and has_spectrum_data
            and str(raw_source).lower().endswith(".raw")
        ):
            self._properties_panel.log(self._tr("Calibrating and annotating spectrum..."))
            self._controller.run_annotation(raw_source, polarity=dataset.metadata.polarity)

        if dataset.spectra_cube is None or dataset.mass_axis is None:
            self._clear_viewer_layers_safely()
            self._spectrum_panel.clear_spectrum()
            self._hide_cycle_slider()
            hint = (
                (
                    "Depth profile metadata loaded; full in-memory cube was skipped. "
                    "Use Analyze for the streaming depth-profile pipeline."
                )
                if dataset.metadata.is_depth_profile
                else (
                    "Spectrum metadata loaded; the dense in-memory cube was skipped. "
                    "A total spectrum will be streamed instead."
                )
            )
            self._properties_panel.log(self._tr(hint))
            if load_message and not _is_depth_profile_memory_limit_message(load_message):
                self._properties_panel.log(load_message)
            self._status_bar.showMessage(self._tr(hint))
            self._update_action_states()
            return

        cycle = self._current_cycle()

        # Total spectrum first. This is a matplotlib (CPU) view with no GPU
        # dependency, so the core 2D analysis view always renders even if the
        # OpenGL ion-image viewer cannot initialise on this system.
        if dataset.mass_axis is not None and dataset.spectra_cube is not None:
            total_spec = dataset.spectra_cube[cycle].sum(axis=(0, 1))
            self._spec_mass_axis = np.asarray(dataset.mass_axis, dtype=float)
            self._spec_intensity = np.asarray(total_spec, dtype=float)
            self._spec_polarity = dataset.metadata.polarity or "Positive"
            self._spectrum_panel.plot_spectrum(
                dataset.mass_axis,
                total_spec,
                title="Total Spectrum",
            )

        # TIC ion-image viewer. napari/OpenGL can be unavailable on some user
        # systems (no GPU, remote desktop, old drivers); a viewer failure must
        # never abort the load or blank the spectrum view, so it is isolated and
        # degrades gracefully.
        try:
            tic = dataset.get_tic_image(cycle=cycle)
            canvas = self._ensure_napari_canvas()
            self._clear_viewer_layers_safely()
            canvas.add_image(
                tic,
                name=f"TIC (cycle {cycle})",
                colormap="viridis",
                **self._image_layer_calibration(),
            )
        except Exception as exc:  # GPU/OpenGL viewer issues must not abort the load
            import logging

            logging.getLogger(__name__).warning("Ion image viewer unavailable: %s", exc)
            self._properties_panel.log(
                self._tr(
                    "Image viewer unavailable on this system; "
                    "showing spectrum and metadata only."
                )
            )

        self._status_bar.showMessage(self._tr("Ready"))
        self._update_action_states()

    def _current_cycle(self) -> int:
        if self._cycle_slider is not None:
            return self._cycle_slider.value()
        return 0

    def _setup_cycle_slider(self, dataset) -> None:
        if dataset.n_cycles <= 1:
            self._hide_cycle_slider()
            return

        if self._cycle_slider is None:
            slider_container = QWidget()
            slider_container.setObjectName("CycleSelector")
            self._cycle_container = slider_container
            layout = QHBoxLayout(slider_container)
            layout.setContentsMargins(4, 0, 4, 0)
            self._cycle_slider = QSlider(Qt.Horizontal)
            self._cycle_slider.setRange(0, dataset.n_cycles - 1)
            self._cycle_slider.valueChanged.connect(self._on_cycle_changed)
            self._cycle_label = QLabel("0")
            cycle_title = QLabel()
            self._bind_text(cycle_title, "Cycle:")
            layout.addWidget(cycle_title)
            layout.addWidget(self._cycle_slider, stretch=1)
            layout.addWidget(self._cycle_label)
            self._status_bar.addPermanentWidget(slider_container)
        else:
            previous = self._cycle_slider.blockSignals(True)
            try:
                self._cycle_slider.setRange(0, dataset.n_cycles - 1)
                self._cycle_slider.setValue(0)
            finally:
                self._cycle_slider.blockSignals(previous)
        if self._cycle_label is not None:
            self._cycle_label.setText("0")

        if self._cycle_container is not None:
            self._cycle_container.show()

    def _hide_cycle_slider(self) -> None:
        if self._cycle_slider is not None:
            previous = self._cycle_slider.blockSignals(True)
            try:
                self._cycle_slider.setRange(0, 0)
                self._cycle_slider.setValue(0)
            finally:
                self._cycle_slider.blockSignals(previous)
        if self._cycle_label is not None:
            self._cycle_label.setText("0")
        if self._cycle_container is not None:
            self._cycle_container.hide()

    def _on_cycle_changed(self, value: int) -> None:
        dataset = self._controller.dataset
        if dataset is None or dataset.spectra_cube is None:
            return
        if self._cycle_label:
            self._cycle_label.setText(f"{value}")
        tic = dataset.get_tic_image(cycle=value)

        # Update only the TIC layer, preserve analysis overlays. The CPU spectrum
        # update below must still happen when OpenGL is unavailable.
        try:
            canvas = self._ensure_napari_canvas()
            viewer = canvas.viewer
            tic_layer = None
            for layer in viewer.layers:
                if layer.name.startswith("TIC"):
                    tic_layer = layer
                    break
            if tic_layer is not None:
                tic_layer.data = tic
                tic_layer.name = f"TIC (cycle {value})"
            else:
                canvas.add_image(
                    tic,
                    name=f"TIC (cycle {value})",
                    colormap="viridis",
                    **self._image_layer_calibration(),
                )
        except Exception as exc:
            self._log_viewer_unavailable(exc)

        # Update spectrum for the selected cycle
        if dataset.mass_axis is not None and dataset.spectra_cube is not None:
            total_spec = dataset.spectra_cube[value].sum(axis=(0, 1))
            self._spec_mass_axis = np.asarray(dataset.mass_axis, dtype=float)
            self._spec_intensity = np.asarray(total_spec, dtype=float)
            self._spectrum_panel.plot_spectrum(
                dataset.mass_axis,
                total_spec,
                title="Total Spectrum",
            )

    # --- Interactive analysis ---

    def _on_pixel_clicked(self, x: int, y: int) -> None:
        dataset = self._controller.dataset
        if dataset is None or dataset.spectra_cube is None or dataset.mass_axis is None:
            return
        cycle = self._current_cycle()
        spectrum = dataset.get_spectrum(x, y, cycle=cycle)
        self._spec_mass_axis = np.asarray(dataset.mass_axis, dtype=float)
        self._spec_intensity = np.asarray(spectrum, dtype=float)
        self._spectrum_panel.plot_spectrum(
            dataset.mass_axis, spectrum,
            title=["Pixel", Literal(f" ({x}, {y}) - "), "cycle", Literal(f" {cycle}")],
            color="red",
        )
        self._show_main_view("spectrum")

    def _on_mass_selected(self, center: float, tolerance: float) -> None:
        """Box-select on the spectrum -> rank candidate formulas (Peak ID)."""
        self._last_box_selection = (center - tolerance, center + tolerance)
        self._run_peak_id(center - tolerance, center + tolerance)

    def _on_spawn_subspectrum(self) -> None:
        """Open the last box-selected range (or the visible window) as an
        independent, freely resizable sub-spectrum window (TOF-DR "Spawn")."""
        axis = self._spec_mass_axis
        intensity = self._spec_intensity
        if axis is None or intensity is None or axis.size == 0:
            self._status_bar.showMessage(self._tr("Load and annotate a spectrum first."))
            return
        selection = self._last_box_selection
        if selection is None:
            selection = tuple(map(float, self._spectrum_panel.ax.get_xlim()))
        lo, hi = (min(selection), max(selection))
        lo = max(lo, float(axis.min()))
        hi = min(hi, float(axis.max()))
        mask = (axis >= lo) & (axis <= hi)
        if int(np.count_nonzero(mask)) < 2:
            self._status_bar.showMessage(
                self._tr("Select a wider mass range to spawn a sub-spectrum.")
            )
            return
        from tof_sims_studio.ui.subspectrum_dialog import SubSpectrumDialog

        dialog = SubSpectrumDialog(
            axis[mask],
            intensity[mask],
            language=self._language,
            parent=self,
        )
        dialog.setAttribute(Qt.WA_DeleteOnClose, True)
        dialog.destroyed.connect(
            lambda _obj=None, ref=dialog: self._forget_subspectrum_dialog(ref)
        )
        self._subspectrum_dialogs.append(dialog)
        dialog.show()
        self._publish_ui_record(
            operation_key="spectrum_spawn",
            title="Sub-Spectrum Spawn",
            status="success",
            summary=f"Spawned sub-spectrum for m/z {lo:.4f} – {hi:.4f}.",
            parameters={
                "Range lo (m/z)": float(lo),
                "Range hi (m/z)": float(hi),
                "Source": (
                    "Box selection"
                    if self._last_box_selection is not None
                    else "Visible window"
                ),
            },
            results={
                "Points": int(np.count_nonzero(mask)),
                "Open sub-spectra": len(self._subspectrum_dialogs),
            },
            provenance={"Source": "Main spectrum view"},
        )

    def _forget_subspectrum_dialog(self, dialog) -> None:
        try:
            self._subspectrum_dialogs.remove(dialog)
        except ValueError:
            pass

    def _run_peak_id(self, xmin: float, xmax: float) -> None:
        axis = self._spec_mass_axis
        intensity = self._spec_intensity
        if axis is None or intensity is None or axis.size == 0:
            self._status_bar.showMessage(self._tr("Load and annotate a spectrum first."))
            return
        low, high = (xmin, xmax) if xmin <= xmax else (xmax, xmin)
        mask = (axis >= low) & (axis <= high)
        if not bool(mask.any()):
            return
        sub = np.where(mask)[0]
        apex = int(sub[int(np.argmax(intensity[sub]))])
        from tof_sims_studio.core.analysis.peak_detection import refine_apex_parabolic
        from tof_sims_studio.core.annotation.formula import rank_formula_candidates

        measured = refine_apex_parabolic(axis, intensity, apex)
        context_masses = None
        context_profiles = None
        current_profile = None
        if self._peak_list is not None:
            context_masses = [float(peak.mass) for peak in self._peak_list.peaks]
        dataset = self._controller.dataset
        evidence_kind = "image"
        if (
            context_masses
            and dataset is not None
            and dataset.spectra_cube is not None
            and dataset.mass_axis is not None
        ):
            from tof_sims_studio.core.analysis.spatial_corroboration import (
                peak_depth_profiles,
                peak_spatial_profiles,
            )

            profile_masses = [*context_masses, float(measured)]
            cube = dataset.spectra_cube
            if (
                dataset.metadata is not None
                and dataset.metadata.is_depth_profile
                and cube.shape[0] > 1
            ):
                profiles = peak_depth_profiles(
                    cube, dataset.mass_axis, profile_masses, 0.05
                )
                evidence_kind = "depth-curve"
            else:
                profiles = peak_spatial_profiles(
                    cube, dataset.mass_axis, profile_masses, 0.05
                )
            context_profiles = profiles[:-1]
            current_profile = profiles[-1]
        candidates = rank_formula_candidates(
            measured,
            polarity=self._spec_polarity,
            tolerance_da=0.05,
            mass_axis=axis,
            spectrum=intensity,
            max_candidates=12,
            context_peak_masses=context_masses,
            context_spatial_profiles=context_profiles,
            current_spatial_profile=current_profile,
            spatial_evidence_kind=evidence_kind,
        )
        self._selected_peak_mass = float(measured)
        self._candidates = list(candidates)
        self._fill_candidate_table(float(measured), self._candidates)
        self._show_candidate_review(float(measured), self._candidates)
        self._show_main_view("spectrum")
        self._spectrum_panel.highlight_mass(float(measured))

    def _fill_candidate_table(self, measured_mass: float, candidates: list) -> None:
        if self._candidate_label is not None:
            if candidates:
                self._candidate_label.setText(
                    f"{self._tr('Selected')} m/z {measured_mass:.4f}  -  "
                    f"{len(candidates)} {self._tr('candidate(s)')}"
                )
            else:
                self._candidate_label.setText(
                    f"{self._tr('Selected')} m/z {measured_mass:.4f}  -  "
                    f"{self._tr('no candidate within 50 mamu')}"
                )
        if self._candidate_table is not None:
            self._candidate_table.setRowCount(0)
            for cand in candidates:
                row = self._candidate_table.rowCount()
                self._candidate_table.insertRow(row)
                values = [
                    cand.formula,
                    cand.ion_label,
                    f"{cand.exact_mass:.4f}",
                    f"{cand.mass_error_ppm:+.1f}",
                    cand.confidence,
                ]
                for col, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    if col in (2, 3):  # exact m/z, ppm -> right-aligned numbers
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    elif col == 4:  # confidence -> centred
                        item.setTextAlignment(Qt.AlignCenter)
                    else:  # formula, ion -> left
                        item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                    self._candidate_table.setItem(row, col, item)
            if candidates:
                self._candidate_table.selectRow(0)
        if self._assign_btn is not None:
            self._peaks_view.set_candidate_assignment_available(bool(candidates))

    def _show_candidate_review(self, measured_mass: float, candidates: list) -> None:
        peak_id = self._nearest_peak_id(measured_mass)
        selected_peak_id = peak_id if peak_id is not None else -1
        if self._peak_list is not None:
            if peak_id is None:
                review_rows = [
                    peak.to_dict() for peak in self._peak_list.peaks
                ]
                review_rows.append(
                    {
                        "peak_id": -1,
                        "mass": float(measured_mass),
                        "ion_label": "",
                        "status": "candidate",
                        "intensity": self._peak_intensity_at_mass(measured_mass),
                        "area": 0.0,
                        "snr": 0.0,
                        "fwhm_da": 0.0,
                        "resolution": 0.0,
                        "provenance": "spectrum selection",
                    }
                )
                peak_source: object = {"peaks": review_rows}
            else:
                peak_source = self._peak_list
        else:
            peak_source = {
                "peaks": [
                    {
                        "peak_id": -1,
                        "mass": float(measured_mass),
                        "ion_label": "",
                        "status": "candidate",
                        "intensity": self._peak_intensity_at_mass(measured_mass),
                        "area": 0.0,
                        "snr": 0.0,
                        "fwhm_da": 0.0,
                        "resolution": 0.0,
                        "provenance": "spectrum selection",
                    }
                ]
            }
        self._properties_panel.show_peak_review(
            peak_source,
            selected_peak_id=selected_peak_id,
            candidates=candidates,
            measured_mass=float(measured_mass),
        )
        self._reveal_results_inspector()

    def _assign_selected_candidate(self) -> None:
        if self._candidate_table is None or not self._candidates:
            return
        model = self._candidate_table.selectionModel()
        rows = model.selectedRows() if model is not None else []
        index = rows[0].row() if rows else 0
        if not (0 <= index < len(self._candidates)):
            return
        cand = self._candidates[index]
        self._assign_candidate_to_peak(
            cand,
            target_peak_id=self._peaks_view.current_peak_id(),
        )

    def _assign_review_candidate(self, peak_id: int, candidate: object) -> None:
        self._assign_candidate_to_peak(candidate, target_peak_id=int(peak_id))

    def _assign_candidate_to_peak(
        self,
        candidate: object,
        *,
        target_peak_id: int | None = None,
    ) -> None:
        formula = str(self._candidate_value(candidate, "formula", default="")).strip()
        ion_label = str(
            self._candidate_value(candidate, "ion_label", "ion", default=formula)
            or formula
        )
        confidence = str(
            self._candidate_value(candidate, "confidence", default="")
            or ""
        )
        ppm = self._candidate_value(
            candidate,
            "mass_error_ppm",
            "delta_ppm",
            "ppm",
            default=np.nan,
        )
        mass_value = self._selected_peak_mass
        if mass_value is None:
            mass_value = self._candidate_value(
                candidate,
                "measured_mass",
                "measured_mz",
                "mass",
                default=None,
            )
        if mass_value is None:
            mass_value = self._candidate_value(
                candidate,
                "exact_mass",
                "exact_mz",
                default=0.0,
            )
        mass = float(mass_value)
        intensity = self._peak_intensity_at_mass(mass)

        if not formula:
            self._properties_panel.log(self._tr("Assignment rejected"))
            return

        assigned_peak_id: int | None = None
        assigned_mass = mass
        if self._peak_list is not None:
            history = self._peak_history()
            if history is None:
                return
            peak_id = (
                int(target_peak_id)
                if target_peak_id is not None and int(target_peak_id) >= 0
                else self._nearest_peak_id(mass)
            )
            try:
                if peak_id is None:
                    def add_and_assign(peak_list: PeakList):
                        peak = peak_list.add_manual_peak(mass, intensity)
                        return peak_list.assign(peak.peak_id, formula, ion_label)

                    peak = history.apply("assign_candidate", add_and_assign)
                else:
                    peak = history.assign_peak(int(peak_id), formula, ion_label)
            except (KeyError, ValueError) as exc:
                self._properties_panel.log(f"{self._tr('Assignment rejected')}: {exc}")
                return
            assigned_peak_id = int(peak.peak_id)
            assigned_mass = float(peak.mass)
            self._refresh_peak_list()
        else:
            peak = {
                "mass": float(mass),
                "intensity": intensity,
                "formula": formula,
                "ion_label": ion_label,
                "confidence": confidence,
                "mass_error_ppm": float(ppm),
            }
            self._annotated_peaks = [
                p
                for p in self._annotated_peaks
                if abs(float(p.get("mass", 0.0)) - mass) > 0.02
            ]
            self._annotated_peaks.append(peak)
            self._annotated_peaks.sort(
                key=lambda item: float(item.get("intensity", 0.0)), reverse=True
            )
            if self._spec_mass_axis is not None and self._spec_intensity is not None:
                self._spectrum_panel.plot_annotated(
                    self._spec_mass_axis,
                    self._spec_intensity,
                    self._annotated_peaks,
                    title="Calibrated total spectrum",
                )
        self._candidates = []
        self._selected_peak_mass = None
        if self._candidate_table is not None:
            self._candidate_table.setRowCount(0)
            self._candidate_table.clearSelection()
        self._peaks_view.set_candidate_assignment_available(False)
        self._properties_panel.log(
            f"{self._tr('Assigned')}: {ion_label} @ m/z {mass:.4f}"
        )
        self._publish_peak_edit_record(
            title="Assign Candidate",
            summary="A ranked formula candidate was assigned to the selected peak.",
            peak_id=assigned_peak_id,
            mass=assigned_mass,
            formula=formula,
        )
        if self._peak_list is not None:
            self._properties_panel.show_peak_review(
                self._peak_list,
                selected_peak_id=assigned_peak_id,
            )
            self._reveal_results_inspector()

    def _nearest_peak_id(self, mass: float, tolerance: float = 0.02):
        """peak_id of the PeakList peak closest to ``mass`` within tolerance."""
        if self._peak_list is None:
            return None
        best_id = None
        best_delta = float(tolerance)
        for peak in self._peak_list.peaks:
            delta = abs(float(peak.mass) - float(mass))
            if delta <= best_delta:
                best_delta = delta
                best_id = peak.peak_id
        return best_id

    # --- Preprocessing ---

    def _on_normalize_tic(self) -> None:
        if not self._require_dataset():
            return
        before = self._controller.dataset
        if before is None or before.spectra_cube is None:
            return
        started = time.monotonic()
        cube = np.asarray(before.spectra_cube)
        input_total = float(np.sum(cube, dtype=np.float64))
        pixel_tic = np.sum(cube, axis=-1, dtype=np.float64)
        nonzero_pixels = int(np.count_nonzero(pixel_tic))
        calibration_source = (
            str(self._last_calibration_report.get("title"))
            if self._last_calibration_report
            else "Vendor RAW header"
        )
        self._controller.apply_normalize_tic()
        after = self._controller.dataset
        output_total = (
            float(np.sum(after.spectra_cube, dtype=np.float64))
            if after is not None and after.spectra_cube is not None
            else 0.0
        )
        record = OperationRecord.create(
            operation_key="normalize_tic",
            title="TIC Normalization",
            status="success",
            summary="Each non-zero pixel spectrum was divided by its total ion count.",
            dataset=self._active_dataset_label(),
            parameters={
                "Scope": "Every cycle and pixel",
                "Zero-TIC policy": "Leave zero spectra unchanged",
            },
            results={
                "Non-zero pixel spectra": nonzero_pixels,
                "Input total intensity": input_total,
                "Output total intensity": output_total,
                "Output data type": (
                    str(after.spectra_cube.dtype)
                    if after is not None and after.spectra_cube is not None
                    else "-"
                ),
                "Peak assignments invalidated": "Yes",
            },
            notes=(
                "This preprocessing step created a new dataset state and cleared derived peak results.",
            ),
            provenance={
                "Algorithm": "Per-pixel total ion count normalization",
                "Input mass calibration": calibration_source,
            },
            duration_ms=(time.monotonic() - started) * 1000.0,
        )
        self._publish_operation(record)
        self._properties_panel.log(self._tr("Applied TIC normalization"))

    def _on_mass_filter_dialog(self) -> None:
        dataset = self._controller.dataset
        if not self._require_dataset() or dataset is None:
            return
        # Metadata retains the immutable vendor-header range.  After lock-mass
        # calibration (or an earlier filter), the effective data range is the
        # active mass axis and must drive the dialog and its audit record.
        effective_axis = (
            np.asarray(dataset.mass_axis, dtype=float)
            if dataset.mass_axis is not None
            else np.asarray((), dtype=float)
        )
        finite_axis = effective_axis[
            np.isfinite(effective_axis) & (effective_axis >= 0.0)
        ]
        if finite_axis.size >= 2:
            low, high = float(np.min(finite_axis)), float(np.max(finite_axis))
        else:
            low, high = dataset.metadata.mass_range_amu
        dialog = QDialog(self)
        dialog.setWindowTitle(self._tr("Mass Filter"))
        layout = QFormLayout(dialog)
        low_spin = QDoubleSpinBox()
        low_spin.setRange(low, high)
        low_spin.setDecimals(2)
        low_spin.setSingleStep(0.5)
        low_spin.setValue(low)
        high_spin = QDoubleSpinBox()
        high_spin.setRange(low, high)
        high_spin.setDecimals(2)
        high_spin.setSingleStep(0.5)
        high_spin.setValue(high)
        low_spin.valueChanged.connect(high_spin.setMinimum)
        high_spin.valueChanged.connect(low_spin.setMaximum)
        layout.addRow(self._tr("Low m/z:"), low_spin)
        layout.addRow(self._tr("High m/z:"), high_spin)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if dialog.exec() == QDialog.Accepted:
            selected_low = float(low_spin.value())
            selected_high = float(high_spin.value())
            input_bins = int(dataset.mass_axis.size) if dataset.mass_axis is not None else 0
            calibration_source = (
                str(self._last_calibration_report.get("title"))
                if self._last_calibration_report
                else "Vendor RAW header"
            )
            started = time.monotonic()
            self._controller.apply_mass_filter(selected_low, selected_high)
            output = self._controller.dataset
            output_bins = (
                int(output.mass_axis.size)
                if output is not None and output.mass_axis is not None
                else 0
            )
            retained_fraction = output_bins / input_bins if input_bins else 0.0
            record = OperationRecord.create(
                operation_key="mass_filter",
                title="Mass Filter",
                status="success",
                summary="Only mass bins inside the selected inclusive range were retained.",
                dataset=self._active_dataset_label(),
                parameters={
                    "Low m/z": selected_low,
                    "High m/z": selected_high,
                    "Boundary rule": "Inclusive",
                },
                results={
                    "Input mass bins": input_bins,
                    "Retained mass bins": output_bins,
                    "Retained fraction": retained_fraction,
                    "Peak assignments invalidated": "Yes",
                },
                notes=(
                    "This preprocessing step created a new dataset state and cleared derived peak results.",
                ),
                provenance={
                    "Algorithm": "Inclusive mass-axis mask",
                    "Input mass calibration": calibration_source,
                },
                duration_ms=(time.monotonic() - started) * 1000.0,
            )
            self._publish_operation(record)
            self._properties_panel.log(
                f"{self._tr('Mass filter')}: "
                f"{selected_low} - {selected_high} m/z"
            )

    def _on_roi_crop_dialog(self) -> None:
        dataset = self._controller.dataset
        if not self._require_dataset() or dataset is None:
            return
        options = self._prompt_roi_crop_options(dataset)
        if options is None:
            return
        try:
            mask = self._crop_mask_from_options(dataset, options)
        except Exception as exc:
            self._publish_failure(
                operation_key="roi_crop",
                title="ROI Crop / RAW Cropper",
                message=str(exc),
                parameters={str(key): value for key, value in options.items()},
            )
            return
        retained_pixels = int(np.count_nonzero(mask))
        total_pixels = int(mask.size)
        if retained_pixels <= 0:
            self._publish_ui_record(
                operation_key="roi_crop",
                title="ROI Crop / RAW Cropper",
                status="warning",
                summary="ROI crop was not applied because the selected region is empty.",
                parameters={str(key): value for key, value in options.items()},
                results={"Retained pixels": 0, "Total pixels": total_pixels},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="empty_roi",
                        message="ROI crop produced an empty selection.",
                    ),
                ),
            )
            self._status_bar.showMessage(self._tr("ROI crop produced an empty selection."))
            return

        before = self._controller.dataset
        input_total = (
            float(np.sum(before.spectra_cube, dtype=np.float64))
            if before is not None and before.spectra_cube is not None
            else 0.0
        )
        raw_source = self._current_raw_path()
        raw_output = options.get("output_path")
        raw_export_status = "Not requested"
        raw_export_size: int | str = "-"
        issues: list[OperationIssue] = []
        started = time.monotonic()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._controller.apply_crop(mask)
            if raw_output:
                if raw_source is None:
                    raw_export_status = "Skipped"
                    issues.append(
                        OperationIssue.create(
                            severity="warning",
                            code="raw_source_missing",
                            message="No RAW source path is available for cropped RAW export.",
                        )
                    )
                else:
                    try:
                        from tof_sims_studio.core.preprocessing.raw_writer import (
                            write_cropped_raw,
                        )

                        write_cropped_raw(raw_source, raw_output, mask=mask)
                        raw_export_status = "Written"
                        raw_export_size = Path(str(raw_output)).stat().st_size
                    except Exception as exc:
                        raw_export_status = "Failed"
                        issues.append(
                            OperationIssue.create(
                                severity="warning",
                                code="cropped_raw_export_failed",
                                message=str(exc),
                                details={
                                    "Input RAW": str(raw_source),
                                    "Output RAW": str(raw_output),
                                },
                            )
                        )
        except Exception as exc:
            self._publish_failure(
                operation_key="roi_crop",
                title="ROI Crop / RAW Cropper",
                message=str(exc),
                parameters={str(key): value for key, value in options.items()},
            )
            return
        finally:
            QApplication.restoreOverrideCursor()

        after = self._controller.dataset
        output_total = (
            float(np.sum(after.spectra_cube, dtype=np.float64))
            if after is not None and after.spectra_cube is not None
            else 0.0
        )
        retained_fraction = retained_pixels / total_pixels if total_pixels else 0.0
        parameters = self._crop_parameters_for_record(options)
        record = OperationRecord.create(
            operation_key="roi_crop",
            title="ROI Crop / RAW Cropper",
            status="warning" if issues else "success",
            summary="Applied a spatial ROI crop to the current dataset state.",
            dataset=self._active_dataset_label(),
            parameters=parameters,
            results={
                "Image shape": self._volume_shape_text(mask.shape),
                "Retained pixels": retained_pixels,
                "Total pixels": total_pixels,
                "Retained fraction": retained_fraction,
                "Input total intensity": input_total,
                "Output total intensity": output_total,
                "RAW export": raw_export_status,
                "RAW output": str(raw_output or ""),
                "RAW output size (bytes)": raw_export_size,
                "Peak assignments invalidated": "Yes",
            },
            evidence_columns=("ROI", "X start", "X end", "Y start", "Y end", "Pixels"),
            evidence_rows=(
                (
                    str(parameters.get("Mode", "ROI")),
                    parameters.get("X start (px)", ""),
                    parameters.get("X end (px)", ""),
                    parameters.get("Y start (px)", ""),
                    parameters.get("Y end (px)", ""),
                    retained_pixels,
                ),
            ),
            notes=(
                "This preprocessing step created a new dataset state and cleared derived peak results.",
                "Cropped RAW export is explicit and preserves RAW structure by zeroing events outside the ROI.",
            ),
            provenance={
                "Mask source": "GUI ROI Crop / RAW Cropper",
                "In-memory algorithm": "Boolean spatial mask",
                "RAW writer status": "candidate module; explicit user-triggered export only",
            },
            issues=tuple(issues),
            duration_ms=(time.monotonic() - started) * 1000.0,
        )
        self._publish_operation(record)
        self._properties_panel.log(self._tr("ROI crop applied"))
        self._status_bar.showMessage(self._tr("ROI crop applied"))

    def _prompt_roi_crop_options(self, dataset) -> dict[str, object] | None:
        return prompt_roi_crop_options(
            self,
            dataset.image_shape,
            self._current_raw_path(),
            self._language,
        )

    @staticmethod
    def _crop_mask_from_options(dataset, options: dict[str, object]) -> np.ndarray:
        from tof_sims_studio.core.preprocessing.crop import crop_mask_from_options

        return crop_mask_from_options(dataset, options)

    @staticmethod
    def _crop_parameters_for_record(options: dict[str, object]) -> dict[str, object]:
        from tof_sims_studio.core.preprocessing.crop import crop_parameters_for_record

        return crop_parameters_for_record(options)

    # --- Analysis ---
    # --- Analysis ---

    def _on_peak_search(self) -> None:
        if not self._require_dataset():
            return
        cycle = self._current_cycle()
        min_height_fraction = 0.005
        started = time.monotonic()
        peaks = (
            self._controller.run_peak_search()
            if cycle == 0
            else self._controller.run_peak_search(
                cycle=cycle,
                min_height_fraction=min_height_fraction,
            )
        )
        if peaks:
            from types import SimpleNamespace

            detected = []
            for peak in peaks:
                mass = float(peak.get("centroid_mass", peak.get("mass", 0.0)))
                fwhm = max(0.0, float(peak.get("fwhm", 0.0)))
                detected.append(
                    SimpleNamespace(
                        mass=mass,
                        apex_mass=float(peak.get("apex_mass", peak.get("mass", mass))),
                        intensity=float(peak.get("intensity", 0.0)),
                        area=float(peak.get("area", peak.get("intensity", 0.0))),
                        fwhm_da=fwhm,
                        resolution=(mass / fwhm if fwhm > 0.0 else 0.0),
                        snr=float(peak.get("snr", 0.0)),
                    )
                )
            base = self._peak_list if self._peak_list is not None else PeakList()
            self._set_peak_list(base.merge_detected(detected))
            self._refresh_peak_list()
            self._show_main_view("spectrum")
            self._properties_panel.log(f"{self._tr('Found')} {len(peaks)} {self._tr('peaks')}")
        else:
            self._properties_panel.log(self._tr("No peaks found"))
        displayed_peaks = peaks[:500]
        evidence_rows = [
            (
                index,
                f"{float(peak.get('centroid_mass', peak.get('mass', 0.0))):.6f}",
                f"{float(peak.get('intensity', 0.0)):.6g}",
                f"{float(peak.get('area', 0.0)):.6g}",
                f"{float(peak.get('snr', 0.0)):.3f}",
                f"{float(peak.get('fwhm', 0.0)):.6f}",
            )
            for index, peak in enumerate(displayed_peaks, start=1)
        ]
        masses = [
            float(peak.get("centroid_mass", peak.get("mass", 0.0))) for peak in peaks
        ]
        notes = []
        if len(peaks) > len(displayed_peaks):
            notes.append(
                "The evidence preview is limited to the first 500 peaks; the Peaks workspace contains the complete result."
            )
        record = OperationRecord.create(
            operation_key="peak_search",
            title="Peak Search",
            status="success" if peaks else "info",
            summary=(
                "Peak detection completed and the authoritative peak list was updated."
                if peaks
                else "Peak detection completed; no peaks met the effective threshold."
            ),
            dataset=self._active_dataset_label(),
            parameters={
                "Cycle": cycle,
                "Minimum height fraction": min_height_fraction,
                "Minimum peak spacing (bins)": 10,
                "Threshold basis": "Fraction of total-spectrum maximum",
            },
            results={
                "Detected peak count": len(peaks),
                "Detected mass range": (
                    f"{min(masses):.6f}-{max(masses):.6f} m/z" if masses else "-"
                ),
                "Peak list state": "Updated",
            },
            evidence_columns=(
                "Peak #",
                "Centroid m/z",
                "Intensity",
                "Area",
                "SNR",
                "FWHM (Da)",
            ),
            evidence_rows=evidence_rows,
            notes=notes,
            provenance={
                "Algorithm": "SciPy prominence peak detection with centroid refinement",
                "Input mass calibration": (
                    str(self._last_calibration_report.get("title"))
                    if self._last_calibration_report
                    else "Vendor RAW header"
                ),
            },
            duration_ms=(time.monotonic() - started) * 1000.0,
        )
        self._publish_operation(record)
        if self._peak_list is not None:
            selected_peak_id = (
                int(self._peak_list.peaks[0].peak_id)
                if self._peak_list.peaks
                else None
            )
            self._properties_panel.show_peak_review(
                self._peak_list,
                selected_peak_id=selected_peak_id,
            )
            self._reveal_results_inspector()
        self._update_action_states()

    # --- Export ---

    def _export_image(self) -> None:
        started = time.monotonic()
        current_view = self._current_view_key()
        if current_view == "spectrum":
            figure = self._spectrum_panel.figure if self._spectrum_panel.ax.lines else None
        elif current_view == "profiles":
            figure = (
                self._depth_panel.figure
                if self._depth_panel is not None and self._depth_panel.ax.lines
                else None
            )
        else:
            figure = None
        if figure is None and current_view not in {"images", "volume"}:
            self._status_bar.showMessage(
                self._tr("Current view has no exportable image.")
            )
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            self._tr("Export Image"),
            "",
            self._tr("PNG (*.png);;TIFF (*.tiff);;All Files (*)"),
        )
        if path:
            from qtpy.QtWidgets import QApplication
            QApplication.processEvents()
            try:
                if figure is not None:
                    figure.savefig(path, dpi=180, bbox_inches="tight")
                else:
                    self._ensure_napari_canvas().screenshot(path)
                message = f"{self._tr('Exported image')}: {path}"
                self._properties_panel.log(message)
                self._status_bar.showMessage(message)
                target = Path(path)
                self._publish_operation(
                    OperationRecord.create(
                        operation_key="export_image",
                        title="Export Image",
                        status="success",
                        summary="The current scientific view was exported successfully.",
                        dataset=self._active_dataset_label(),
                        parameters={
                            "Source view": current_view,
                            "Renderer": "Matplotlib" if figure is not None else "Image viewer",
                            "DPI": 180 if figure is not None else "Viewer native",
                        },
                        results={
                            "Output file": str(target),
                            "File size (bytes)": target.stat().st_size,
                        },
                        provenance={
                            "Input mass calibration": (
                                str(self._last_calibration_report.get("title"))
                                if self._last_calibration_report
                                else "Vendor RAW header"
                            ),
                        },
                        duration_ms=(time.monotonic() - started) * 1000.0,
                    )
                )
            except Exception as e:
                message = f"{self._tr('Export failed')}: {e}"
                self._properties_panel.log(message)
                self._status_bar.showMessage(message)
                self._publish_operation(
                    OperationRecord.create(
                        operation_key="export_image",
                        title="Export Image",
                        status="error",
                        summary="Image export failed; no successful output was recorded.",
                        dataset=self._active_dataset_label(),
                        parameters={"Source view": current_view, "Requested file": path},
                        results={"Error": str(e)},
                        duration_ms=(time.monotonic() - started) * 1000.0,
                    )
                )

    def _export_spectrum(self) -> None:
        if self._spec_mass_axis is None or self._spec_intensity is None:
            self._status_bar.showMessage(self._tr("No spectrum is available to export."))
            return
        # The save dialog pumps events: capture a matching data/calibration/source
        # revision before it opens, rather than consulting a later current dataset.
        mass_axis = np.asarray(self._spec_mass_axis, dtype=float).copy()
        intensity = np.asarray(self._spec_intensity, dtype=float).copy()
        calibration = deepcopy(self._last_calibration_report)
        dataset = self.controller.dataset
        source_grid_metadata = deepcopy(dataset.metadata.raw_metadata) if dataset is not None else {}
        origin = self._enrich_operation_record(OperationRecord.create(
            operation_key="export_spectrum", title="Export Spectrum", status="info",
            summary="Preparing spectrum export.", dataset=self._active_dataset_label(),
        ))
        source_fields = ("dataset", "dataset_source", "dataset_id",
                         "input_revision_id", "output_revision_id")
        source_context = {key: getattr(origin, key) for key in source_fields}
        source_path = Path(source_context["dataset_source"]) if source_context["dataset_source"] else None
        protected_sources = [source_path] if source_path is not None else []
        if source_path is not None and source_path.suffix.lower() == ".imzml":
            # The reader's companion-file contract is the same-name .ibd file.
            protected_sources.append(source_path.with_suffix(".ibd"))
        protected_identities: set[tuple[int, int]] = set()
        source_identity_error: OSError | None = None
        for source in protected_sources:
            try:
                info = source.stat()
                protected_identities.add((info.st_dev, info.st_ino))
            except FileNotFoundError:
                pass
            except OSError as exc:
                source_identity_error = exc
        input_mass_axis = (str(calibration.get("title")) if calibration else
                           "Vendor RAW header" if source_path is not None
                           and source_path.suffix.lower() == ".raw" else "Original input mass axis")
        path, _ = QFileDialog.getSaveFileName(
            self, self._tr("Export Spectrum"), "", self._tr("CSV (*.csv);;All Files (*)")
        )
        if not path:
            return
        started = time.monotonic()
        from uuid import uuid4

        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(".csv")
        sidecar = target.with_suffix(target.suffix + ".provenance.json")
        token = uuid4().hex
        stages = {
            target: target.with_name(f".{target.name}.{token}.tmp"),
            sidecar: sidecar.with_name(f".{sidecar.name}.{token}.tmp"),
        }
        created_stages: list[Path] = []
        staged_identity: dict[Path, tuple[int, int]] = {}
        backups: dict[Path, Path] = {}
        published: list[Path] = []
        committed = False

        def validate_destination(destination: Path) -> None:
            import stat

            for candidate in (destination, *destination.parents):
                junction_check = getattr(candidate, "is_junction", None)
                is_junction = junction_check() if callable(junction_check) else False
                if junction_check is None:
                    try:
                        info = candidate.lstat()
                        # Python 3.10/3.11 expose the Windows reparse tag but
                        # do not yet provide Path.is_junction().
                        is_junction = getattr(info, "st_reparse_tag", 0) == getattr(
                            stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003,
                        )
                    except FileNotFoundError:
                        pass
                if candidate.is_symlink() or is_junction:
                    raise ValueError(self._tr("Export destination must not contain links: {path}").format(
                        path=candidate
                    ))
            if destination.exists() and not destination.is_file():
                raise ValueError(self._tr("Export destination must be a regular file: {path}").format(
                    path=destination
                ))
            for source in protected_sources:
                same_path = os.path.normcase(os.path.abspath(destination)) == os.path.normcase(
                    os.path.abspath(source)
                )
                # Fail closed if identity cannot be checked: a .csv hard link
                # can otherwise silently overwrite the original RAW/IBD asset.
                same_file = (destination.exists() and source.exists()
                             and destination.samefile(source))
                captured_file = False
                if destination.exists():
                    info = destination.stat()
                    captured_file = (info.st_dev, info.st_ino) in protected_identities
                if same_path or same_file or captured_file:
                    raise ValueError(self._tr("Export must not overwrite an input file: {path}").format(
                        path=destination
                    ))

        try:
            if source_identity_error is not None:
                raise source_identity_error
            for destination in stages:
                validate_destination(destination)
            if target.suffix.lower() != ".csv":
                raise ValueError(self._tr("Spectrum export requires a .csv filename: {path}").format(
                    path=target
                ))
            if mass_axis.size != intensity.size:
                raise ValueError("m/z and intensity arrays have different lengths")
            with stages[target].open("x", encoding="utf-8", newline="") as handle:
                created_stages.append(stages[target])
                handle.write("m_z,intensity_counts\n")
                for mass, value in zip(mass_axis, intensity, strict=True):
                    handle.write(f"{mass:.6f},{value:.6f}\n")
                handle.flush()
                os.fsync(handle.fileno())
            csv_size = stages[target].stat().st_size
            digest = hashlib.sha256()
            with stages[target].open("rb") as handle:
                for block in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(block)
            csv_hash = digest.hexdigest()
            record = OperationRecord.create(
                operation_key="export_spectrum", title="Export Spectrum", status="success",
                summary="The displayed spectrum and a machine-readable provenance sidecar were exported.",
                **source_context,
                parameters={"Mass column": "m_z", "Intensity column": "intensity_counts",
                            "Number format": "Six decimal places"},
                results={
                    "Output file": str(target), "Provenance sidecar": str(sidecar),
                    "Rows exported": int(mass_axis.size),
                    "Mass range": (f"{float(mass_axis.min()):.6f}-{float(mass_axis.max()):.6f} m/z"
                                   if mass_axis.size else "-"),
                    "File size (bytes)": csv_size, "CSV SHA256": csv_hash,
                },
                provenance={
                    "Source view": "Current displayed spectrum",
                    "Input mass calibration": input_mass_axis,
                },
                duration_ms=(time.monotonic() - started) * 1000.0,
            )
            payload = {
                "schema": "tof-sims-studio-spectrum-export-v1",
                "operation": record.to_dict(), "mass_calibration": calibration,
                "exported_csv": {"path": str(target), "sha256": csv_hash, "size_bytes": csv_size},
                "source_grid_origin": source_grid_metadata.get("imzml_coordinate_origin"),
                "source_grid_metadata": {
                    key: source_grid_metadata[key] for key in (
                        "imzml_coordinate_origin", "imzml_mode", "imzml_z_position",
                    ) if key in source_grid_metadata
                },
            }
            with stages[sidecar].open("x", encoding="utf-8", newline="\n") as handle:
                created_stages.append(stages[sidecar])
                json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            for destination, staged in stages.items():
                info = staged.stat()
                staged_identity[destination] = (info.st_dev, info.st_ino)
                validate_destination(destination)

            # Both new files are complete before touching the old pair. Retire old
            # names first so a failed publication cannot leave new counts beside an
            # old calibration file. Backups survive until commit or successful rollback.
            for destination in stages:
                validate_destination(destination)
                if destination.exists():
                    backup = destination.with_name(f".{destination.name}.{token}.bak")
                    if backup.exists() or backup.is_symlink():
                        raise FileExistsError(f"Recovery file already exists: {backup}")
                    destination.replace(backup)
                    backups[destination] = backup
            for destination, staged in stages.items():
                validate_destination(destination)
                staged.replace(destination)
                published.append(destination)
            committed = True
        except Exception as exc:
            recovery_errors = []
            # Remove only this transaction's published files, by returning them to
            # their owned stage names. Never restore old evidence beside new counts.
            for destination in reversed(published):
                try:
                    info = destination.stat(follow_symlinks=False)
                    if (info.st_dev, info.st_ino) != staged_identity[destination]:
                        raise OSError(f"Export destination changed during rollback: {destination}")
                    destination.replace(stages[destination])
                except OSError as rollback_error:
                    recovery_errors.append(str(rollback_error))
            if not recovery_errors:
                for destination, backup in list(backups.items()):
                    try:
                        if destination.exists() or destination.is_symlink():
                            raise FileExistsError(f"Cannot restore over changed output: {destination}")
                        backup.replace(destination)
                        backups.pop(destination)
                    except OSError as rollback_error:
                        recovery_errors.append(str(rollback_error))
                        break
            # Recovery reporting must still work if filesystem metadata queries
            # are failing. These paths are known backups not yet restored.
            retained = [str(backup) for backup in backups.values()]
            details = str(exc)
            if recovery_errors:
                details += "; " + "; ".join(recovery_errors)
            if retained:
                details += "\n" + self._tr("Recovery files retained: {paths}").format(
                    paths="; ".join(retained)
                )
            message = f"{self._tr('Export failed')}: {details}"
            self._properties_panel.log(message)
            self._status_bar.showMessage(message)
            self._publish_operation(
                OperationRecord.create(
                    operation_key="export_spectrum", title="Export Spectrum", status="error",
                    summary="Spectrum export failed; no successful output was recorded.",
                    **source_context,
                    parameters={"Requested file": str(target)},
                    results={"Error": str(exc), "Recovery files": retained,
                             "Recovery errors": recovery_errors, "Publication": "Not committed"},
                    duration_ms=(time.monotonic() - started) * 1000.0,
                ),
                source_context=source_context,
            )
            return
        finally:
            for staged in created_stages:
                try:
                    staged.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    logging.getLogger(__name__).warning(
                        "Spectrum export stage retained at %s: %s", staged, cleanup_error,
                    )
            if committed:
                for backup in backups.values():
                    try:
                        backup.unlink(missing_ok=True)
                    except OSError as cleanup_error:
                        logging.getLogger(__name__).warning(
                            "Previous spectrum export backup retained at %s: %s", backup, cleanup_error,
                        )
        self._publish_operation(record, source_context=source_context)
        message = f"{self._tr('Exported spectrum')}: {target}"
        self._properties_panel.log(message)
        self._status_bar.showMessage(message)

    # --- Error / progress ---

    def _export_spectrum_image(self) -> None:
        """Export the current spectrum plot (with peak annotations) as a PNG."""
        if self._spec_mass_axis is None or self._spec_intensity is None:
            self._status_bar.showMessage(self._tr("No spectrum is available to export."))
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            self._tr("Export Spectrum Image"),
            "",
            self._tr("PNG (*.png);;SVG (*.svg);;PDF (*.pdf);;All Files (*)"),
        )
        if not path:
            return
        target = Path(path)
        try:
            self._spectrum_panel.figure.savefig(
                str(target), dpi=300, bbox_inches="tight",
                facecolor=self._spectrum_panel.figure.get_facecolor(),
            )
        except Exception as exc:
            self._status_bar.showMessage(f"{self._tr('Export failed')}: {exc}")
            return
        self._status_bar.showMessage(
            self._tr("Exported image") + f": {target.name}"
        )
        self._publish_ui_record(
            operation_key="export_spectrum_image",
            title="Export Spectrum Image",
            status="success",
            summary=f"Saved the spectrum plot with annotations as {target.name}.",
            parameters={"Output file": str(target), "DPI": 300},
            results={
                "File size (bytes)": target.stat().st_size if target.exists() else 0,
            },
            provenance={"Source view": "Current displayed spectrum with annotations"},
        )

    def _on_error(self, message: str) -> None:
        stream_failure = str(message).startswith("Total spectrum streaming failed: ")
        display_message = str(message)
        if stream_failure:
            detail = str(message).removeprefix("Total spectrum streaming failed: ")
            display_message = self._tr("Total spectrum streaming failed: {detail}").format(
                detail=self._tr(detail)
            )
        was_loading = self._loading_in_progress
        if was_loading:
            self._active_path = self._loading_previous_path
            self._loading_previous_path = None
        self._loading_in_progress = False
        self._finish_task_progress()
        self._view_stack.setEnabled(True)
        self._update_window_title()
        self._properties_panel.log(f"{self._tr('Error')}: {display_message}")
        self._publish_failure(
            operation_key="stream_total_spectrum" if stream_failure else "background_task",
            title="Streamed Total Spectrum" if stream_failure else "Background Task",
            message=str(message),
        )
        self._reveal_results_inspector()
        self._status_bar.showMessage(f"{self._tr('Error')}: {display_message}")
        self._update_action_states()
        # A failed load deserves a visible, actionable dialog — not just a
        # transient status line that scrolls away while the view resets.
        if was_loading:
            failed = self._loading_failed_path
            self._loading_failed_path = None
            context = f"\n{failed}" if failed else ""
            QMessageBox.critical(
                self,
                self._tr("Could not open file"),
                self._tr(
                    "The file could not be opened:\n{detail}{context}\n\n"
                    "Check that the file is a supported format (PHI .raw, .imzML) "
                    "and is not corrupted."
                ).format(detail=message, context=context),
            )

    _loading_failed_path: str | None = None

    def _on_progress(self, current: int, total: int, message: str) -> None:
        text = str(message)
        if text.startswith("Loading "):
            text = f"{self._tr('Loading')} {text[len('Loading '):]}"
        elif text.startswith("Reading..."):
            text = f"{self._tr('Reading...')}{text[len('Reading...'):]}"
        else:
            text = self._tr(text)
        if total > 0:
            self._task_progress.setRange(0, int(total))
            self._task_progress.setValue(max(0, min(int(current), int(total))))
        else:
            self._task_progress.setRange(0, 0)
        self._task_progress.show()
        self._cancel_task_button.show()
        self._status_bar.showMessage(text)

    def _finish_task_progress(self) -> None:
        self._task_progress.hide()
        self._cancel_task_button.hide()

    def _cancel_active_task(self) -> None:
        """Cancel active background work without closing the application."""
        self._controller.cancel_active_tasks()
        self._analysis_operation_context.clear()
        for attribute in (
            "_auto_analysis_worker",
            "_depth_worker",
            "_ion_volume_worker",
            "_plugin_health_worker",
            "_cross_section_worker",
        ):
            self._retire_window_worker(attribute)
        if self._loading_in_progress:
            self._active_path = self._loading_previous_path
            self._loading_previous_path = None
        self._loading_in_progress = False
        self._finish_task_progress()
        self._view_stack.setEnabled(True)
        self._update_window_title()
        reason = self._tr("Background task cancelled")
        self._properties_panel.log(reason)
        self._publish_cancelled_operation(reason)
        self._status_bar.showMessage(reason)
        self._update_action_states()

    def _clear_layers(self) -> None:
        self._clear_viewer_layers_safely()
        self._update_action_states()

    def _clear_spectrum(self) -> None:
        self._invalidate_depth_curves()
        self._retire_window_worker("_ion_volume_worker")
        self._ion_volume_cache = None
        self._spectrum_panel.clear_spectrum()
        self._spec_mass_axis = None
        self._spec_intensity = None
        self._selected_peak_mass = None
        self._last_box_selection = None
        self._candidates = []
        self._peaks_view.set_candidate_assignment_available(False)
        self._properties_panel.clear_peak_review()
        self._update_action_states()

    def _clear_viewer_layers_safely(self) -> None:
        if self._napari_canvas is None:
            return
        try:
            self._napari_canvas.clear_layers()
        except Exception as exc:
            self._properties_panel.log(f"{self._tr('Viewer clear failed')}: {exc}")

    # --- Cleanup ---

    def _invalidate_depth_curves(self) -> None:
        """Retire requests and plotted overlays together at a source/axis boundary."""
        self._retire_window_worker("_depth_worker")
        self._depth_summary_cache = None
        self._depth_cache_key = None
        self._depth_curve_requests = []
        if self._depth_panel is not None:
            self._depth_panel.clear_spectrum()
        if hasattr(self, "_depth_curve_entries"):
            self._depth_curve_entries = []
            self._rebuild_depth_curve_table()

    def _clear_depth_overlays(self) -> None:
        """Keep the primary curve's data, annotations and replay state together."""
        had_depth_worker = self._depth_worker is not None
        self._retire_window_worker("_depth_worker")
        if had_depth_worker:
            self._finish_task_progress()
        if not self._depth_curve_requests:
            self._depth_panel.clear_overlays()
            return
        primary = self._depth_curve_requests[0]
        self._depth_panel.clear_spectrum()
        self._depth_curve_requests = []
        self._plot_depth_curve_for_peak(**primary)

    def _retire_window_worker(self, attribute: str) -> None:
        worker = getattr(self, attribute)
        if worker is None:
            return
        try:
            running = worker.isRunning()
        except RuntimeError:
            running = False
        if running:
            worker.requestInterruption()
            worker.quit()
            if worker not in self._retired_window_workers:
                self._retired_window_workers.append(worker)
        setattr(self, attribute, None)

    def _on_window_worker_finished(self) -> None:
        worker = self.sender()
        for attribute in (
            "_auto_analysis_worker",
            "_plugin_health_worker",
            "_depth_worker",
            "_ion_volume_worker",
            "_cross_section_worker",
        ):
            if getattr(self, attribute) is worker:
                setattr(self, attribute, None)
        if worker in self._retired_window_workers:
            self._retired_window_workers.remove(worker)
        if worker is not None:
            worker.deleteLater()
        self._update_action_states()

    def _stop_window_workers(self, timeout_ms: int = 1500) -> bool:
        workers = [
            self._auto_analysis_worker,
            self._plugin_health_worker,
            self._depth_worker,
            self._ion_volume_worker,
            # Omitting the cross-section worker let closeEvent accept while its
            # QThread was still streaming a RAW: the process then tore down a
            # running thread and the session state was never written.
            self._cross_section_worker,
            *self._retired_window_workers,
        ]
        workers = list(dict.fromkeys(worker for worker in workers if worker is not None))
        deadline = time.monotonic() + max(0, timeout_ms) / 1000.0
        for worker in workers:
            try:
                running = worker.isRunning()
            except RuntimeError:
                continue
            if not running:
                continue
            worker.requestInterruption()
            worker.quit()
            remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
            if remaining_ms:
                worker.wait(remaining_ms)
        for worker in workers:
            try:
                if worker.isRunning():
                    return False
            except RuntimeError:
                continue
        return True

    def closeEvent(self, event) -> None:
        if self._run_busy_in_progress:
            self._status_bar.showMessage(self._tr("Background analysis is still running"))
            event.ignore()
            return
        if self._controller.has_running_workers and not self._controller.stop_workers(1500):
            self._status_bar.showMessage(self._tr("Background analysis is still running"))
            event.ignore()
            return
        if not self._stop_window_workers(1500):
            self._status_bar.showMessage(self._tr("Background analysis is still running"))
            event.ignore()
            return
        if self._napari_canvas is not None:
            try:
                close_canvas = getattr(self._napari_canvas, "close", None)
                if callable(close_canvas):
                    close_canvas()
            except Exception as exc:
                self._properties_panel.log(f"{self._tr('Viewer close failed')}: {exc}")
        self._save_session_state()
        super().closeEvent(event)

    def _save_session_state(self) -> None:
        """Persist lightweight session state for restore on next launch."""
        if not self._persist_session_state:
            return
        self._settings.setValue("geometry", self.saveGeometry())
        self._settings.setValue("window_state", self.saveState())
        dataset = self._controller.dataset
        if dataset is not None and dataset.metadata.source_path:
            current = dataset.metadata.source_path
            self._settings.setValue("last_file", current)
            self._record_recent_file(current)
        current_view = self._view_stack.currentIndex() if hasattr(self, "_view_stack") else 0
        self._settings.setValue("last_view", current_view)
        self._settings.setValue("sputter_rate_nm_per_s", self._depth_sputter_rate_nm_per_s)
        self._settings.setValue("dead_time_ns", self._dead_time_ns)
        self._refresh_recent_files()

    def _open_settings(self) -> QSettings:
        """Return the settings store, honouring a session-state override.

        ``state_root`` / ``TOF_SIMS_STUDIO_STATE_DIR`` previously redirected only
        the workspace directory while QSettings still wrote to the real user
        profile. Anything driving the window with an override -- tests, scripted
        captures -- therefore mutated the operator's own geometry, last file and
        recent list. Scoping the settings file to the override makes the switch
        isolate the whole session.
        """
        root = self._state_root_override
        if root is None:
            configured = os.environ.get("TOF_SIMS_STUDIO_STATE_DIR", "").strip()
            root = Path(configured).expanduser().resolve() if configured else None
        if root is None:
            return QSettings(APP_NAME, APP_NAME)
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError:
            return QSettings(APP_NAME, APP_NAME)
        return QSettings(str(root / "session.ini"), QSettings.IniFormat)

    def _record_recent_file(self, path_str: str) -> None:
        """Promote *path_str* to the head of the recent list (max 8, unique).

        Recording happened only on shutdown, so a file opened during a session
        never appeared in Recent Files until the application was closed -- and a
        crash lost it entirely. Recording at open time also keeps the no-data
        page's shortcuts consistent with what the operator just did.
        """
        if not self._persist_session_state or not path_str:
            return
        recent = self._settings.value("recent_files", []) or []
        recent = [str(path_str)] + [f for f in recent if f != path_str]
        self._settings.setValue("recent_files", recent[:8])
        self._refresh_recent_files()

    def _refresh_recent_files(self) -> None:
        """Rebuild the Recent Files submenu from QSettings."""
        if not hasattr(self, "_recent_menu"):
            return
        self._recent_menu.clear()
        recent = self._settings.value("recent_files", []) or []
        # The guided no-data page mirrors the same list as one-click shortcuts.
        # It is built after the menus, so tolerate an early refresh.
        spectrum_view = getattr(self, "_spectrum_view", None)
        if spectrum_view is not None:
            spectrum_view.set_recent_files(
                [str(entry) for entry in recent if Path(str(entry)).exists()]
            )
        if not recent:
            action = self._recent_menu.addAction(self._tr("No recent files"))
            action.setEnabled(False)
            return
        from qtpy.QtWidgets import QAction

        for path_str in recent:
            path = Path(path_str)
            label = path.name if path.exists() else f"{path.name} ({self._tr('missing')})"
            act = QAction(label, self)
            act.triggered.connect(lambda _checked=False, p=path_str: self._open_recent_file(p))
            self._recent_menu.addAction(act)

    def _open_recent_file(self, path_str: str) -> None:
        """Reopen a file from the Recent Files submenu."""
        self._open_data_path(Path(path_str))

    def _restore_session_state(self) -> None:
        """Restore window geometry and reopen the last file on launch."""
        if not self._persist_session_state:
            return
        geo = self._settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        ws = self._settings.value("window_state")
        if ws is not None:
            self.restoreState(ws)
        rate = self._settings.value("sputter_rate_nm_per_s", type=float)
        if rate is not None and rate > 0:
            self._depth_sputter_rate_nm_per_s = float(rate)
        dt = self._settings.value("dead_time_ns", type=float)
        if dt is not None and dt > 0:
            self._dead_time_ns = float(dt)

