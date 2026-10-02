"""Multivariate-analysis handlers (PCA / K-Means / MCR-ALS).

Extracted from ``MainWindow`` as a mixin to keep the god-object shrinking
without changing any call site. These methods are pure presentation and
delegation: each opens a parameter dialog, dispatches to the controller's
background analysis, and on completion publishes an auditable OperationRecord
plus renders the result layers in napari. No analysis logic lives here.
"""
from __future__ import annotations

import time

import numpy as np
from qtpy.QtWidgets import QDialog

from tof_sims_studio.core.operation_record import OperationRecord
from tof_sims_studio.ui.analysis_params_dialog import AnalysisParamsDialog


class MultivariateMixin:
    """Handlers for PCA / K-Means / MCR-ALS multivariate analysis.

    Mixed into ``MainWindow``; relies on ``self._controller``,
    ``self._require_dataset``, ``self._current_cycle``,
    ``self._analysis_operation_context``, ``self._spec_mass_axis``,
    ``self._active_dataset_label``, ``self._image_layer_calibration``,
    plus the canonical helpers (``self._tr``, ``self._status_bar``,
    ``self._publish_operation``, ``self._show_main_view``,
    ``self._ensure_napari_canvas``, ``self._log_viewer_unavailable``,
    ``self._update_action_states``, ``self._properties_panel``,
    ``self._language``).
    """

    def _on_pca_dialog(self) -> None:
        if not self._require_dataset():
            return
        dialog = AnalysisParamsDialog(
            self,
            "PCA",
            n_components=5,
            language=self._language,
        )
        if dialog.exec() == QDialog.Accepted:
            cycle = self._current_cycle()
            self._analysis_operation_context["PCA"] = {
                "started": time.monotonic(),
                "parameters": {
                    "Components": dialog.n_components,
                    "Cycle": cycle,
                    "Poisson scaling": "Yes",
                    "Pixel standardization": "No",
                },
            }
            self._controller.run_pca_analysis(
                n_components=dialog.n_components,
                cycle=cycle,
            )
            self._status_bar.showMessage(self._tr("Running PCA..."))

    def _on_kmeans_dialog(self) -> None:
        if not self._require_dataset():
            return
        dialog = AnalysisParamsDialog(
            self,
            "K-Means",
            n_components=5,
            language=self._language,
        )
        if dialog.exec() == QDialog.Accepted:
            cycle = self._current_cycle()
            self._analysis_operation_context["KMeans"] = {
                "started": time.monotonic(),
                "parameters": {
                    "Clusters": dialog.n_components,
                    "Cycle": cycle,
                    "Per-pixel TIC normalization": "Yes",
                    "Maximum iterations": 300,
                    "Random seed": 42,
                },
            }
            self._controller.run_kmeans_analysis(
                n_clusters=dialog.n_components,
                cycle=cycle,
            )
            self._status_bar.showMessage(self._tr("Running K-Means..."))

    def _on_mcr_dialog(self) -> None:
        if not self._require_dataset():
            return
        dialog = AnalysisParamsDialog(
            self,
            "MCR-ALS",
            n_components=3,
            language=self._language,
        )
        if dialog.exec() == QDialog.Accepted:
            cycle = self._current_cycle()
            self._analysis_operation_context["MCR"] = {
                "started": time.monotonic(),
                "parameters": {
                    "Components": dialog.n_components,
                    "Cycle": cycle,
                    "Maximum iterations": 300,
                    "Tolerance": 1.0e-4,
                    "Non-negative constraints": "Yes",
                },
            }
            self._controller.run_mcr_analysis(
                n_components=dialog.n_components,
                cycle=cycle,
            )
            self._status_bar.showMessage(self._tr("Running MCR-ALS..."))

    def _on_analysis_complete(self, name: str, result) -> None:
        context = self._analysis_operation_context.pop(name, {})
        parameters = dict(context.get("parameters", {}))
        started = context.get("started")
        duration_ms = (
            (time.monotonic() - float(started)) * 1000.0
            if isinstance(started, (int, float))
            else None
        )
        if result is None:
            self._publish_operation(
                OperationRecord.create(
                    operation_key=name.lower(),
                    title=name,
                    status="error",
                    summary="The analysis did not return a result.",
                    dataset=self._active_dataset_label(),
                    parameters=parameters,
                    results={"Result status": "Failed"},
                    provenance={"Execution": "Background analysis worker"},
                    duration_ms=duration_ms,
                )
            )
            self._status_bar.showMessage(f"{name} {self._tr('analysis failed')}")
            return

        evidence_columns: tuple[str, ...] = ()
        evidence_rows: list[tuple[object, ...]] = []
        results: dict[str, object] = {}
        provenance: dict[str, object] = {"Execution": "Background analysis worker"}
        if name == "PCA":
            ratios = np.asarray(result.explained_variance_ratio, dtype=float)
            evidence_columns = ("Component", "Explained variance (%)")
            evidence_rows = [
                (f"PC{index}", f"{ratio * 100.0:.4f}")
                for index, ratio in enumerate(ratios, start=1)
            ]
            results = {
                "Returned components": int(result.scores.shape[-1]),
                "Total explained variance (%)": float(ratios.sum() * 100.0),
                "Score image shape": " x ".join(str(value) for value in result.scores.shape),
            }
            provenance["Algorithm"] = "PCA with Poisson scaling"
        elif name == "KMeans":
            labels, counts = np.unique(np.asarray(result.labels), return_counts=True)
            evidence_columns = ("Cluster", "Pixel count")
            evidence_rows = [
                (int(label), int(count)) for label, count in zip(labels, counts, strict=True)
            ]
            results = {
                "Returned clusters": int(result.n_clusters),
                "Inertia": float(result.inertia),
                "Segmented pixels": int(counts.sum()),
            }
            provenance["Algorithm"] = "K-Means on per-pixel TIC-normalized spectra"
        elif name == "MCR":
            concentrations = np.asarray(result.concentrations, dtype=float)
            spectra = np.asarray(result.spectra, dtype=float)
            axis = np.asarray(self._spec_mass_axis, dtype=float) if self._spec_mass_axis is not None else None
            evidence_columns = (
                "Component",
                "Concentration sum",
                "Maximum concentration",
                "Dominant m/z",
            )
            for index in range(int(result.n_components)):
                component_concentration = concentrations[..., index]
                dominant = "-"
                if axis is not None and spectra.ndim == 2 and spectra.shape[1] == axis.size:
                    dominant = f"{float(axis[int(np.argmax(spectra[index]))]):.6f}"
                evidence_rows.append(
                    (
                        index + 1,
                        f"{float(component_concentration.sum()):.6g}",
                        f"{float(component_concentration.max()):.6g}",
                        dominant,
                    )
                )
            results = {
                "Returned components": int(result.n_components),
                "Iterations": int(result.n_iterations),
                "Concentration image shape": " x ".join(
                    str(value) for value in concentrations.shape
                ),
            }
            provenance["Algorithm"] = "Non-negative MCR-ALS"

        self._publish_operation(
            OperationRecord.create(
                operation_key=name.lower(),
                title=name,
                status="success",
                summary="Analysis completed; parameters, numerical results, and component evidence are preserved below.",
                dataset=self._active_dataset_label(),
                parameters=parameters,
                results=results,
                evidence_columns=evidence_columns,
                evidence_rows=evidence_rows,
                provenance=provenance,
                duration_ms=duration_ms,
            )
        )

        self._show_main_view("images")
        try:
            canvas = self._ensure_napari_canvas()
        except Exception as exc:
            self._log_viewer_unavailable(exc)
            return
        try:
            if name == "PCA":
                for i in range(result.scores.shape[-1]):
                    score_img = result.get_score_image(i)
                    canvas.add_image(
                        score_img,
                        name=f"PC{i + 1} score",
                        colormap="coolwarm",
                        **self._image_layer_calibration(),
                    )
                self._properties_panel.log(
                    f"PCA: {result.scores.shape[-1]} components, "
                    f"explained variance: {result.explained_variance_ratio}"
                )
            elif name == "KMeans":
                canvas.add_labels(
                    result.labels[0],
                    name=f"K-Means (k={result.n_clusters})",
                    **self._image_layer_calibration(),
                )
                self._properties_panel.log(
                    f"K-Means: {result.n_clusters} clusters, "
                    f"inertia={result.inertia:.1f}"
                )
            elif name == "MCR":
                for i in range(result.n_components):
                    conc_img = result.concentrations[0, :, :, i]
                    canvas.add_image(
                        conc_img,
                        name=f"MCR Component {i + 1}",
                        colormap="viridis",
                        **self._image_layer_calibration(),
                    )
                self._properties_panel.log(
                    f"MCR: {result.n_components} components, "
                    f"{result.n_iterations} iterations"
                )
        except Exception as exc:
            self._log_viewer_unavailable(exc)
            return

        self._status_bar.showMessage(f"{name} {self._tr('analysis complete')}")
        self._update_action_states()
