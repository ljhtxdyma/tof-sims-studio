"""Spectral-tool handlers (Go-to-Mass / Mass Calculator / Isotopes / Compound ID).

Extracted from ``MainWindow`` as a mixin to keep the god-object shrinking
without changing any call site. These methods are pure presentation and
delegation: each prompts for input, calls a ``core.annotation.tools`` function
(or the TOF-DR reference library), displays the result, and publishes an
auditable ``OperationRecord``. No analysis logic lives here.
"""
from __future__ import annotations

import numpy as np
from qtpy.QtWidgets import QInputDialog, QMessageBox

from tof_sims_studio.core.operation_record import OperationIssue
from tof_sims_studio.ui.results_dialogs import show_compound_id_results_dialog


class SpectralToolsMixin:
    """Handlers for spectral tools: Log-Y toggle, Go-to-Mass, Mass Calculator,
    Isotope overlay, and Compound ID.

    Mixed into ``MainWindow``; relies on ``self._spec_mass_axis``,
    ``self._spec_intensity``, ``self._spec_polarity``, ``self._spectrum_panel``,
    ``self._spectrum_view``, ``self._selected_peak_mass``, ``self._ui_actions``,
    ``self._properties_panel``, plus the canonical helpers (``self._tr``,
    ``self._status_bar``, ``self._publish_ui_record``, ``self._run_busy``,
    ``self._show_main_view``, ``self._language``).
    """

    def _toggle_spectrum_log(self) -> None:
        """Apply the canonical Log Y action state to the actual Matplotlib axis."""
        action = self._ui_actions.get("spectrum_log")
        enabled = bool(action is not None and action.isChecked())
        self._spectrum_view.set_log_scale(enabled)
        self._status_bar.showMessage(
            self._tr(
                "Logarithmic Y axis enabled"
                if enabled
                else "Linear Y axis enabled"
            )
        )

    def _on_toggle_spectrum_overlay(self) -> None:
        """Toggle overlay mode: when ON, opening a second RAW overlays its spectrum."""
        action = self._ui_actions.get("spectrum_overlay")
        self._spectrum_overlay_mode = bool(action is not None and action.isChecked())
        self._status_bar.showMessage(
            self._tr("Spectrum overlay mode is ON")
            if self._spectrum_overlay_mode
            else self._tr("Spectrum overlay mode is OFF")
        )

    def _on_clear_overlays(self) -> None:
        """Remove all overlay spectra, keeping the primary spectrum."""
        self._spectrum_panel.clear_overlays()
        if self._depth_panel is not None:
            self._clear_depth_overlays()
        self._status_bar.showMessage(self._tr("Overlays cleared"))

    def _on_toggle_depth_overlay(self) -> None:
        """Toggle depth-curve overlay mode: when ON, selecting a second peak
        overlays its depth curve instead of replacing the current one."""
        action = self._ui_actions.get("depth_overlay")
        self._depth_overlay_mode = bool(action is not None and action.isChecked())
        self._status_bar.showMessage(
            self._tr("Spectrum overlay mode is ON")
            if self._depth_overlay_mode
            else self._tr("Spectrum overlay mode is OFF")
        )

    def _on_go_to_mass(self) -> None:
        """Center a narrow, non-destructive spectrum view on a requested m/z."""
        if self._spec_mass_axis is None or self._spec_intensity is None:
            self._status_bar.showMessage(self._tr("Load a spectrum first."))
            return
        mass_axis = np.asarray(self._spec_mass_axis, dtype=float)
        finite_mass = mass_axis[np.isfinite(mass_axis) & (mass_axis >= 0.0)]
        if finite_mass.size < 2:
            self._status_bar.showMessage(self._tr("No valid mass range is available."))
            return
        mass_min = float(np.min(finite_mass))
        mass_max = float(np.max(finite_mass))
        if mass_max <= mass_min:
            self._status_bar.showMessage(self._tr("No valid mass range is available."))
            return

        current_left, current_right = self._spectrum_panel.ax.get_xlim()
        default_mass = float((current_left + current_right) / 2.0)
        if self._selected_peak_mass is not None:
            default_mass = float(self._selected_peak_mass)
        default_mass = min(mass_max, max(mass_min, default_mass))
        mass, accepted = QInputDialog.getDouble(
            self,
            self._tr("Go to m/z"),
            self._tr("Target mass (m/z):"),
            default_mass,
            mass_min,
            mass_max,
            4,
        )
        if not accepted:
            return

        full_span = mass_max - mass_min
        window_width = min(full_span, max(0.5, min(4.0, full_span * 0.04)))
        left = float(mass) - window_width / 2.0
        right = float(mass) + window_width / 2.0
        if left < mass_min:
            right += mass_min - left
            left = mass_min
        if right > mass_max:
            left -= right - mass_max
            right = mass_max
        left = max(mass_min, left)
        right = min(mass_max, right)
        if not self._spectrum_panel.set_view_limits(xlim=(left, right)):
            self._status_bar.showMessage(self._tr("No valid mass range is available."))
            return
        self._selected_peak_mass = float(mass)
        self._show_main_view("spectrum")
        self._status_bar.showMessage(
            self._tr("Spectrum centered at m/z {mass:.4f}").format(mass=mass)
        )

    def _on_mass_calculator(self) -> None:
        """Formula -> exact mass + composition (Mass Calculator tool)."""
        from tof_sims_studio.core.annotation.tools import mass_calculator

        text, ok = QInputDialog.getText(
            self,
            self._tr("Mass Calculator"),
            self._tr("Enter a chemical formula (e.g. C2H5O, SiO2, Ga):"),
        )
        if not ok or not text.strip():
            return
        try:
            result = mass_calculator(text)
        except ValueError as exc:
            QMessageBox.warning(self, self._tr("Mass Calculator"), str(exc))
            self._publish_ui_record(
                operation_key="mass_calculator",
                title="Mass Calculator",
                status="warning",
                summary="Formula mass could not be calculated from the provided input.",
                parameters={"Formula input": text},
                results={"Error": str(exc)},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="formula_parse_failed",
                        message=str(exc),
                    ),
                ),
            )
            return
        composition = "  ".join(f"{el}{count}" for el, count in result.composition.items())
        QMessageBox.information(
            self,
            self._tr("Mass Calculator"),
            f"{result.formula}\n\n"
            f"{self._tr('Composition')}: {composition}\n"
            f"{self._tr('Exact mass')}: {result.exact_mass:.4f} u",
        )
        self._publish_ui_record(
            operation_key="mass_calculator",
            title="Mass Calculator",
            status="success",
            summary=f"Calculated exact mass for {result.formula}.",
            parameters={"Formula": result.formula},
            results={
                "Exact mass": float(result.exact_mass),
                "Composition": dict(result.composition),
            },
            provenance={"Algorithm": "Monoisotopic formula mass calculator"},
        )

    def _on_isotopes_tool(self) -> None:
        """Overlay the natural isotope pattern of a formula on the spectrum."""
        from tof_sims_studio.core.annotation.tools import isotope_overlay

        if self._spec_mass_axis is None or self._spec_intensity is None:
            self._status_bar.showMessage(self._tr("Load and annotate a spectrum first."))
            return
        text, ok = QInputDialog.getText(
            self,
            self._tr("Isotopes"),
            self._tr("Enter a chemical formula to overlay (e.g. Ga, SiO2):"),
        )
        if not ok or not text.strip():
            return
        try:
            markers = isotope_overlay(text)
        except ValueError as exc:
            QMessageBox.warning(self, self._tr("Isotopes"), str(exc))
            self._publish_ui_record(
                operation_key="isotope_overlay",
                title="Isotope Overlay",
                status="warning",
                summary="Isotope overlay could not be calculated from the provided formula.",
                parameters={"Formula input": text},
                results={"Error": str(exc)},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="formula_parse_failed",
                        message=str(exc),
                    ),
                ),
            )
            return
        self._spectrum_panel.overlay_isotopes(markers)
        self._show_main_view("spectrum")
        self._status_bar.showMessage(
            self._tr("Isotope pattern overlaid: {n} peak(s)").format(n=len(markers))
        )
        self._publish_ui_record(
            operation_key="isotope_overlay",
            title="Isotope Overlay",
            status="success",
            summary=f"Overlayed {len(markers)} isotope marker(s) for {text.strip()}.",
            parameters={"Formula": text.strip(), "Minimum relative intensity": 0.01},
            results={"Markers": len(markers)},
            evidence_columns=("Marker", "Mass (m/z)", "Relative intensity"),
            evidence_rows=tuple(
                (
                    marker.label,
                    f"{float(marker.mass):.6f}",
                    f"{float(marker.relative_intensity):.6f}",
                )
                for marker in markers
            ),
            provenance={"Algorithm": "Natural isotope pattern overlay"},
        )

    def _on_compound_id(self) -> None:
        """Match the displayed spectrum against the reference library (Compound ID)."""
        from tof_sims_studio.core.annotation.tools import compound_id_matches
        from tof_sims_studio.core.annotation.tofdr_reference import (
            reference_library_summary,
        )

        if self._spec_mass_axis is None or self._spec_intensity is None:
            self._status_bar.showMessage(self._tr("Load and annotate a spectrum first."))
            return
        library = reference_library_summary()
        if not library.get("available"):
            message = self._tr(
                "TOF-DR reference library is unavailable. Configure TOF_DR_HOME "
                "or install the library before running Compound ID."
            )
            self._properties_panel.log(message)
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="compound_id",
                title="Compound ID",
                status="warning",
                summary="Reference-spectrum matching could not run because the TOF-DR library is unavailable.",
                parameters={"Polarity": self._spec_polarity},
                results={str(key): value for key, value in library.items()},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="reference_library_unavailable",
                        message="TOF-DR reference library is unavailable.",
                    ),
                ),
                provenance={"Reference source": "TOF-DR reference library"},
            )
            QMessageBox.information(self, self._tr("Compound ID"), message)
            return
        matches = self._run_busy(
            self._tr("Searching reference spectra..."),
            lambda: compound_id_matches(
                self._spec_mass_axis,
                self._spec_intensity,
                polarity=self._spec_polarity,
                top_n=10,
            ),
            error_title="Compound ID",
            fail_message="Compound ID failed",
            operation_key="compound_id",
            failure_parameters={"Polarity": self._spec_polarity, "Top N": 10},
        )
        if matches is None:
            return
        self._show_compound_id_results(matches)

    def _show_compound_id_results(self, matches) -> None:
        self._status_bar.showMessage(self._tr("Compound ID complete"))
        evidence_rows = tuple(
            (
                rank,
                str(match.identifier),
                f"{float(match.score):.6f}",
                int(match.matched_peak_count),
                str(match.comment),
            )
            for rank, match in enumerate(matches, start=1)
        )
        self._publish_ui_record(
            operation_key="compound_id",
            title="Compound ID",
            status="success" if evidence_rows else "warning",
            summary=(
                f"Matched {len(evidence_rows)} reference spectrum candidate(s)."
                if evidence_rows
                else "No reference spectrum matches were found."
            ),
            parameters={"Polarity": self._spec_polarity, "Top N": 10},
            results={"Matches": len(evidence_rows)},
            evidence_columns=("Rank", "Identifier", "Score", "Matched peaks", "Description"),
            evidence_rows=evidence_rows,
            provenance={"Reference source": "TOF-DR reference library"},
        )
        show_compound_id_results_dialog(self, matches, self._language)
