"""Interactive cube-render tuner routes: napari-style parameter adjustment.

The deterministic renderer (``reporting.cube_render``) accepts a
``CubeRenderParams``; these routes let the web UI re-render one ion's cube
with live parameters. The expensive part is building the ion volume from the
RAW stream, so volumes are cached per (source, generation, window) in
``state.cube_volume_cache`` (LRU, byte-capped): after the first build, slider
moves only re-render, which takes well under a second at preview resolution.

Preview writes a fixed-name PNG under the reports dir (overwritten each
time; the UI cache-busts with a query string). Export writes a timestamped
PNG plus a JSON sidecar recording the exact parameters (auditability).
"""
from __future__ import annotations

import json
import time
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from tof_sims_studio.reporting.cube_render import (
    CubeRenderParams,
    PARAM_RANGES,
    validate_render_params,
)
from tof_sims_studio.server.ion_report_api import IonEntry, IonReportRequest, _resolve_ions

CACHE_BUDGET_BYTES = 300 * 1024 * 1024
PREVIEW_DIR = "_cube_preview"
EXPORT_DIR = "cube_export"
PREVIEW_SUPERSAMPLE = 0.6        # fast interactive quality
EXPORT_SUPERSAMPLE = 1.5         # default export quality when user leaves 1.0


class CubeRenderRequest(BaseModel):
    """One ion window + render params; ``quality`` selects preview/export."""

    ion: IonEntry
    half_width: float = 0.25
    params: dict | None = None
    color: str | None = None
    quality: str = "preview"
    expected_session_id: str | None = None
    expected_generation: int | None = None
    expected_source_path: str | None = None


def _reports_subdir(root: Path, name: str) -> Path:
    path = root / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _get_volume(state, raw_path: str, generation: int, lo: float, hi: float,
                calibration: dict, n_cycles: int, should_cancel):
    """LRU-cached calibrated ion volume; returns (volume, meta, cached)."""
    import numpy as np

    key = (str(raw_path), int(generation), round(float(lo), 6), round(float(hi), 6))
    with state.lock:
        hit = state.cube_volume_cache.get(key)
        if hit is not None:
            state.cube_volume_cache.move_to_end(key)
            return hit[0], dict(hit[1]), True

    from tof_sims_studio.pipeline.report_volume import build_calibrated_ion_volume

    started = time.perf_counter()
    # n_cycles <= 0 means the metadata did not say; keep every acquired cycle
    # instead of silently truncating the depth axis.
    result, evidence = build_calibrated_ion_volume(
        raw_path, mass=(lo + hi) / 2.0, lo=lo, hi=hi, calibration=calibration,
        max_cycles=int(n_cycles) if n_cycles and int(n_cycles) > 0 else 1_000_000,
        should_cancel=should_cancel)
    volume = np.asarray(result.volume)
    meta = {"shape": [int(v) for v in volume.shape],
            "total_counts": int(volume.sum()),
            "source_window": evidence.get("window") or None,
            "volume_ms": int((time.perf_counter() - started) * 1000)}
    with state.lock:
        cache = state.cube_volume_cache
        cache[key] = (volume, meta)
        cache.move_to_end(key)
        total = sum(int(v[0].nbytes) for v in cache.values())
        while total > CACHE_BUDGET_BYTES and len(cache) > 1:
            _, (evicted, _) = cache.popitem(last=False)
            total -= int(evicted.nbytes)
    return volume, meta, False


