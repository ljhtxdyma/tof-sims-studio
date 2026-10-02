"""Web orchestration for the shared deterministic manual calibration service."""
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from tof_sims_studio.core.cancellation import raise_if_cancelled
from tof_sims_studio.pipeline.manual_calibration import (
    apply_manual_calibration, calibration_preview, calibration_list_from_dict,
    calibration_list_to_dict, fit_manual_calibration,
)


class CalibrationRequest(BaseModel):
    generation: int
    references: list[dict]


class CalibrationRevision(BaseModel):
    generation: int


class CalibrationImport(CalibrationRevision):
    calibration_list: dict


def install_calibration_routes(app, bundle):
    from tof_sims_studio.server.app import _require_analysis_supported, jsonify

    state = bundle.state

    def capture(generation=None):
        with state.lock:
            _require_analysis_supported(state)
            dataset = state.dataset
            if dataset is None:
                raise HTTPException(404, "No dataset loaded")
            if Path(dataset.metadata.source_path or "").suffix.lower() != ".raw":
                raise HTTPException(409, "Manual calibration currently requires a validated PHI RAW file")
            if generation is not None and generation != state.generation:
                raise HTTPException(409, "Dataset or calibration changed; refresh the calibration dialog")
            return dataset, state.generation

    def source_summary(dataset, generation, cancel=None):
        from tof_sims_studio.pipeline.peak_annotation import build_total_spectrum_summary

        with state.lock:
            summary = state.calibration_source_summary
        if summary is None:
            summary = build_total_spectrum_summary(
                dataset.metadata.source_path, use_sqrt_grid=True, should_cancel=cancel,
            )
        raise_if_cancelled(cancel)
        with state.lock:
            if state.dataset is not dataset or state.generation != generation:
                raise HTTPException(409, "Dataset or calibration changed; refresh the calibration dialog")
            state.calibration_source_summary = summary
        return summary

    def preview_payload(refs, dataset, summary):
        source = dataset.metadata.source_path
        try:
            result = calibration_preview(refs, mass_axis=summary.mass_axis, source=source,
                                         intensity=summary.intensity)
            fit = fit_manual_calibration(refs, mass_axis=summary.mass_axis, intensity=summary.intensity)
            result["calibration_list"] = calibration_list_to_dict(refs, source=source, fit=fit)
            return result
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/calibration")
    def calibration_context():
        dataset, generation = capture()
        summary = source_summary(dataset, generation)
        with state.lock:
            capture(generation)
            annotation = state.annotation
            cal = getattr(annotation, "calibration", {}) or {}
            refs = [{
                "label": row.get("label", row.get("formula", "")),
                "observed_mass": row["observed_mass"], "exact_mass": row["exact_mass"],
            } for row in cal.get("matched_locks", [])
                if "observed_mass" in row and "exact_mass" in row]
            result = {"source": dataset.metadata.source_path, "generation": generation,
                      "references": refs, "calibration": cal,
                      "source_mass_range": [float(summary.mass_axis[0]), float(summary.mass_axis[-1])],
                      "can_restore": state.manual_calibration_active,
                      "history": list(state.calibration_history)}
        return JSONResponse(jsonify(result))

    @app.post("/api/calibration/preview")
    def preview(request: CalibrationRequest):
        dataset, generation = capture(request.generation)
        summary = source_summary(dataset, generation)
        payload = preview_payload(request.references, dataset, summary)
        capture(generation)
        return JSONResponse(jsonify(payload))

    @app.post("/api/calibration/import")
    def import_list(request: CalibrationImport):
        dataset, generation = capture(request.generation)
        try:
            refs = calibration_list_from_dict(request.calibration_list)
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc
        capture(generation)
        return JSONResponse(jsonify({"references": refs, "generation": generation,
                                     "source": dataset.metadata.source_path,
                                     "requires_preview": True}))

    @app.post("/api/calibration/apply")
    def apply(request: CalibrationRequest):
        dataset, generation = capture(request.generation)
        # Reject invalid reference lists before queueing expensive annotation.
        summary = source_summary(dataset, generation)
        try:
            fit_manual_calibration(request.references, mass_axis=summary.mass_axis,
                                   intensity=summary.intensity)
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc
        with state.lock:
            capture(generation)
            reservation = state.reserve_derived("annotate")

        def work(progress, cancel):
            def cancelled():
                return cancel() or not state.derived_is_current(reservation)

            progress(0.05, "Reading original mass axis...")
            summary = source_summary(dataset, generation, cancelled)
            progress(0.2, "Applying calibration and re-evaluating candidates...")
            annotation = apply_manual_calibration(summary, request.references, should_cancel=cancelled)
            with state.lock:
                raise_if_cancelled(cancelled)
                if not state.manual_calibration_active:
                    state.calibration_baseline_annotation = state.annotation
                    baseline_edits = state.peak_edit_session
                    if baseline_edits is not None and not baseline_edits.matches(
                        state.annotation, state.generation,
                    ):
                        baseline_edits = None
                else:
                    baseline_edits = state.calibration_baseline_peak_edit_session
                # Transfer the complete inactive session alongside its original
                # annotation. A later manual fit must retain this first baseline.
                state.invalidate_derived()
                state.calibration_baseline_peak_edit_session = baseline_edits
                state.annotation = annotation
                state.manual_calibration_active = True
                state.calibration_history.append({
                    "operation": "manual_calibration_apply", "status": "succeeded",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "source": dataset.metadata.source_path, "generation": state.generation,
                    "references": request.references, "calibration": annotation.calibration,
                })
                revision = state.generation
            progress(1.0, "Done")
            return {"stale": False, "generation": revision, "peaks_count": len(annotation.peaks)}

        return {"job_id": bundle.jobs.submit("calibrate", work, label="manual calibration")}

    @app.post("/api/calibration/reset")
    def reset(request: CalibrationRevision):
        with state.lock:
            dataset, _ = capture(request.generation)
            if not state.manual_calibration_active:
                raise HTTPException(409, "No manual calibration to restore")
            annotation = state.calibration_baseline_annotation
            baseline_edits = state.calibration_baseline_peak_edit_session
            state.invalidate_derived()
            state.annotation = annotation
            if baseline_edits is not None and baseline_edits.matches(
                annotation, baseline_edits.generation,
            ):
                baseline_edits.rebind_generation(state.generation)
                state.peak_edit_session = baseline_edits
            state.manual_calibration_active = False
            state.calibration_baseline_annotation = None
            state.calibration_history.append({
                "operation": "manual_calibration_restore", "status": "succeeded",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "source": dataset.metadata.source_path, "generation": state.generation,
            })
            return {"generation": state.generation}
