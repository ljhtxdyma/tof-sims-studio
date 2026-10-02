"""Dataset-scoped jobs for the shared deterministic multivariate pipeline."""
from datetime import datetime, timezone
from typing import Literal

import numpy as np
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from tof_sims_studio.core.cancellation import raise_if_cancelled
from tof_sims_studio.pipeline.multivariate import (
    run_multivariate, validate_multivariate_input,
)


class MultivariateRequest(BaseModel):
    generation: int = Field(ge=0, strict=True)
    algorithm: Literal["pca", "kmeans", "mcr"] = "pca"
    count: int = Field(default=3, ge=1, le=10, strict=True)
    cycle: int = Field(default=0, ge=0, strict=True)


def install_multivariate_routes(app, bundle):
    """Install routes without adding scientific calculations to the HTTP layer."""
    from tof_sims_studio.server.app import jsonify

    state = bundle.state
    # Keep just the latest successful result. Generation is checked on every
    # read, so load/calibration/clear cannot expose old scientific results.
    latest = {"payload": None}

    def capture(generation=None):
        if state.dataset is None:
            raise HTTPException(404, "No dataset loaded")
        if not state.analysis_supported:
            raise HTTPException(409, "Scientific analysis is unsupported for this dataset")
        if generation is not None and generation != state.generation:
            raise HTTPException(409, "Dataset or calibration changed; reopen multivariate analysis")
        return state.dataset

    @app.get("/api/multivariate/context")
    def context():
        with state.lock:
            dataset = capture()
            cube = dataset.spectra_cube
            supported = cube is not None and dataset.mass_axis is not None
            reason = None if supported else "dense_required"
            maxima = {"pca": 0, "kmeans": 0, "mcr": 0}
            cycles = 0
            if supported:
                try:
                    validate_multivariate_input(dataset, "kmeans", 1, 0)
                    cycles, height, width, bins = cube.shape
                    maxima = {"pca": min(10, height * width, bins),
                              "kmeans": min(10, height * width),
                              "mcr": min(10, height * width, bins)}
                    if height * width < 2:
                        maxima["pca"] = 0
                except ValueError:
                    supported, reason = False, "unsupported_input"
            return {"generation": state.generation, "supported": supported,
                    "reason": reason, "n_cycles": cycles,
                    "max_count": maxima, "source": dataset.metadata.source_path}

    @app.post("/api/multivariate")
    def submit(request: MultivariateRequest):
        with state.lock:
            dataset = capture(request.generation)
            if dataset.spectra_cube is None or dataset.mass_axis is None:
                raise HTTPException(409, "Multivariate analysis requires a dense spectra cube; streamed depth data are unsupported")
            try:
                validate_multivariate_input(dataset, request.algorithm, request.count, request.cycle)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            reservation = state.reserve_derived("multivariate")

        def work(progress, cancel):
            def cancelled():
                return cancel() or not state.derived_is_current(reservation)

            raise_if_cancelled(cancelled)
            result = run_multivariate(
                dataset, algorithm=request.algorithm, count=request.count,
                cycle=request.cycle, should_cancel=cancelled, progress_cb=progress,
            )
            raise_if_cancelled(cancelled)
            images = []
            for item in result["images"]:
                values = np.asarray(item["image"], dtype=float)
                height, width = values.shape
                images.append({key: value for key, value in item.items() if key != "image"} | {
                    "width": width, "height": height, "counts": values.ravel(),
                    "stats": {"sum": float(values.sum()), "max": float(values.max()),
                              "min": float(values.min()), "mean": float(values.mean())},
                    "pixel_size_um": float(dataset.metadata.pixel_size_um),
                })
            payload = jsonify({**result, "images": images,
                               "generation": reservation.generation,
                               "result_id": f"{reservation.generation}:{reservation.token}",
                               "created_at": datetime.now(timezone.utc).isoformat()})
            with state.lock:
                raise_if_cancelled(cancelled)
                latest["payload"] = payload
            return {"generation": reservation.generation, "result_id": payload["result_id"]}

        return {"job_id": bundle.jobs.submit("multivariate", work, label=request.algorithm.upper())}

    @app.get("/api/multivariate/latest")
    def result():
        with state.lock:
            capture()
            payload = latest["payload"]
            if payload is None or payload["generation"] != state.generation:
                # Release obsolete arrays as soon as a reader sees a new dataset.
                latest["payload"] = None
                raise HTTPException(404, "No multivariate result for the current dataset")
            return JSONResponse(payload)
