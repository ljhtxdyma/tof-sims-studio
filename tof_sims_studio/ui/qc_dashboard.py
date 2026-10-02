"""QC / provenance dashboard widget.

A pure-presentation widget that surfaces the QC JSON the pipeline writes under
each result package (``qc/peak_annotation.json``, ``qc/qc_summary.json``,
``qc/reference_comparison.json``). Data arrives via ``set_qc_report``; the
widget performs no IO and no analysis. Modeled on ``PlatformDashboardWidget``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from qtpy.QtGui import QBrush, QColor
from qtpy.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tof_sims_studio.ui import i18n

# Calibration RMS ppm -> reinforcement color. The numeric value is always shown
# as the cell text; color is reinforcement only (never color-only).
_GREEN = QColor("#2e7d32")
_AMBER = QColor("#b26a00")
_RED = QColor("#c62828")
_NEUTRAL = QColor("#64748b")


def _as_mapping(value: object) -> Mapping[str, object]:
    """Return mapping-shaped QC data without trusting deserialized JSON."""

    return value if isinstance(value, Mapping) else {}


def _mapping_rows(value: object) -> list[Mapping[str, object]]:
    """Return valid row mappings while rejecting strings and malformed rows."""

    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    return [row for row in value if isinstance(row, Mapping)]


def _finite_float(value: object) -> float | None:
    """Coerce a reported number, treating booleans/NaN/Inf as not reported."""

    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _reported_text(value: object, fallback: str) -> str:
    """Format a scalar without displaying serialization sentinels as evidence."""

    if value is None:
        return fallback
    text = str(value).strip()
    if not text or text.casefold() in {
        "none",
        "null",
        "nan",
        "inf",
        "+inf",
        "-inf",
        "infinity",
        "+infinity",
        "-infinity",
    }:
        return fallback
    return text


def _number_text(value: object, decimals: int, fallback: str) -> str:
    number = _finite_float(value)
    return fallback if number is None else f"{number:.{decimals}f}"


def _reported_bool(value: object) -> bool | None:
    """Recognise explicit boolean evidence; do not coerce unknown values false."""

    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = _finite_float(value)
        if number == 1.0:
            return True
        if number == 0.0:
            return False
        return None
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"true", "yes", "pass", "passed", "ok", "1"}:
            return True
        if normalized in {"false", "no", "fail", "failed", "0"}:
            return False
    return None


def _status_color(status: str) -> QColor:
    normalized = status.strip().casefold()
    if normalized in {"pass", "passed", "ok", "success", "applied"}:
        return _GREEN
    if normalized in {"fail", "failed", "error", "invalid"}:
        return _RED
    if normalized in {"warning", "warn", "partial"}:
        return _AMBER
    return _NEUTRAL


def _rms_color(ppm: float) -> QColor:
    if ppm <= 10:
        return _GREEN
    if ppm <= 50:
        return _AMBER
    return _RED


def _bool_color(value: bool) -> QColor:
    return _GREEN if value else _RED


class QCDashboardWidget(QWidget):
    """Dashboard showing annotation / intake / reference QC for a result."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._language: str = "en"
        self._status_label_source: str = ""
        self._report: dict[str, object] = {}
        self._rms_value_item: QTableWidgetItem | None = None
        self._build_ui()
        # Render the initial state as compact placeholders.  Merely setting
        # rowCount(0) leaves QTableWidget's large size hint in the layout.
        self.retranslate_ui(self._language)

    # --- construction ------------------------------------------------------

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(6)

        # Header: title + status label.
        header = QHBoxLayout()
        self._title_label = QLabel("QC Report")
        self._title_label.setObjectName("DashboardPageTitle")
        self._status_label = QLabel("")
        self._status_label.setObjectName("DashboardStatus")
        header.addWidget(self._title_label)
        header.addStretch(1)
        header.addWidget(self._status_label)
        outer.addLayout(header)

        # Scrollable body of three sections.
        scroll = QScrollArea()
        scroll.setObjectName("DashboardScrollArea")
        scroll.setWidgetResizable(True)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(10)

        # Section 1: Annotation QC.
        self._annotation_frame, ann_layout, self._annotation_header = self._make_section(
            "Annotation QC"
        )
        self._annotation_placeholder = QLabel("Not available")
        ann_layout.addWidget(self._annotation_placeholder)
        self._calibration_table = self._make_table(
            [
                "Status",
                "Model",
                "Sqrt Slope",
                "Sqrt Intercept",
                "RMS Residual (Da)",
                "RMS Residual (ppm)",
                "Maximum Residual (Da)",
                "Maximum Residual (ppm)",
                "Matched Locks",
                "Excluded Locks",
            ]
        )
        self._calibration_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeToContents
        )
        ann_layout.addWidget(self._calibration_table)
        self._calibration_references_label = QLabel("Calibration References")
        ann_layout.addWidget(self._calibration_references_label)
        self._calibration_references_table = self._make_table(
            [
                "Label",
                "Observed Mass",
                "Exact Mass",
                "Residual (Da)",
                "Residual (ppm)",
                "Used in Fit",
                "Exclusion Reason",
            ]
        )
        self._calibration_references_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeToContents
        )
        self._calibration_references_table.horizontalHeader().setStretchLastSection(True)
        ann_layout.addWidget(self._calibration_references_table)
        # Compatibility alias for integrations that inspected the former
        # excluded-only table. It now contains the complete calibration chain.
        self._excluded_table = self._calibration_references_table
        self._confidence_label = QLabel("Confidence Distribution")
        ann_layout.addWidget(self._confidence_label)
        self._confidence_table = self._make_table(["Label", "Count"], rows=0)
        ann_layout.addWidget(self._confidence_table)
        self._peaks_label = QLabel("Peak Count")
        ann_layout.addWidget(self._peaks_label)
        self._peaks_text = QLabel("")
        ann_layout.addWidget(self._peaks_text)
        self._notes_label = QLabel("")
        self._notes_label.setWordWrap(True)
        ann_layout.addWidget(self._notes_label)
        self._annotation_content = (
            self._calibration_table,
            self._calibration_references_label,
            self._calibration_references_table,
            self._confidence_label,
            self._confidence_table,
            self._peaks_label,
            self._peaks_text,
            self._notes_label,
        )
        body_layout.addWidget(self._annotation_frame)

        # Section 2: Intake QC.
        self._intake_frame, intake_layout, self._intake_header = self._make_section("Intake QC")
        self._intake_placeholder = QLabel("Not available")
        intake_layout.addWidget(self._intake_placeholder)
        self._intake_table = self._make_table(
            [
                "Header Integrity",
                "Record Alignment",
                "Valid Event Fraction",
                "Polarity",
                "Data Type",
            ]
        )
        intake_layout.addWidget(self._intake_table)
        self._intake_warnings_label = QLabel("")
        self._intake_warnings_label.setWordWrap(True)
        intake_layout.addWidget(self._intake_warnings_label)
        self._intake_content = (self._intake_table, self._intake_warnings_label)
        body_layout.addWidget(self._intake_frame)

        # Section 3: Reference comparison.
        self._reference_frame, ref_layout, self._reference_header = self._make_section(
            "Reference Comparison"
        )
        self._reference_placeholder = QLabel("Not available")
        ref_layout.addWidget(self._reference_placeholder)
        self._reference_table = self._make_table(["Metric", "Status", "Value", "Threshold"], rows=0)
        ref_layout.addWidget(self._reference_table)
        self._reference_content = (self._reference_table,)
        body_layout.addWidget(self._reference_frame)
        body_layout.addStretch(1)

        scroll.setWidget(body)
        outer.addWidget(scroll, stretch=1)

    def _make_section(self, title_source: str) -> tuple[QFrame, QVBoxLayout, QLabel]:
        frame = QFrame()
        frame.setObjectName("DashboardSection")
        frame.setFrameShape(QFrame.StyledPanel)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)
        header = QLabel(title_source)
        header.setObjectName("SectionTitle")
        layout.addWidget(header)
        return frame, layout, header

    def _make_table(self, headers: list[str], rows: int = 0) -> QTableWidget:
        table = QTableWidget(rows, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(30)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.horizontalHeader().setMinimumHeight(34)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        return table

    # --- public setter -----------------------------------------------------

    def has_report(self) -> bool:
        """True once any QC section (annotation/intake/reference) is loaded.

        Used so a live interactive calibration only seeds an empty dashboard
        and never overwrites a result-package report."""
        return any(
            _as_mapping(self._report.get(key))
            for key in ("annotation", "intake", "reference")
        )

    def set_qc_report(self, report: Mapping[str, object] | None) -> None:
        self._report = dict(report) if isinstance(report, Mapping) else {}
        self._render_annotation(self._language)
        self._render_intake(self._language)
        self._render_reference(self._language)
        # Status reflects which sections actually loaded.
        if _as_mapping(self._report.get("annotation")):
            self.set_status_message("Annotation QC loaded")
        elif _as_mapping(self._report.get("intake")):
            self.set_status_message("Intake QC")
        else:
            self.set_status_message("")

    def set_status_message(self, message: str) -> None:
        self._status_label_source = message
        self._status_label.setText(i18n.translate(message, self._language))

    @staticmethod
    def _set_widgets_visible(widgets: tuple[QWidget, ...], visible: bool) -> None:
        for widget in widgets:
            widget.setVisible(visible)

    def _placeholder_text(self, source: str) -> str:
        return i18n.translate(source, self._language)

    def _show_placeholder(self, label: QLabel, source: str) -> None:
        label.setText(self._placeholder_text(source))
        label.show()

    def _bool_item(self, value: object, language: str) -> QTableWidgetItem:
        reported = _reported_bool(value)
        if reported is None:
            item = QTableWidgetItem(i18n.translate("Unknown", language))
            item.setForeground(QBrush(_NEUTRAL))
            return item
        item = QTableWidgetItem(str(reported))
        item.setForeground(QBrush(_bool_color(reported)))
        return item

    # --- renderers ---------------------------------------------------------

    def _render_annotation(self, language: str) -> None:
        ann = _as_mapping(self._report.get("annotation"))
        self._set_widgets_visible(self._annotation_content, False)
        self._calibration_table.setRowCount(0)
        self._calibration_references_table.setRowCount(0)
        self._confidence_table.setRowCount(0)
        self._peaks_text.clear()
        self._notes_label.clear()
        self._rms_value_item = None
        if not ann:
            self._show_placeholder(self._annotation_placeholder, "Not available")
            return

        self._annotation_placeholder.hide()
        rendered = False
        not_reported = i18n.translate("Not reported", language)

        # Calibration evidence is independent from the rest of annotation QC.
        cal = _as_mapping(ann.get("mass_calibration"))
        if cal:
            rendered = True
            matched = _mapping_rows(cal.get("matched_locks"))
            excluded = _mapping_rows(cal.get("excluded_locks"))
            cal_table = self._calibration_table
            cal_table.show()
            cal_table.setRowCount(1)
            rms_ppm = _finite_float(cal.get("rms_residual_ppm"))
            rms_item = QTableWidgetItem(not_reported if rms_ppm is None else f"{rms_ppm:.2f}")
            rms_item.setForeground(QBrush(_NEUTRAL if rms_ppm is None else _rms_color(rms_ppm)))
            self._rms_value_item = rms_item
            status = _reported_text(cal.get("status"), not_reported)
            status_item = QTableWidgetItem(status)
            status_item.setForeground(QBrush(_status_color(status)))
            cal_table.setItem(0, 0, status_item)
            cal_table.setItem(
                0, 1, QTableWidgetItem(_reported_text(cal.get("model"), not_reported))
            )
            cal_table.setItem(
                0, 2, QTableWidgetItem(_number_text(cal.get("sqrt_slope"), 9, not_reported))
            )
            cal_table.setItem(
                0, 3, QTableWidgetItem(_number_text(cal.get("sqrt_intercept"), 9, not_reported))
            )
            cal_table.setItem(
                0, 4, QTableWidgetItem(_number_text(cal.get("rms_residual_da"), 6, not_reported))
            )
            cal_table.setItem(0, 5, rms_item)
            cal_table.setItem(
                0,
                6,
                QTableWidgetItem(_number_text(cal.get("max_abs_residual_da"), 6, not_reported)),
            )
            max_ppm = _finite_float(cal.get("max_abs_residual_ppm"))
            if max_ppm is None:
                matched_residuals = [
                    residual
                    for lock in matched
                    if (residual := _finite_float(lock.get("fit_residual_ppm"))) is not None
                ]
                if matched_residuals:
                    max_ppm = max(abs(residual) for residual in matched_residuals)
            max_ppm_item = QTableWidgetItem(
                not_reported if max_ppm is None else f"{max_ppm:.2f}"
            )
            max_ppm_item.setForeground(
                QBrush(_NEUTRAL if max_ppm is None else _rms_color(max_ppm))
            )
            cal_table.setItem(0, 7, max_ppm_item)
            matched_count = cal.get("matched_lock_count")
            if matched_count is None and matched:
                matched_count = len(matched)
            cal_table.setItem(
                0,
                8,
                QTableWidgetItem(_reported_text(matched_count, not_reported)),
            )
            excluded_count = cal.get("excluded_lock_count")
            if excluded_count is None and excluded:
                excluded_count = len(excluded)
            cal_table.setItem(
                0,
                9,
                QTableWidgetItem(_reported_text(excluded_count, not_reported)),
            )

            # One evidence table keeps fitted and rejected anchors together so
            # a reviewer can reconstruct exactly what shaped the calibration.
            reference_rows = [(True, lock) for lock in matched] + [
                (False, lock) for lock in excluded
            ]
            if reference_rows:
                self._calibration_references_label.show()
                references_table = self._calibration_references_table
                references_table.show()
                references_table.setRowCount(len(reference_rows))
                for row, (used, lock) in enumerate(reference_rows):
                    references_table.setItem(
                        row,
                        0,
                        QTableWidgetItem(_reported_text(lock.get("label"), not_reported)),
                    )
                    references_table.setItem(
                        row,
                        1,
                        QTableWidgetItem(_number_text(lock.get("observed_mass"), 4, not_reported)),
                    )
                    references_table.setItem(
                        row,
                        2,
                        QTableWidgetItem(_number_text(lock.get("exact_mass"), 4, not_reported)),
                    )
                    references_table.setItem(
                        row,
                        3,
                        QTableWidgetItem(_number_text(lock.get("fit_residual_da"), 6, not_reported)),
                    )
                    references_table.setItem(
                        row,
                        4,
                        QTableWidgetItem(
                            _number_text(lock.get("fit_residual_ppm"), 2, not_reported)
                        ),
                    )
                    used_item = QTableWidgetItem(
                        i18n.translate("Used" if used else "Excluded", language)
                    )
                    used_item.setForeground(QBrush(_GREEN if used else _AMBER))
                    references_table.setItem(row, 5, used_item)
                    reason = (
                        "\u2014"
                        if used
                        else _reported_text(lock.get("reason"), not_reported)
                    )
                    references_table.setItem(row, 6, QTableWidgetItem(reason))

        # Confidence distribution (grades are arbitrary keys, e.g. A/B/C/D).
        counts = _as_mapping(ann.get("confidence_counts"))
        if counts:
            rendered = True
            self._confidence_label.show()
            conf_table = self._confidence_table
            conf_table.show()
            ordered_counts = sorted(counts.items(), key=lambda pair: str(pair[0]))
            conf_table.setRowCount(len(ordered_counts))
            for row, (grade, count) in enumerate(ordered_counts):
                conf_table.setItem(row, 0, QTableWidgetItem(_reported_text(grade, not_reported)))
                conf_table.setItem(row, 1, QTableWidgetItem(_reported_text(count, not_reported)))

        # Peak summary appears only when at least one summary field was reported.
        summary_keys = ("peak_count", "unmatched_peak_count", "mass_bin_width_da")
        if any(key in ann and _reported_text(ann.get(key), "") for key in summary_keys):
            rendered = True
            self._peaks_label.show()
            self._peaks_text.show()
            peak_count = _reported_text(ann.get("peak_count"), not_reported)
            unmatched = _reported_text(ann.get("unmatched_peak_count"), not_reported)
            bin_width = _reported_text(ann.get("mass_bin_width_da"), not_reported)
            self._peaks_text.setText(
                f"{i18n.translate('Peak Count', language)}: {peak_count}    "
                f"{i18n.translate('Unmatched Peaks', language)}: {unmatched}    "
                f"{i18n.translate('Mass Bin Width (Da)', language)}: {bin_width}"
            )

        notes_value = ann.get("notes")
        if isinstance(notes_value, str):
            note_values: Sequence[object] = (notes_value,)
        elif isinstance(notes_value, Sequence):
            note_values = notes_value
        else:
            note_values = ()
        notes = [_reported_text(note, "") for note in note_values]
        notes = [note for note in notes if note]
        if notes:
            rendered = True
            self._notes_label.show()
            self._notes_label.setText("\n".join(f"• {note}" for note in notes))

        if not rendered:
            self._show_placeholder(self._annotation_placeholder, "Not reported")

    def _render_intake(self, language: str) -> None:
        intake = _as_mapping(self._report.get("intake"))
        self._set_widgets_visible(self._intake_content, False)
        self._intake_table.setRowCount(0)
        self._intake_warnings_label.clear()
        if not intake:
            self._show_placeholder(self._intake_placeholder, "Not available")
            return

        self._intake_placeholder.hide()
        rendered = False
        not_reported = i18n.translate("Not reported", language)
        checks = _as_mapping(intake.get("checks"))
        metadata = _as_mapping(intake.get("metadata"))
        has_table_data = bool(checks or metadata) or any(
            key in intake for key in ("data_type", "polarity")
        )
        if has_table_data:
            rendered = True
            table = self._intake_table
            table.show()
            table.setRowCount(1)
            table.setItem(0, 0, self._bool_item(checks.get("header_ok"), language))
            table.setItem(0, 1, self._bool_item(checks.get("record_alignment_ok"), language))
            table.setItem(
                0,
                2,
                QTableWidgetItem(_number_text(checks.get("valid_event_fraction"), 4, not_reported)),
            )
            polarity = metadata.get("polarity", intake.get("polarity"))
            data_type = intake.get("data_type", metadata.get("data_type"))
            table.setItem(0, 3, QTableWidgetItem(_reported_text(polarity, not_reported)))
            table.setItem(0, 4, QTableWidgetItem(_reported_text(data_type, not_reported)))

        warnings_value = intake.get("warnings")
        if isinstance(warnings_value, str):
            warning_values: Sequence[object] = (warnings_value,)
        elif isinstance(warnings_value, Sequence):
            warning_values = warnings_value
        else:
            warning_values = ()
        warnings = [_reported_text(warning, "") for warning in warning_values]
        warnings = [warning for warning in warnings if warning]
        if warnings:
            rendered = True
            self._intake_warnings_label.show()
            self._intake_warnings_label.setText(
                f"{i18n.translate('Warnings', language)}:\n"
                + "\n".join(f"• {warning}" for warning in warnings)
            )

        if not rendered:
            self._show_placeholder(self._intake_placeholder, "Not reported")

    def _render_reference(self, language: str) -> None:
        ref = _as_mapping(self._report.get("reference"))
        self._set_widgets_visible(self._reference_content, False)
        self._reference_table.setRowCount(0)
        if not ref:
            self._show_placeholder(self._reference_placeholder, "Not available")
            return

        metrics = _mapping_rows(ref.get("metrics"))
        if not metrics:
            self._show_placeholder(self._reference_placeholder, "Not reported")
            return
        self._reference_placeholder.hide()

        not_reported = i18n.translate("Not reported", language)
        table = self._reference_table
        table.show()
        table.setRowCount(len(metrics))
        for row, metric in enumerate(metrics):
            table.setItem(
                row, 0, QTableWidgetItem(_reported_text(metric.get("name"), not_reported))
            )
            status = _reported_text(metric.get("status"), not_reported)
            status_item = QTableWidgetItem(status)
            status_item.setForeground(QBrush(_status_color(status)))
            table.setItem(row, 1, status_item)
            table.setItem(
                row,
                2,
                QTableWidgetItem(_number_text(metric.get("value"), 4, not_reported)),
            )
            table.setItem(
                row,
                3,
                QTableWidgetItem(_number_text(metric.get("threshold"), 4, not_reported)),
            )

    # --- i18n --------------------------------------------------------------

    def retranslate_ui(self, language: str = "en") -> None:
        self._language = language
        self._title_label.setText(i18n.translate("QC Report", language))
        self._status_label.setText(i18n.translate(self._status_label_source, language))
        # All three section headers + sub-labels.
        self._annotation_header.setText(i18n.translate("Annotation QC", language))
        self._intake_header.setText(i18n.translate("Intake QC", language))
        self._reference_header.setText(i18n.translate("Reference Comparison", language))
        self._confidence_label.setText(i18n.translate("Confidence Distribution", language))
        self._peaks_label.setText(i18n.translate("Peak Count", language))
        self._calibration_references_label.setText(
            i18n.translate("Calibration References", language)
        )
        # Table headers.
        self._calibration_table.setHorizontalHeaderLabels(
            [
                i18n.translate(h, language)
                for h in (
                    "Status",
                    "Model",
                    "Sqrt Slope",
                    "Sqrt Intercept",
                    "RMS Residual (Da)",
                    "RMS Residual (ppm)",
                    "Maximum Residual (Da)",
                    "Maximum Residual (ppm)",
                    "Matched Locks",
                    "Excluded Locks",
                )
            ]
        )
        self._calibration_references_table.setHorizontalHeaderLabels(
            [
                i18n.translate(h, language)
                for h in (
                    "Label",
                    "Observed Mass",
                    "Exact Mass",
                    "Residual (Da)",
                    "Residual (ppm)",
                    "Used in Fit",
                    "Exclusion Reason",
                )
            ]
        )
        self._confidence_table.setHorizontalHeaderLabels(
            [i18n.translate(h, language) for h in ("Label", "Count")]
        )
        self._intake_table.setHorizontalHeaderLabels(
            [
                i18n.translate(h, language)
                for h in (
                    "Header Integrity",
                    "Record Alignment",
                    "Valid Event Fraction",
                    "Polarity",
                    "Data Type",
                )
            ]
        )
        self._reference_table.setHorizontalHeaderLabels(
            [i18n.translate(h, language) for h in ("Metric", "Status", "Value", "Threshold")]
        )
        # Re-render rows (placeholders / inline labels follow the new language).
        self._render_annotation(language)
        self._render_intake(language)
        self._render_reference(language)
