"""HTTP transactions for manual peak curation; no scientific logic lives here."""
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
import numpy as np

from tof_sims_studio.pipeline.peak_editing import PeakEditSession


class PeakEditRevision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    generation: int
    revision: str


class PeakEditRequest(PeakEditRevision):
    action: str
    peak_id: int | None = None
    mass: float | None = None
    formula: str | None = None
    ion_label: str | None = None
    lo_mass: float | None = None
    hi_mass: float | None = None


def peak_edit_state(state) -> dict | None:
    """Return/create editing identity while the caller holds state.lock."""
    annotation = state.annotation
    if annotation is None or getattr(annotation, "peak_list", None) is None:
        return None
    session = getattr(state, "peak_edit_session", None)
    if session is None or not session.matches(annotation, state.generation):
        source = state.dataset.metadata.source_path if state.dataset is not None else ""
        session = PeakEditSession(annotation, state.generation, source)
        state.peak_edit_session = session
    return session.context()


def peak_payload(state) -> dict:
    """Snapshot the current authoritative list; caller holds state.lock."""
    annotation = state.annotation
    if annotation is None:
        raise HTTPException(404, "No annotation yet")
    peak_list = getattr(annotation, "peak_list", None)
    payload = peak_list.to_dict() if peak_list is not None else {
        "schema_version": 1, "peaks": list(annotation.peaks)}
    intensity = getattr(annotation, "intensity", None)
    payload.update({"calibration": annotation.calibration, "polarity": annotation.polarity,
                    "total_counts": None if intensity is None else float(np.asarray(intensity).sum()),
                    "generation": state.generation, "edit_state": peak_edit_state(state)})
    return payload


def install_peak_edit_routes(app, bundle):
    from tof_sims_studio.server.app import _require_analysis_supported, jsonify

    state = bundle.state

    def capture(request=None):
        _require_analysis_supported(state)
        if state.dataset is None or state.annotation is None:
            raise HTTPException(404, "No annotated dataset loaded")
        context = peak_edit_state(state)
        if context is None:
            raise HTTPException(409, "The current annotation has no editable peak list")
        if request and (request.generation != context["generation"]
                        or request.revision != context["revision"]):
            raise HTTPException(409, "Dataset or peak list changed; refresh before editing")
        return state.peak_edit_session

    @app.get("/api/peaks/edit-state")
    def context():
        with state.lock:
            session = capture()
            return JSONResponse(jsonify({**session.context(),
                                       "history": [entry.to_dict() for entry in session.audit]}))

    def transact(request, action, parameters):
        with state.lock:
            session = capture(request)
            try:
                record = session.execute(action, parameters)
            except KeyError as exc:
                raise HTTPException(404, "Unknown peak") from exc
            except (ValueError, TypeError, OverflowError) as exc:
                raise HTTPException(400, str(exc)) from exc
            state.invalidate_peak_derivations()
            payload = peak_payload(state)
            payload["operation"] = record.to_dict()
            return JSONResponse(jsonify(payload))

    @app.post("/api/peaks/edit")
    def edit(request: PeakEditRequest):
        parameters = request.model_dump(exclude_unset=True, exclude={"generation", "revision", "action"})
        return transact(request, request.action, parameters)

    @app.post("/api/peaks/undo")
    def undo(request: PeakEditRevision):
        return transact(request, "undo", {})

    @app.post("/api/peaks/redo")
    def redo(request: PeakEditRevision):
        return transact(request, "redo", {})
