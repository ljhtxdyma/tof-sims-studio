"""Peak-table curation handlers (moved out of MainWindow).

Authoritative PeakList edits, undo/redo history, candidate ranking
and peak-driven selection/navigation. Scientific detection and
formula ranking stay in the core/pipeline layers.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
from pathlib import Path

import numpy as np
from qtpy.QtCore import Qt
from qtpy.QtGui import QColor
from qtpy.QtWidgets import QMessageBox, QTableWidgetItem

from tof_sims_studio.core.operation_record import OperationRecord
from tof_sims_studio.core.peak_edit_history import PeakEditHistory
from tof_sims_studio.core.peaklist import Peak, PeakList


class PeakHandlersMixin:
    """Mixin for ``MainWindow``; relies on its widget and controller state."""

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