def install_cube_render_routes(app, bundle) -> None:
    from tof_sims_studio.server.app import _REPORTS_DIR

    @app.get("/api/cube-render/defaults")
    def cube_render_defaults() -> JSONResponse:
        defaults = CubeRenderParams()
        return JSONResponse(content={
            "params": {k: getattr(defaults, k) for k in PARAM_RANGES},
            "ranges": {k: list(v) for k, v in PARAM_RANGES.items()},
            "preview_supersample": PREVIEW_SUPERSAMPLE,
            "export_supersample": EXPORT_SUPERSAMPLE,
        })

    @app.post("/api/cube-render")
    def cube_render(request: CubeRenderRequest) -> dict:
        from tof_sims_studio.server.app import _publish_derived, _reserve_analysis

        if request.quality not in ("preview", "export"):
            raise HTTPException(status_code=400, detail="quality must be preview or export")
        try:
            params = validate_render_params(request.params)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        import matplotlib.colors as mc

        color = (request.color or "").strip() or None
        if color is not None:
            try:
                mc.to_rgb(color)
            except ValueError:
                raise HTTPException(status_code=400,
                                    detail=f"invalid color: {color}") from None

        state = bundle.state
        with state.lock:
            dataset, reservation = _reserve_analysis(
                state, "cube-render", depth=True,
                expected_session_id=request.expected_session_id,
                expected_generation=request.expected_generation,
                expected_source_path=request.expected_source_path)
            generation = state.generation
            annotation = state.annotation
            calibration = deepcopy(getattr(annotation, "calibration", None)
                                   or {"status": "not_applied"})
            peaks = deepcopy(getattr(annotation, "peaks", None) or [])
            raw_path = dataset.metadata.source_path
            n_cycles = int(getattr(dataset.metadata, "n_cycles", 0) or 0)
        spec_request = IonReportRequest(ions=[request.ion], half_width=request.half_width)
        spec = _resolve_ions(spec_request, peaks)[0]
        lo, hi, label = float(spec["lo"]), float(spec["hi"]), spec["label"]

        def work(progress, cancel):
            import numpy as np

            from tof_sims_studio.reporting.cube_render import render_ion_cube

            progress(0.02, "cuberender.volume")
            volume, vol_meta, cached = _get_volume(
                state, raw_path, generation, lo, hi, calibration, n_cycles, cancel)
            progress(0.70, "cuberender.volume")
            eff = params
            if request.quality == "preview":
                eff = replace(params, supersample=PREVIEW_SUPERSAMPLE)
            elif params.supersample == 1.0:
                eff = replace(params, supersample=EXPORT_SUPERSAMPLE)

            progress(0.72, "cuberender.render")
            started = time.perf_counter()
            if request.quality == "preview":
                out_dir = _reports_subdir(_REPORTS_DIR, PREVIEW_DIR)
                png = out_dir / "cube_preview.png"
            else:
                out_dir = _reports_subdir(_REPORTS_DIR, EXPORT_DIR)
                stamp = time.strftime("%Y%m%d_%H%M%S")
                safe = "".join(c if c.isalnum() or c in "-_" else "_"
                               for c in label) or "ion"
                png = out_dir / f"cube_{safe}_{stamp}.png"
            info = render_ion_cube(np.asarray(volume), png, color or "#1f77b4",
                                   label, params=eff)
            render_ms = int((time.perf_counter() - started) * 1000)
            if request.quality == "export":
                sidecar = png.with_suffix(".json")
                sidecar.write_text(json.dumps({
                    "label": label, "window": [lo, hi], "color": color,
                    "params": info["params"], "mode": info["mode"],
                    "total_counts": info["total_counts"], "source": raw_path,
                    "calibration": calibration, "render_ms": render_ms,
                }, ensure_ascii=False, indent=1), encoding="utf-8")
            rel_dir = PREVIEW_DIR if request.quality == "preview" else EXPORT_DIR
            payload = {
                "stale": False,
                "label": label, "window": [lo, hi],
                "png_url": "/reports/{}/{}".format(quote(rel_dir), quote(png.name)),
                "mode": info["mode"], "total_counts": info["total_counts"],
                "shape": vol_meta["shape"], "volume_ms": vol_meta["volume_ms"],
                "volume_cached": cached, "render_ms": render_ms,
                "params": info["params"],
            }
            if "p98" in info:
                payload["p98"] = info["p98"]
                payload["tau"] = info["tau"]
            if not _publish_derived(state, reservation, cancel, cube_render=payload):
                return {"stale": True}
            progress(1.0, "Done")
            return payload

        job_id = bundle.jobs.submit("cube-render", work, label=f"cube {label}")
        return {"job_id": job_id}

    @app.get("/api/cube-render/latest")
    def cube_render_latest() -> JSONResponse:
        from tof_sims_studio.server.app import jsonify

        payload = getattr(bundle.state, "cube_render", None)
        if payload is None:
            raise HTTPException(status_code=404, detail="No cube render yet")
        return JSONResponse(content=jsonify(payload))
