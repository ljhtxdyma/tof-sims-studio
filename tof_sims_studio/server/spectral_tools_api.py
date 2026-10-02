"""HTTP adapters for read-only formula and reference-spectrum tools."""
from datetime import datetime, timezone
from weakref import ref

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from tof_sims_studio.core.cancellation import raise_if_cancelled
from tof_sims_studio.pipeline.spectral_tools import (
    ISOTOPE_LIMITS, MASS_CONVENTION, MAX_ATOMS, MAX_FORMULA_LENGTH, MAX_TOP_N,
    SpectralToolError, calculate_formula, known_polarity, run_compound_matching,
    snapshot_spectrum, validate_matching_parameters,
)


class FormulaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    formula: str = Field(strict=True)
    min_relative_intensity: float = Field(default=0.01, strict=True)


class CompoundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation: int = Field(ge=0, strict=True)
    top_n: int = Field(default=10, strict=True)
    tolerance_da: float | None = Field(default=None, strict=True)


def _error(status, code, message):
    return HTTPException(status, {"code": code, "message": message})


def install_spectral_tools_routes(app, bundle):
    """Keep route state local to the app; retire results when source identity changes."""
    state = bundle.state
    latest = {"payload": None, "identity": None}

    def identity():
        return (state.dataset, state.annotation, state.streamed_summary, state.generation)

    def identity_current(captured):
        current = identity()
        return all(a is b for a, b in zip(current[:3], captured[:3])) and current[3] == captured[3]

    def saved_identity(captured):
        def reference(value):
            if value is None:
                return None
            try:
                return ref(value)
            except TypeError:
                # Product datasets, annotations and summaries support weak
                # references. Preserve compatibility with lightweight adapters
                # without retaining old product cubes in the completed cache.
                return lambda: value
        return tuple(reference(value) for value in captured[:3]) + (captured[3],)

    def saved_current(saved):
        resolved = []
        for reference in saved[:3]:
            value = reference() if reference is not None else None
            if reference is not None and value is None:
                # A collected annotation/summary cannot match an originally
                # absent source, even if the current field also holds None.
                return False
            resolved.append(value)
        return identity_current(tuple(resolved) + (saved[3],))

    def source_context():
        dataset = state.dataset
        reason = None
        has_spectrum = False
        polarity = ""
        source = ""
        if dataset is None:
            reason = {"code": "dataset_missing", "message": "Load a spectrum first."}
        else:
            polarity = dataset.metadata.polarity
            source = str(dataset.metadata.source_path)
            has_spectrum = (state.annotation is not None and getattr(state.annotation, "mass_axis", None) is not None
                            or dataset.spectra_cube is not None and dataset.mass_axis is not None
                            or state.streamed_summary is not None)
            if not state.analysis_supported:
                reason = {"code": "analysis_unsupported", "message": "Scientific analysis is unsupported for this dataset."}
            elif not has_spectrum:
                reason = {"code": "spectrum_missing", "message": "No spectrum is available for reference matching."}
            else:
                try:
                    known_polarity(polarity)
                except SpectralToolError as exc:
                    reason = exc.to_dict()
        return {"generation": state.generation, "has_spectrum": bool(has_spectrum),
                "compound_supported": reason is None, "compound_reason": reason,
                "polarity": polarity, "source": source,
                "limits": {"max_formula_length": MAX_FORMULA_LENGTH, "max_atoms": MAX_ATOMS, "max_top_n": MAX_TOP_N},
                "mass_convention": MASS_CONVENTION, "isotope_limits": dict(ISOTOPE_LIMITS)}

    @app.get("/api/spectral-tools/context")
    def context():
        with state.lock:
            return source_context()

    @app.post("/api/spectral-tools/formula")
    def formula(request: FormulaRequest):
        try:
            return calculate_formula(request.formula, request.min_relative_intensity)
        except SpectralToolError as exc:
            raise HTTPException(400, exc.to_dict()) from exc

    @app.post("/api/spectral-tools/compound")
    def compound(request: CompoundRequest):
        with state.lock:
            context = source_context()
            if request.generation != state.generation:
                raise _error(409, "spectrum_changed", "Dataset or calibration changed; reopen spectral tools.")
            if context["compound_reason"]:
                raise HTTPException(409, context["compound_reason"])
            captured = identity()
            try:
                validate_matching_parameters(request.top_n, request.tolerance_da)
                axis, counts = snapshot_spectrum(*state._spectrum_source())
            except SpectralToolError as exc:
                raise HTTPException(400, exc.to_dict()) from exc
            reservation = state.reserve_derived("spectral_compound")
            annotation = state.annotation
            uses_annotation = annotation is not None and getattr(annotation, "mass_axis", None) is not None
            source_kind = "annotation" if uses_annotation else (
                "dense_all_cycles" if state.dataset.spectra_cube is not None else "streamed_total")
            calibration = getattr(annotation, "calibration", None)
            calibrated = uses_annotation and isinstance(calibration, dict) and calibration.get("status") == "applied"

        def work(progress, cancel):
            def cancelled():
                with state.lock:
                    return cancel() or not identity_current(captured) or not state.derived_is_current(reservation)

            raise_if_cancelled(cancelled)
            payload = run_compound_matching(
                axis, counts, polarity=context["polarity"], top_n=request.top_n,
                tolerance_da=request.tolerance_da, source_path=context["source"],
                source_kind=source_kind, calibrated=calibrated, generation=reservation.generation,
                should_cancel=cancelled, progress_cb=progress,
            )
            payload.update(generation=reservation.generation,
                           result_id=f"{reservation.generation}:{reservation.token}",
                           created_at=datetime.now(timezone.utc).isoformat())
            with state.lock:
                raise_if_cancelled(cancelled)
                latest.update(payload=payload, identity=saved_identity(captured))
            return {"generation": reservation.generation, "result_id": payload["result_id"]}

        return {"job_id": bundle.jobs.submit("spectral_compound", work, label="Reference spectrum candidates")}

    @app.get("/api/spectral-tools/compound/latest")
    def result():
        with state.lock:
            if latest["payload"] is None or not saved_current(latest["identity"]):
                latest.update(payload=None, identity=None)
                raise _error(404, "reference_result_missing", "No reference-matching result is available for the current spectrum.")
            return latest["payload"]
