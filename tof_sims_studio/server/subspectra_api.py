"""Versioned, independent sub-spectrum jobs and exact-result downloads."""
from datetime import datetime, timezone
from typing import Annotated, Literal
from weakref import ref

from fastapi import HTTPException, Query
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from tof_sims_studio.core.cancellation import raise_if_cancelled
from tof_sims_studio.pipeline.subspectra import (
    derive_subspectrum, spectrum_csv, subspectrum_context, validate_subspectrum_request,
)


MassBound = Annotated[float, Field(strict=True, allow_inf_nan=False)]


class Rectangle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    x0: int = Field(strict=True)
    x1: int = Field(strict=True)
    y0: int = Field(strict=True)
    y1: int = Field(strict=True)


class SubSpectrumRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation: int = Field(ge=0, strict=True)
    source: Literal["display", "dense"] = "display"
    cycle: int | None = Field(default=None, ge=0, strict=True)
    roi: Rectangle | None = None
    mass_range: tuple[MassBound, MassBound] | None = None
    aggregation: Literal["sum", "mean"] = "sum"


def install_subspectra_routes(app, bundle):
    from tof_sims_studio.server.app import jsonify
    from tof_sims_studio.server.state import _minmax_decimate

    state = bundle.state
    latest = {"result": None, "identity": None}

    def identity():
        return state.dataset, state.annotation, state.streamed_summary, state.generation

    def current(captured):
        now = identity()
        return all(left is right for left, right in zip(captured[:3], now[:3])) and captured[3] == now[3]

    def saved_identity(captured):
        def reference(value):
            if value is None:
                return None
            try:
                return ref(value)
            except TypeError:
                # Legacy lightweight annotation adapters can lack weakref
                # support. Product datasets and annotation dataclasses support
                # weak references, so cached results do not retain old cubes.
                return lambda: value
        return tuple(reference(value) for value in captured[:3]) + (captured[3],)

    def saved_current(saved):
        resolved = []
        for reference in saved[:3]:
            value = reference() if reference is not None else None
            if reference is not None and value is None:
                # A collected source object is not an originally absent source,
                # even when the current state also has None in that position.
                return False
            resolved.append(value)
        return current(tuple(resolved) + (saved[3],))

    def capture(generation=None):
        if state.dataset is None:
            raise HTTPException(404, "No dataset loaded")
        if not state.analysis_supported:
            raise HTTPException(409, "Scientific analysis is unsupported for this dataset")
        if generation is not None and generation != state.generation:
            raise HTTPException(409, "Dataset or calibration changed; reopen sub-spectrum tools")
        return identity()

    def kwargs(captured, request):
        return {"source": request.source, "cycle": request.cycle,
                "roi": request.roi.model_dump() if request.roi else None,
                "mass_range": request.mass_range, "aggregation": request.aggregation,
                "annotation": captured[1], "streamed_summary": captured[2]}

    @app.get("/api/subspectra/context")
    def context():
        with state.lock:
            captured = capture()
            payload = subspectrum_context(captured[0], captured[1], captured[2])
            return {**payload, "generation": captured[3]}

    @app.post("/api/subspectra/derive")
    def submit(request: SubSpectrumRequest):
        with state.lock:
            captured = capture(request.generation)
            try:
                validate_subspectrum_request(captured[0], **kwargs(captured, request))
            except (TypeError, ValueError) as exc:
                raise HTTPException(400, str(exc)) from exc
            reservation = state.reserve_derived("subspectrum")

        def work(progress, cancel):
            def cancelled():
                with state.lock:
                    return cancel() or not current(captured) or not state.derived_is_current(reservation)

            result = derive_subspectrum(captured[0], **kwargs(captured, request),
                                        should_cancel=cancelled, progress_cb=progress)
            result.update(generation=captured[3], result_id=f"{captured[3]}:{reservation.token}",
                          created_at=datetime.now(timezone.utc).isoformat())
            with state.lock:
                raise_if_cancelled(cancelled)
                latest.update(result=result, identity=saved_identity(captured))
            return {"generation": result["generation"], "result_id": result["result_id"]}

        return {"job_id": bundle.jobs.submit("subspectrum", work, label="Sub-spectrum")}

    def exact_result(result_id=None):
        result = latest["result"]
        if result is None or not saved_current(latest["identity"]):
            latest.update(result=None, identity=None)
            raise HTTPException(404, "No sub-spectrum for the current dataset and calibration")
        capture()
        if result_id is not None and result_id != result["result_id"]:
            raise HTTPException(409, "Sub-spectrum result changed; refresh before downloading")
        return result

    @app.get("/api/subspectra/latest")
    def result(result_id: str | None = None, max_points: int = Query(default=4000, ge=1, le=1_000_000)):
        with state.lock:
            stored = exact_result(result_id)
            mass, intensity = stored["mass"], stored["intensity"]
            decimated = len(mass) > max_points
            if decimated:
                mass, intensity = _minmax_decimate(mass, intensity, max_points)
            return JSONResponse(jsonify({**stored, "mass": mass, "intensity": intensity,
                                         "decimated": decimated}))

    @app.get("/api/subspectra/export.csv")
    def export_csv(result_id: str = Query(min_length=1)):
        with state.lock:
            stored = exact_result(result_id)
            # Build bytes before releasing the lock: identity cannot change
            # between choosing the result and choosing the exported samples.
            content = "".join(spectrum_csv(stored))
            name = stored["result_id"].replace(":", "-")
            return Response(content, media_type="text/csv", headers={
                "Content-Disposition": f'attachment; filename="sub-spectrum-{name}.csv"'})

    @app.get("/api/subspectra/audit.json")
    def audit(result_id: str = Query(min_length=1)):
        with state.lock:
            stored = exact_result(result_id)
            payload = {key: value for key, value in stored.items() if key not in {"mass", "intensity"}}
            name = stored["result_id"].replace(":", "-")
            return JSONResponse(jsonify({"schema": "tof-sims-studio-subspectrum-v1", **payload}), headers={
                "Content-Disposition": f'attachment; filename="sub-spectrum-{name}.provenance.json"'})
