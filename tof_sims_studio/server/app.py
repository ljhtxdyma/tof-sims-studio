"""FastAPI application factory for the local TOF-SIMS Studio web UI."""
from __future__ import annotations

import math
import threading
from contextlib import asynccontextmanager
from copy import copy, deepcopy
from dataclasses import is_dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit

import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator

from tof_sims_studio.core.cancellation import raise_if_cancelled
from tof_sims_studio.server.jobs import JobManager
from tof_sims_studio.server.state import CancelCheck, DerivedRequest, ServerState

_WEB_DIR = Path(__file__).resolve().parent.parent / "web"
_REPORTS_DIR = Path(__file__).resolve().parent.parent.parent / ".validation" / "web_reports"
MAX_ANNOTATION_PEAKS = 10_000
MAX_DEPTH_WINDOWS = 128


class OpenRequest(BaseModel):
    path: str


class SessionExpectation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_session_id: str | None = Field(default=None, min_length=1, strict=True)
    expected_generation: int | None = Field(default=None, ge=0, strict=True)
    expected_source_path: str | None = Field(default=None, min_length=1, strict=True)
    expected_peak_revision: str | None = Field(default=None, min_length=1, strict=True)

    @model_validator(mode="after")
    def complete_session_identity(self):
        identity = (
            self.expected_session_id, self.expected_generation, self.expected_source_path,
        )
        if any(value is not None for value in identity) and any(value is None for value in identity):
            raise ValueError("Expected session ID, generation and source path must be provided together")
        if "expected_peak_revision" in self.model_fields_set and self.expected_session_id is None:
            raise ValueError("Expected peak revision requires the complete session identity")
        return self


class AnnotateRequest(SessionExpectation):
    top_n_peaks: int | None = Field(default=None, ge=1, le=MAX_ANNOTATION_PEAKS, strict=True)


class VolumeRequest(BaseModel):
    mass: float
    lo: float | None = None
    hi: float | None = None
    tolerance: float = 0.25


class WindowSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=128, pattern=r"\S", strict=True)
    lo: float
    hi: float


class DepthWindowsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    windows: list[WindowSpec] = Field(max_length=MAX_DEPTH_WINDOWS)


class LlmSuggestRequest(BaseModel):
    description: str
    count: int = 8


class LlmReviewRequest(BaseModel):
    sample: str = ""
    peaks: list[dict]
    generation: int | None = None


def _request_process_exit(delay_s: float) -> None:
    """Hard-exit after a short delay (tests monkeypatch this to observe it)."""
    import os

    threading.Timer(delay_s, lambda: os._exit(0)).start()


