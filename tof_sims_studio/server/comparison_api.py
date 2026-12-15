"""Cross-sample depth-profile comparison routes (Qt-free, orchestration only).

The scientific work lives in ``pipeline/sample_comparison.py`` and
``pipeline/cross_section.py``. This module validates request paths/labels,
submits a cancellable background job and keeps the latest successful result
for the comparison view and its CSV export.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from tof_sims_studio.core.cancellation import raise_if_cancelled
from tof_sims_studio.pipeline.cross_section import CROSS_SECTION_TRACKED_IONS
from tof_sims_studio.pipeline.sample_comparison import (
    DEFAULT_IONS,
    MAX_IONS,
    MAX_SAMPLES,
    compare_depth_samples,
    comparison_csv,
    resolve_tracked_ions,
)


class ComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=2, max_length=MAX_SAMPLES)
    ions: list[str] = Field(min_length=1, max_length=MAX_IONS)


def install_comparison_routes(app, bundle) -> None:
    from tof_sims_studio.server.app import jsonify

    # Latest successful comparison only; result_id guards stale reads.
    latest: dict[str, object] = {"payload": None}
    lock = Lock()

    @app.get("/api/comparison/context")
    def context() -> JSONResponse:
        return JSONResponse(jsonify({
            "ions": [
                {
                    "label": ion.label,
                    "mass": float(ion.mass),
                    "dlo": float(ion.dlo),
                    "dhi": float(ion.dhi),
                    "source_status": int(ion.source_status),
                }
                for ion in CROSS_SECTION_TRACKED_IONS
            ],
            "default_ions": list(DEFAULT_IONS),
            "max_samples": MAX_SAMPLES,
            "max_ions": MAX_IONS,
            "notes": [
                "Negative-ion depth-profile RAW files only; each sample is self-calibrated.",
                "Counts are full-image per-cycle raw event counts; fractions use the sample-ion total as denominator.",
                "Curves align by raw cycle index; no stretching, shifting or sputter-rate conversion is applied.",
            ],
        }))

    @app.post("/api/comparison")
    def submit(request: ComparisonRequest) -> dict:
        resolved: list[str] = []
        seen: set[Path] = set()
        for raw in request.paths:
            text = raw.strip()
            path = Path(text)
            if not text or path.suffix.lower() != ".raw":
                raise HTTPException(400, f"Not a .raw file: {raw}")
            if not path.is_file():
                raise HTTPException(400, f"File not found: {raw}")
            canonical = path.resolve()
            if canonical in seen:
                raise HTTPException(400, f"Duplicate sample path: {raw}")
            seen.add(canonical)
            resolved.append(str(canonical))
        try:
            resolve_tracked_ions(request.ions)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        result_id = uuid4().hex

        def work(progress, cancel):
            raise_if_cancelled(cancel)
            progress(0.02, "Starting sample comparison")
            payload = compare_depth_samples(
                resolved,
                request.ions,
                should_cancel=cancel,
                progress_cb=lambda fraction: progress(
                    0.02 + 0.96 * fraction, "Comparing samples"
                ),
            )
            raise_if_cancelled(cancel)
            progress(0.99, "Publishing comparison")
            payload = jsonify({
                **payload,
                "result_id": result_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
            })
            with lock:
                latest["payload"] = payload
            progress(1.0, "Done")
            return {"result_id": result_id}

        job_id = bundle.jobs.submit("comparison", work, label="sample comparison")
        return {"job_id": job_id, "result_id": result_id}

    @app.get("/api/comparison/latest")
    def result(result_id: str | None = None) -> JSONResponse:
        with lock:
            payload = latest["payload"]
        if payload is None:
            raise HTTPException(404, "No sample comparison result yet")
        if result_id is not None and payload.get("result_id") != result_id:
            raise HTTPException(404, "Comparison result was replaced; run the comparison again")
        return JSONResponse(payload)

    @app.get("/api/comparison/export.csv")
    def export_csv(result_id: str | None = None) -> Response:
        with lock:
            payload = latest["payload"]
        if payload is None:
            raise HTTPException(404, "No sample comparison result yet")
        if result_id is not None and payload.get("result_id") != result_id:
            raise HTTPException(404, "Comparison result was replaced; run the comparison again")
        return Response(
            content=comparison_csv(payload),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="sample_comparison.csv"'},
        )
