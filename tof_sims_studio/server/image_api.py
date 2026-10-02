"""Independent, cancellable full-cycle image jobs with bounded result retention."""
from collections import OrderedDict
from copy import deepcopy
from datetime import datetime, timezone
import json
from uuid import uuid4
from weakref import ref

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from tof_sims_studio.core.cancellation import raise_if_cancelled
from tof_sims_studio.pipeline.depth_images import integrate_depth_images, validate_image_windows

MAX_CACHED_RESULTS = 8
MAX_CACHED_BYTES = 128 * 1024 * 1024


class ImageWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=128, strict=True)
    lo: float = Field(strict=True, allow_inf_nan=False)
    hi: float = Field(strict=True, allow_inf_nan=False)


class ImagesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation: int | None = Field(default=None, ge=0, strict=True)
    windows: list[ImageWindow] = Field(default_factory=list, max_length=8)
    include_tic: bool = Field(default=True, strict=True)


def install_image_routes(app, bundle):
    from tof_sims_studio.server.app import jsonify

    state = bundle.state
    results = OrderedDict()

    def identity():
        return (state.dataset, state.annotation, state.streamed_summary, state.generation,
                getattr(state.peak_edit_session, "revision", None),
                json.dumps(getattr(state.annotation, "calibration", None), sort_keys=True),
                getattr(state.dataset, "raw_event_compatible", False), state.analysis_supported,
                str(state.dataset.metadata.source_path) if state.dataset is not None else None)

    def current(captured):
        now = identity()
        return (all(a is b for a, b in zip(captured[:3], now[:3]))
                and captured[3:] == now[3:])

    def saved_identity(captured):
        def reference(value):
            if value is None:
                return None
            try:
                return ref(value)
            except TypeError:
                return lambda: value
        return tuple(reference(value) for value in captured[:3]) + captured[3:]

    def saved_current(saved):
        resolved = tuple(value() if value is not None else None for value in saved[:3])
        if any(original is not None and value is None for original, value in zip(saved[:3], resolved)):
            return False
        return current(resolved + saved[3:])

    def prune():
        for key, entry in list(results.items()):
            if not saved_current(entry["identity"]):
                del results[key]
        while len(results) > MAX_CACHED_RESULTS or sum(e["bytes"] for e in results.values()) > MAX_CACHED_BYTES:
            results.popitem(last=False)

    @app.post("/api/images")
    def submit(request: ImagesRequest):
        with state.lock:
            dataset = state.dataset
            if dataset is None:
                raise HTTPException(404, "No dataset loaded")
            if (not state.analysis_supported
                    or not dataset.raw_event_compatible
                    or not str(dataset.metadata.source_path).lower().endswith(".raw")):
                raise HTTPException(409, "Exact image jobs require an unprocessed, validated PHI RAW acquisition")
            if request.generation is not None and request.generation != state.generation:
                raise HTTPException(409, "Dataset or calibration changed; refresh the image request")
            captured = identity()
            source_path = str(dataset.metadata.source_path)
            calibration = deepcopy(getattr(captured[1], "calibration", None))
            windows = [(window.label, window.lo, window.hi) for window in request.windows]
            try:
                validate_image_windows(windows, include_tic=request.include_tic, calibration=calibration)
            except (TypeError, ValueError) as exc:
                raise HTTPException(400, str(exc)) from exc
            prune()
            cache_key = (tuple(windows), request.include_tic)
            cached = next((entry["result"] for entry in reversed(results.values())
                           if entry["key"] == cache_key), None)

        def work(progress, cancel):
            def cancelled():
                with state.lock:
                    return cancel() or not current(captured)

            raise_if_cancelled(cancelled)
            if cached is not None:
                with state.lock:
                    raise_if_cancelled(cancelled)
                    if cached["result_id"] in results:
                        results.move_to_end(cached["result_id"])
                        return {"result_id": cached["result_id"], "generation": captured[3]}
            result = integrate_depth_images(
                source_path, windows, include_tic=request.include_tic,
                calibration=calibration, should_cancel=cancelled,
                progress_cb=lambda fraction: progress(fraction, "Integrating all cycles"),
            )
            result.update(result_id=uuid4().hex, generation=captured[3],
                          created_at=datetime.now(timezone.utc).isoformat())
            result["provenance"]["analysis_revision"] = captured[4]
            arrays = [image["counts"] for image in result["images"].values()]
            if result["tic"] is not None:
                arrays.append(result["tic"]["counts"])
            with state.lock:
                raise_if_cancelled(cancelled)
                results[result["result_id"]] = {
                    "key": cache_key, "result": result, "identity": saved_identity(captured),
                    "bytes": sum(array.nbytes for array in arrays),
                }
                prune()
            return {"result_id": result["result_id"], "generation": captured[3]}

        # A result belongs to this job, not a global 'latest images' slot. RGB
        # batches and another independent viewer therefore cannot cancel it.
        return {"job_id": bundle.jobs.submit("images", work, label="Full-cycle images")}

    @app.get("/api/images/{result_id}")
    def get_result(result_id: str):
        with state.lock:
            prune()
            entry = results.get(result_id)
            if entry is None:
                raise HTTPException(404, "No image result for the current dataset and calibration")
            results.move_to_end(result_id)
            payload = entry["result"]
            captured = identity()
        encoded = jsonify(payload)
        with state.lock:
            if not current(captured):
                raise HTTPException(409, "Dataset or calibration changed while preparing images")
        return JSONResponse(encoded)