def jsonify(value: object) -> object:
    """Recursively convert numpy scalars/arrays, dataclasses, NaN/Inf to JSON."""
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, np.ndarray):
        return [jsonify(item) for item in value.tolist()]
    if isinstance(value, dict):
        return {str(key): jsonify(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonify(item) for item in value]
    if is_dataclass(value) and not isinstance(value, type):
        import dataclasses

        return jsonify(dataclasses.asdict(value))
    return str(value)


def _export_annotation_snapshot(annotation: object) -> object:
    """Copy the mutable parts of an annotation for a background export.

    Callers hold the state lock. Peak curation mutates the annotation's
    PeakList in place and calibration evidence is nested dicts, so those are
    deep-copied. The calibrated mass axis and intensity arrays are never
    mutated in place (a new annotation replaces the old one), so the snapshot
    shares them: copying a large spectrum under the global lock used to cost
    up to ~120 ms per report submission without adding isolation.
    """
    if annotation is None:
        return None
    peaks = deepcopy(getattr(annotation, "peaks", []))
    calibration = deepcopy(getattr(annotation, "calibration", {}))
    peak_list = deepcopy(getattr(annotation, "peak_list", None))
    mutable = (("peaks", peaks), ("calibration", calibration), ("peak_list", peak_list))
    if is_dataclass(annotation) and not isinstance(annotation, type):
        updates = {name: value for name, value in mutable if hasattr(annotation, name)}
        return replace(annotation, **updates)
    clone = copy(annotation)
    for name, value in mutable:
        if hasattr(clone, name):
            setattr(clone, name, value)
    return clone


class _Bundle:
    """Per-app shared state: dataset + job manager."""

    def __init__(self, state: ServerState | None = None, jobs: JobManager | None = None):
        self.state = state or ServerState()
        self.jobs = jobs or JobManager()


def _publish_derived(
    state: ServerState, request: DerivedRequest, cancel: CancelCheck, **updates: object,
) -> bool:
    """Publish only the latest submitted operation for the current dataset axis."""
    with state.lock:
        raise_if_cancelled(cancel)
        if not state.derived_is_current(request):
            return False
        for name, value in updates.items():
            setattr(state, name, value)
        return True


def _require_analysis_supported(state: ServerState) -> None:
    """Enforce the reader's validation gate at every scientific API entry."""
    with state.lock:
        if state.dataset is not None and not state.analysis_supported:
            info = state.dataset_info()
            raise HTTPException(status_code=409, detail=info.notice or "Analysis is unavailable")


def _stale_session() -> HTTPException:
    return HTTPException(status_code=409, detail={
        "code": "stale_session",
        "message": "The dataset, peak list or server session changed; refresh before continuing.",
    })


def _reserve_analysis(
    state: ServerState, operation: str, *, depth: bool = False, missing_status: int = 404,
    expected_session_id: str | None = None, expected_generation: int | None = None,
    expected_source_path: str | None = None,
    expected_peak_revision: str | None = None,
    check_peak_revision: bool = False,
):
    """Capture the source and reserve publication as one atomic state read."""
    with state.lock:
        if expected_session_id is not None and (
            expected_session_id != state.session_id
            or expected_generation != state.generation
            or state.dataset is None
            or expected_source_path != state.dataset.metadata.source_path
        ):
            raise _stale_session()
        if check_peak_revision:
            edits = state.peak_edit_session
            revision = edits.revision if (
                edits is not None and edits.matches(state.annotation, state.generation)
            ) else None
            if revision != expected_peak_revision:
                # Do not create an edit session while rejecting a stale request.
                raise _stale_session()
        _require_analysis_supported(state)
        dataset = state.dataset
        if dataset is None:
            raise HTTPException(status_code=missing_status, detail="No dataset loaded")
        if depth and not dataset.metadata.is_depth_profile:
            raise HTTPException(status_code=409, detail="Not a depth profile dataset")
        if not dataset.metadata.source_path:
            raise HTTPException(status_code=409, detail="No source path")
        if Path(dataset.metadata.source_path).suffix.lower() != ".raw":
            raise HTTPException(
                status_code=409,
                detail="This operation requires validated PHI RAW data. imzML supports spectrum and ion imaging.",
            )
        return dataset, state.reserve_derived(operation)


def _source_bounds(state, *, mass=None, lo=None, hi=None, tolerance=0.25):
    """Delegate displayed-to-source conversion to the deterministic pipeline.

    Call while holding the state lock to keep the axis and dataset snapshot together.
    """
    from tof_sims_studio.pipeline.manual_calibration import fit_from_calibration, source_window

    try:
        fit = fit_from_calibration(getattr(state.annotation, "calibration", None))
        return source_window(mass=mass, lo=lo, hi=hi, tolerance=tolerance, fit=fit)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


def _same_origin_mutation(request: Request) -> bool:
    """Reject browser-origin mutations from other origins; preserve local CLI.

    The local service has privileged actions without browser authentication.
    Origin and Fetch Metadata therefore guard mutations before route execution.
    This is not a Host allowlist or authentication for a remotely exposed API.
    """
    sites = request.headers.getlist("sec-fetch-site")
    if any(site.lower() not in {"same-origin", "none"} for site in sites):
        return False
    origins = request.headers.getlist("origin")
    if not origins:
        return True  # Non-browser scripts and the launcher send no Origin.
    if len(origins) != 1:
        return False
    origin = origins[0]
    if any(ord(char) <= 32 or ord(char) == 127 for char in origin):
        return False
    try:
        parsed = urlsplit(origin)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.path or parsed.query or parsed.fragment):
            return False
        origin_port = parsed.port if parsed.port is not None else (
            443 if parsed.scheme == "https" else 80
        )
        target_port = request.url.port if request.url.port is not None else (
            443 if request.url.scheme == "https" else 80
        )
        return (parsed.scheme, parsed.hostname.lower(), origin_port) == (
            request.url.scheme, (request.url.hostname or "").lower(), target_port,
        )
    except ValueError:
        return False


def create_app(state: ServerState | None = None, jobs: JobManager | None = None) -> FastAPI:
    bundle = _Bundle(state, jobs)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        bundle.jobs.shutdown()

    app = FastAPI(title="TOF-SIMS Studio", version="0.1.0", lifespan=lifespan)
    app.state.bundle = bundle

    @app.exception_handler(Exception)
    async def uncaught_error(request, _exc):
        # ServerErrorMiddleware creates unexpected 500 responses outside the
        # HTTP middleware stack. Preserve its generic body and cache contract.
        headers = {"Cache-Control": "no-store"} if (
            request.url.path == "/api" or request.url.path.startswith("/api/")
        ) else None
        return PlainTextResponse("Internal Server Error", status_code=500, headers=headers)

    @app.middleware("http")
    async def revalidate_local_ui(request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not _same_origin_mutation(request):
            response = JSONResponse(status_code=403, content={"detail": {
                "code": "cross_origin_mutation",
                "message": "State-changing requests must come from this application's origin.",
            }})
        else:
            response = await call_next(request)
        if request.url.path == "/api" or request.url.path.startswith("/api/"):
            # Dataset state and job identities change without changing URLs.
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path == "/" or request.url.path == "/index.html" or request.url.path.startswith(
            ("/js/", "/css/"),
        ):
            # Local installs update unversioned ES modules in place. Without
            # revalidation a browser can mix a new shell with old view code.
            response.headers["Cache-Control"] = "no-cache"
        return response

    from tof_sims_studio.server.calibration_api import install_calibration_routes
    from tof_sims_studio.server.comparison_api import install_comparison_routes
    from tof_sims_studio.server.cube_render_api import install_cube_render_routes
    from tof_sims_studio.server.health_api import install_health_route
    from tof_sims_studio.server.image_api import install_image_routes
    from tof_sims_studio.server.ion_report_api import install_ion_report_routes
    from tof_sims_studio.server.multivariate_api import install_multivariate_routes
    from tof_sims_studio.server.peak_edit_api import install_peak_edit_routes
    from tof_sims_studio.server.spectral_tools_api import install_spectral_tools_routes
    from tof_sims_studio.server.subspectra_api import install_subspectra_routes

    install_health_route(app)
    install_image_routes(app, bundle)
    install_calibration_routes(app, bundle)
    install_comparison_routes(app, bundle)
    install_cube_render_routes(app, bundle)
    install_ion_report_routes(app, bundle)
    install_multivariate_routes(app, bundle)
    install_peak_edit_routes(app, bundle)
    install_spectral_tools_routes(app, bundle)
    install_subspectra_routes(app, bundle)

    # -- dataset ----------------------------------------------------------

    @app.post("/api/open")
    def open_dataset(request: OpenRequest) -> dict:
        state = bundle.state
        open_token = state.reserve_open()

        def work(progress, cancel):
            def fraction_to_pct(fraction: float) -> None:
                progress(0.05 + 0.9 * fraction, "Reading...")

            info = state.open_dataset(
                request.path,
                progress_cb=fraction_to_pct,
                should_cancel=cancel,
                open_token=open_token,
            )
            progress(1.0, "Done")
            return info

        job_id = bundle.jobs.submit("open", work, label=Path(request.path).name)
        return {"job_id": job_id}

    @app.get("/api/dataset")
    def dataset() -> JSONResponse:
        info = bundle.state.dataset_info()
        if info is None:
            return JSONResponse(content=None)
        return JSONResponse(content=jsonify(info))

    @app.get("/api/session")
    def session_snapshot() -> JSONResponse:
        from tof_sims_studio.server.peak_edit_api import peak_payload

        state = bundle.state
        with state.lock:
            info = state.dataset_info()
            supported = info is not None and info.analysis_supported
            analysis_supported = state.analysis_supported
            session_id, generation = state.session_id, state.generation
            dataset, annotation, summary = state.dataset, state.annotation, state.streamed_summary
        # Dense total-spectrum reduction may be expensive. Keep it outside the
        # state lock, then reject concurrent source/axis changes before publishing.
        spectrum = state.spectrum() if supported else None
        with state.lock:
            if (
                state.session_id != session_id or state.generation != generation
                or state.dataset is not dataset or state.annotation is not annotation
                or state.streamed_summary is not summary
                or (dataset is not None and dataset.metadata.source_path != info.source_path)
                or state.analysis_supported != analysis_supported
            ):
                raise _stale_session()
            payload = {
                "session_id": session_id,
                "generation": generation,
                "dataset": info,
                "spectrum": spectrum,
                "annotation": peak_payload(state) if supported and state.annotation is not None else None,
            }
            # Detach nested evidence before releasing the same lock used by
            # open, calibration and peak edits. Never start analysis on reads.
            return JSONResponse(content=jsonify(payload))

    @app.get("/api/spectrum")
    def spectrum(
        x0: float | None = None,
        x1: float | None = None,
        max_points: int = Query(default=4000, ge=1, le=1_000_000),
    ) -> JSONResponse:
        _require_analysis_supported(bundle.state)
        if any(value is not None and not math.isfinite(value) for value in (x0, x1)):
            raise HTTPException(status_code=400, detail="Spectrum bounds must be finite")
        if x0 is not None and x1 is not None and x0 > x1:
            raise HTTPException(status_code=400, detail="Spectrum bounds must satisfy x0 <= x1")
        payload = bundle.state.spectrum(x0=x0, x1=x1, max_points=max_points)
        if payload is None:
            raise HTTPException(status_code=404, detail="No dataset loaded")
        return JSONResponse(content=jsonify(payload))

    # -- ion images -----------------------------------------------------------

    @app.get("/api/ion-image")
    def ion_image(
        mode: str = "window",
        mass: float | None = None,
        lo: float | None = None,
        hi: float | None = None,
        cycle: int = 0,
    ) -> JSONResponse:
        import numpy as np

        with bundle.state.lock:
            _require_analysis_supported(bundle.state)
            dataset = bundle.state.dataset
            generation = bundle.state.generation
            bounds = None if mode == "tic" else _source_bounds(
                bundle.state, mass=mass, lo=lo, hi=hi,
            )
        if dataset is None:
            raise HTTPException(status_code=404, detail="No dataset loaded")
        if dataset.spectra_cube is None:
            raise HTTPException(
                status_code=409,
                detail="No dense cube for this dataset (streamed depth profile)",
            )
        if mode not in {"tic", "window"}:
            raise HTTPException(status_code=400, detail="mode must be tic or window")
        if cycle < 0 or cycle >= dataset.spectra_cube.shape[0]:
            raise HTTPException(status_code=400, detail="cycle is outside the loaded dataset")
        if mode == "tic":
            image = dataset.get_tic_image(cycle=cycle)
            label = "TIC"
        else:
            if mass is None:
                raise HTTPException(status_code=400, detail="mass is required for window mode")
            if lo is not None and hi is not None and hi > lo:
                center = (lo + hi) / 2.0
                tolerance = (hi - lo) / 2.0
                label = f"{center:.4f} ±{tolerance:.4f}"
            else:
                center = float(mass)
                tolerance = 0.25
                label = f"{mass:.4f} ±{tolerance}"
            image = dataset.get_ion_image(
                center, tolerance=tolerance, cycle=cycle, mass_bounds=bounds,
            )
        values = np.asarray(image, dtype=float)
        h, w = values.shape
        return JSONResponse(
            content=jsonify(
                {
                    "label": label,
                    "width": w,
                    "height": h,
                    "counts": values.ravel(),
                    "stats": {
                        "sum": float(values.sum()),
                        "max": float(values.max()),
                        "mean": float(values.mean()),
                    },
                    "pixel_size_um": float(dataset.metadata.pixel_size_um),
                    "cycle": cycle,
                    "generation": generation,
                    "source_window": bounds,
                    "integration_method": "dense_histogram_bins",
                }
            )
        )

    # -- depth profile ----------------------------------------------------------

    @app.post("/api/depth")
    def depth_summary(request: dict = None) -> dict:
        state = bundle.state
        dataset, reservation = _reserve_analysis(state, "depth", depth=True)
        raw_path = dataset.metadata.source_path

        def work(progress, cancel):
            from tof_sims_studio.core.cancellation import AnalysisCancelled
            from tof_sims_studio.pipeline.depth_profile import (
                summarize_depth_profile,
            )

            def on_progress(fraction: float) -> None:
                if cancel():
                    raise AnalysisCancelled()
                progress(fraction, "Streaming cycles...")

            summary = summarize_depth_profile(raw_path, progress_cb=on_progress)
            if not _publish_derived(state, reservation, cancel, depth_summary=summary):
                return {"stale": True}
            return {
                "stale": False,
                "cycles": int(summary.tic_by_cycle.size),
                "sputter_interval_s": float(summary.sputter_interval_s),
                "segmentation": summary.segmentation,
                "warnings": summary.warnings,
            }

        job_id = bundle.jobs.submit("depth", work, label="depth")
        return {"job_id": job_id}

    @app.get("/api/depth/curve")
    def depth_curve(
        mass: float,
        lo: float | None = None,
        hi: float | None = None,
    ) -> JSONResponse:
        with bundle.state.lock:
            _require_analysis_supported(bundle.state)
            bounds = _source_bounds(bundle.state, mass=mass, lo=lo, hi=hi, tolerance=0.4)
            payload = bundle.state.depth_curve(mass, lo=lo, hi=hi, mass_bounds=bounds)
        if payload is None:
            raise HTTPException(status_code=404, detail="No depth summary yet")
        return JSONResponse(content=jsonify(payload))

    def _window_cache_payload(cached) -> dict | None:
        if not cached:
            return None
        return {
            "sputter_interval_s": cached["sputter_interval_s"],
            "cycles": list(range(cached["n_cycles"])),
            "tic": cached["tic"],
            "curves": cached["curves"],
            "windows": cached["windows"],
            "source_windows": cached.get("source_windows", cached["windows"]),
            "integration_method": "raw_events_inclusive",
            "display_offset": 1.0,
        }

    @app.post("/api/depth/curves", response_model=None)
    def depth_window_curves(request: DepthWindowsRequest):
        state = bundle.state
        with state.lock:
            _require_analysis_supported(state)
            if state.dataset is None:
                raise HTTPException(status_code=404, detail="No dataset loaded")
            if not state.dataset.metadata.is_depth_profile:
                raise HTTPException(status_code=409, detail="Not a depth profile dataset")
        if not request.windows:
            raise HTTPException(status_code=400, detail="windows must not be empty")
        wanted = [(w.label, w.lo, w.hi) for w in request.windows]
        if any(not (math.isfinite(lo) and math.isfinite(hi) and hi > lo)
               for _, lo, hi in wanted):
            raise HTTPException(status_code=400, detail="Window bounds must be finite with lo < hi")
        if len({label for label, _, _ in wanted}) != len(wanted):
            raise HTTPException(status_code=400, detail="Window labels must be unique")
        with state.lock:
            dataset, reservation = _reserve_analysis(state, "depth-windows", depth=True)
            raw_path = dataset.metadata.source_path
            source_wanted = [(label, *_source_bounds(state, lo=lo, hi=hi))
                             for label, lo, hi in wanted]
            cached = state.depth_window_curves
            if cached and all(
                label in cached["curves"] and cached.get("windows", {}).get(label) == [lo, hi]
                for label, lo, hi in wanted
            ):
                payload = _window_cache_payload(cached)
                return JSONResponse(content=jsonify(payload))

        def work(progress, cancel):
            from tof_sims_studio.core.cancellation import AnalysisCancelled
            from tof_sims_studio.pipeline.depth_profile import (
                summarize_depth_windows,
            )

            def on_progress(fraction: float) -> None:
                if cancel():
                    raise AnalysisCancelled()
                progress(fraction, "Streaming window curves...")

            result = summarize_depth_windows(raw_path, source_wanted, progress_cb=on_progress)
            curves = {
                label: [float(v) + 1.0 for v in result.counts_by_cycle[label]]
                for label in result.labels
            }
            payload = {
                "sputter_interval_s": float(result.sputter_interval_s),
                "n_cycles": int(result.tic_by_cycle.size),
                "tic": [float(v) for v in result.tic_by_cycle],
                "curves": curves,
                "windows": {label: [lo, hi] for label, lo, hi in wanted},
                "source_windows": {label: [lo, hi] for label, lo, hi in source_wanted},
            }
            if not _publish_derived(state, reservation, cancel, depth_window_curves=payload):
                return {"stale": True}
            return {"stale": False, "cycles": int(result.tic_by_cycle.size)}

        job_id = bundle.jobs.submit("depth-windows", work, label="depth windows")
        return {"job_id": job_id}

    @app.get("/api/depth/window-curves")
    def cached_window_curves() -> JSONResponse:
        _require_analysis_supported(bundle.state)
        payload = _window_cache_payload(bundle.state.depth_window_curves)
        if payload is None:
            raise HTTPException(status_code=404, detail="No window curves yet")
        return JSONResponse(content=jsonify(payload))

    # -- 3D ion volume -----------------------------------------------------------

    @app.post("/api/volume")
    def volume(request: VolumeRequest) -> dict:
        state = bundle.state
        with state.lock:
            dataset, reservation = _reserve_analysis(state, "volume", depth=True)
            bounds = _source_bounds(state, mass=request.mass, lo=request.lo, hi=request.hi,
                                    tolerance=request.tolerance)
        raw_path = dataset.metadata.source_path
        mass = request.mass
        tolerance = request.tolerance
        if request.lo is not None and request.hi is not None and request.hi > request.lo:
            mass = (request.lo + request.hi) / 2.0
            tolerance = (request.hi - request.lo) / 2.0

        def work(progress, cancel):
            import base64

            import numpy as np

            from tof_sims_studio.core.cancellation import AnalysisCancelled
            from tof_sims_studio.pipeline.depth_profile import build_depth_ion_volume

            def on_progress(fraction: float) -> None:
                if cancel():
                    raise AnalysisCancelled()
                progress(fraction, "Streaming volume cycles...")

            volume = build_depth_ion_volume(
                raw_path, mass, tolerance, mass_bounds=bounds, progress_cb=on_progress
            )
            payload = {
                "mass": float(volume.mass),
                "tolerance": float(volume.tolerance),
                "source_window": bounds,
                "integration_method": "raw_events_inclusive",
                "shape": [int(v) for v in volume.volume.shape],
                "dtype": "uint32",
                "data_b64": base64.b64encode(
                    np.ascontiguousarray(volume.volume, dtype="<u4").tobytes()
                ).decode("ascii"),
                "cycle_indices": [int(c) for c in volume.cycle_indices],
                "tic_by_cycle": [int(v) for v in volume.tic_by_cycle],
                "segmentation": volume.segmentation,
            }
            if not _publish_derived(state, reservation, cancel, volume_payload=payload):
                return {"stale": True}
            return {
                "stale": False,
                "shape": payload["shape"],
                "cycles": payload["cycle_indices"],
                "total_counts": int(volume.volume.sum()),
            }

        job_id = bundle.jobs.submit("volume", work, label="volume")
        return {"job_id": job_id}

    @app.get("/api/volume-payload")
    def volume_payload() -> JSONResponse:
        _require_analysis_supported(bundle.state)
        payload = bundle.state.volume_payload
        if payload is None:
            raise HTTPException(status_code=404, detail="No volume yet")
        return JSONResponse(content=jsonify(payload))

    # -- system / reports --------------------------------------------------------

    @app.get("/api/capabilities")
    def capabilities() -> JSONResponse:
        from tof_sims_studio.platform.capabilities import default_platform_capabilities

        matrix = [cap.to_dict() for cap in default_platform_capabilities()]
        return JSONResponse(content=jsonify({"capabilities": matrix}))

    @app.get("/api/plugins")
    def plugins() -> JSONResponse:
        from tof_sims_studio.plugins import plugin_health_report

        return JSONResponse(content=jsonify({"plugins": plugin_health_report()}))

    @app.post("/api/report")
    def report(request: SessionExpectation | None = None) -> dict:
        state = bundle.state
        with state.lock:
            expected = request.model_dump() if request is not None else {}
            dataset, reservation = _reserve_analysis(
                state, "report", **expected,
                check_peak_revision=(
                    request is not None and "expected_peak_revision" in request.model_fields_set
                ),
            )
            edits = state.peak_edit_session
            has_edits = bool(edits and edits.matches(state.annotation, state.generation) and edits.audit)
            # Exporters must see one scientific revision throughout their work,
            # including manual fits with no existing curation. Another browser
            # can edit the live PeakList while this job is writing its package.
            captured_annotation = (
                _export_annotation_snapshot(state.annotation)
                if has_edits or state.manual_calibration_active else None
            )
            reviewed_annotation = captured_annotation if has_edits else None
            manual_annotation = captured_annotation if state.manual_calibration_active else None
            history = deepcopy(state.calibration_history)
            if has_edits:
                # OperationRecord.to_dict() already returns fresh nested dicts.
                history.extend(entry.to_dict() for entry in edits.audit)
        raw_path = dataset.metadata.source_path

        def work(progress, cancel):
            from tof_sims_studio.pipeline.auto_analyze import run_auto_analysis

            progress(0.01, "report.preparing")
            if reviewed_annotation is not None:
                from tof_sims_studio.pipeline.calibrated_report import run_reviewed_report

                result = run_reviewed_report(
                    raw_path, annotation=reviewed_annotation, output_root=_REPORTS_DIR,
                    should_cancel=cancel, operation_history=history,
                    progress_cb=progress,
                )
            elif manual_annotation is not None:
                from tof_sims_studio.pipeline.calibrated_report import run_calibrated_report

                result = run_calibrated_report(
                    raw_path, annotation=manual_annotation, output_root=_REPORTS_DIR,
                    should_cancel=cancel, operation_history=history,
                    progress_cb=progress,
                )
            else:
                result = run_auto_analysis(
                    raw_path, output_root=_REPORTS_DIR, should_cancel=cancel,
                    progress_cb=progress,
                )
            progress(0.99, "report.publishing")
            payload = {
                "stale": False,
                "status": result.status.value,
                "package_root": str(result.package.root),
                # encode each path segment: dataset names may contain '#'
                "report_url": "/reports/{}/{}".format(
                    quote(result.package.root.name), quote(str(result.package.report))
                ),
                "report_path": result.package.report,
                "warnings": result.warnings,
            }
            if not _publish_derived(state, reservation, cancel, report=payload):
                return {"stale": True}
            progress(1.0, "Done")
            return payload

        job_id = bundle.jobs.submit("report", work, label="report")
        return {"job_id": job_id}

    @app.get("/api/report/latest")
    def latest_report() -> JSONResponse:
        _require_analysis_supported(bundle.state)
        report = getattr(bundle.state, "report", None)
        if report is None:
            raise HTTPException(status_code=404, detail="No report yet")
        return JSONResponse(content=jsonify(report))

    @app.post("/api/shutdown")
    def shutdown() -> dict:
        # Local-only by construction (server binds 127.0.0.1). Answer first,
        # then exit: the windowless launcher has no console to Ctrl+C.
        _request_process_exit(0.6)
        return {"status": "stopping"}

    # -- local LLM advisor ------------------------------------------------------

    def capture_advisory_context(expected_generation=None, *, track_peaks=False):
        state = bundle.state

        def peak_revision():
            session = state.peak_edit_session
            return session.revision if getattr(session, "audit", None) else None

        with state.lock:
            dataset, generation = state.dataset, state.generation
            if expected_generation is not None and expected_generation != generation:
                raise HTTPException(status_code=409, detail="Dataset revision changed")
            polarity = dataset.metadata.polarity if dataset is not None else "Positive"
            annotation = state.annotation
            peak_list = getattr(annotation, "peak_list", None)
            edit_revision = peak_revision()

        def check_current(cancel):
            def stale_or_cancelled():
                with state.lock:
                    return (
                        cancel() or state.dataset is not dataset or state.generation != generation
                        or (track_peaks and (
                            state.annotation is not annotation
                            or getattr(state.annotation, "peak_list", None) is not peak_list
                            or peak_revision() != edit_revision
                        ))
                    )
            raise_if_cancelled(stale_or_cancelled)

        return polarity, check_current

    @app.get("/api/llm/status")
    def llm_status() -> JSONResponse:
        from tof_sims_studio.server import llm as llm_mod

        config = llm_mod.default_config()
        models = llm_mod.server_models(config)
        return JSONResponse(
            content=jsonify(
                {
                    "server_running": bool(models),
                    "models": [m for m in models if "embed" not in m.lower()],
                    "model": llm_mod.resolve_model(),
                }
            )
        )

    @app.post("/api/llm/suggest", response_model=None)
    def llm_suggest(request: LlmSuggestRequest):
        if not request.description.strip():
            raise HTTPException(status_code=400, detail="description must not be empty")
        polarity, check_current = capture_advisory_context()

        def work(progress, cancel):
            from tof_sims_studio.server import llm as llm_mod

            check_current(cancel)
            progress(0.05, "Asking local model...")
            import dataclasses

            config = dataclasses.replace(
                llm_mod.default_config(), model=llm_mod.resolve_model()
            )
            if not config.model:
                raise RuntimeError("No local LLM server/model available (start LM Studio server)")
            check_current(cancel)
            result = llm_mod.suggest_species(
                request.description.strip(),
                polarity,
                count=request.count,
                config=config,
            )
            check_current(cancel)
            progress(1.0, "Done")
            return result

        job_id = bundle.jobs.submit("llm-suggest", work, label="llm suggest", blocking=True)
        return {"job_id": job_id}

    @app.post("/api/llm/review", response_model=None)
    def llm_review(request: LlmReviewRequest):
        if not request.peaks:
            raise HTTPException(status_code=400, detail="peaks must not be empty")
        polarity, check_current = capture_advisory_context(request.generation, track_peaks=True)

        def work(progress, cancel):
            from tof_sims_studio.server import llm as llm_mod

            check_current(cancel)
            import dataclasses

            sample = request.sample.strip() or "TOF-SIMS sample"
            config = dataclasses.replace(
                llm_mod.default_config(), model=llm_mod.resolve_model()
            )
            if not config.model:
                raise RuntimeError("No local LLM server/model available (start LM Studio server)")
            check_current(cancel)
            progress(0.1, "Reviewing candidates...")
            result = llm_mod.review_candidates(
                request.peaks, sample, polarity, config=config
            )
            check_current(cancel)
            progress(1.0, "Done")
            return result

        job_id = bundle.jobs.submit("llm-review", work, label="llm review", blocking=True)
        return {"job_id": job_id}

    # -- filesystem browsing (read-only, for the Open dialog) -----------------

    # IBD is the imzML companion; H5/NPZ are pre-integrated volumes opened by
    # the Qt 3D workspace, not full spectra supported by this reader registry.
    _SUPPORTED_SUFFIXES = {".raw", ".imzml"}

    @app.get("/api/fs")
    def fs_browse(path: str | None = None) -> JSONResponse:
        import os
        import stat

        # Normalize . and .. without resolving symlink or junction aliases.
        target = Path(os.path.abspath(path or Path.cwd()))
        if not target.exists():
            raise HTTPException(status_code=404, detail="Path not found")
        if not target.is_dir():
            raise HTTPException(status_code=400, detail="Path is not a directory")
        try:
            entries = sorted(target.iterdir(), key=lambda p: p.name.lower())
        except OSError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from None
        dirs = []
        files = []
        warnings = []
        for entry in entries:
            try:
                metadata = entry.stat()
            except OSError as exc:
                code = (
                    "not_found" if isinstance(exc, FileNotFoundError) else
                    "permission_denied" if isinstance(exc, PermissionError) else
                    "metadata_unavailable"
                )
                warnings.append({"name": entry.name, "code": code, "message": str(exc)})
                continue
            if stat.S_ISDIR(metadata.st_mode):
                if not entry.name.startswith("."):
                    dirs.append({"name": entry.name, "path": str(entry)})
            elif stat.S_ISREG(metadata.st_mode):
                files.append({
                    "name": entry.name,
                    "path": str(entry),
                    "size": metadata.st_size,
                    "supported": entry.suffix.lower() in _SUPPORTED_SUFFIXES,
                })
        parent = str(target.parent) if target.parent != target else None
        return JSONResponse(
            content=jsonify({
                "path": str(target), "parent": parent, "dirs": dirs, "files": files,
                "skipped_count": len(warnings), "warnings": warnings,
            })
        )

    # -- annotation ---------------------------------------------------------

    @app.post("/api/annotate")
    def annotate(request: AnnotateRequest) -> dict:
        state = bundle.state
        dataset, reservation = _reserve_analysis(
            state, "annotate", missing_status=409,
            expected_session_id=request.expected_session_id,
            expected_generation=request.expected_generation,
            expected_source_path=request.expected_source_path,
            expected_peak_revision=request.expected_peak_revision,
            check_peak_revision="expected_peak_revision" in request.model_fields_set,
        )
        polarity = dataset.metadata.polarity
        top_n = request.top_n_peaks

        def work(progress, cancel):
            from tof_sims_studio.pipeline.peak_annotation import annotate_total_spectrum

            progress(0.02, "Streaming total spectrum...")
            annotation = annotate_total_spectrum(
                dataset.metadata.source_path,
                polarity=polarity,
                top_n_peaks=top_n,
                should_cancel=cancel,
            )
            progress(0.98, "Annotation complete")
            with state.lock:
                raise_if_cancelled(cancel)
                if not state.derived_is_current(reservation):
                    return {"stale": True}
                state.invalidate_derived()
                state.annotation = annotation
                state.manual_calibration_active = False
                state.calibration_baseline_annotation = None
                state.calibration_history.append({
                    "operation": "automatic_calibration", "status": "succeeded",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "source": dataset.metadata.source_path, "generation": state.generation,
                    "calibration": getattr(annotation, "calibration", None),
                })
                generation = state.generation
            progress(1.0, "Done")
            return {"stale": False, "generation": generation, "peaks_count": len(annotation.peaks)}

        job_id = bundle.jobs.submit("annotate", work, label="annotate")
        return {"job_id": job_id}

    @app.get("/api/peaks")
    def peaks() -> JSONResponse:
        from tof_sims_studio.server.peak_edit_api import peak_payload

        with bundle.state.lock:
            _require_analysis_supported(bundle.state)
            return JSONResponse(content=jsonify(peak_payload(bundle.state)))

    # -- jobs ---------------------------------------------------------------

    @app.get("/api/jobs/{job_id}")
    def job_status(job_id: str) -> JSONResponse:
        try:
            record = bundle.jobs.get(job_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Unknown job") from None
        return JSONResponse(content=jsonify(record))

    @app.post("/api/jobs/{job_id}/cancel")
    def job_cancel(job_id: str) -> dict:
        try:
            bundle.jobs.cancel(job_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Unknown job") from None
        return {"cancelled": job_id}

    @app.get("/api/jobs/{job_id}/events")
    def job_events(job_id: str) -> StreamingResponse:
        from itertools import chain

        frames = bundle.jobs.events(job_id, heartbeat=True)
        try:
            # Prime before response headers: validation and the reader pin are
            # atomic inside events(), so retention cannot open an empty 200.
            first = next(frames)
        except KeyError:
            raise HTTPException(status_code=404, detail="Unknown job") from None

        class JobEventsResponse(StreamingResponse):
            async def __call__(self, scope, receive, send):
                try:
                    await super().__call__(scope, receive, send)
                finally:
                    # Also release if sending headers fails before iteration.
                    frames.close()

        return JobEventsResponse(
            chain((first,), frames),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # -- static web UI (mounted last so /api wins) ---------------------------

    _REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    app.mount(
        "/reports",
        StaticFiles(directory=str(_REPORTS_DIR), html=False),
        name="reports",
    )
    if _WEB_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(_WEB_DIR), html=True), name="web")

    return app
