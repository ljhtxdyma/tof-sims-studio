"""Targeted one-click ion report routes: depth + 3D + raw-data bundle."""
from __future__ import annotations

import math
from copy import deepcopy
from pathlib import Path
from urllib.parse import quote

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

MAX_HALF_WIDTH = 5.0
SNAP_TOLERANCE = 0.30


class IonEntry(BaseModel):
    """One target ion: explicit window, or mass/formula resolved server-side."""

    label: str | None = None
    formula: str | None = None
    mass: float | None = None
    lo: float | None = None
    hi: float | None = None


class IonReportRequest(BaseModel):
    ions: list[IonEntry] = Field(min_length=1)
    half_width: float = 0.25
    render_params: dict | None = None   # cube-render overrides (optional)
    expected_session_id: str | None = None
    expected_generation: int | None = None
    expected_source_path: str | None = None


def _resolve_ions(request: IonReportRequest, peaks: list[dict]) -> list[dict]:
    """Resolve formula/mass/window entries to display-axis windows + evidence."""
    from tof_sims_studio.core.annotation.tools import mass_calculator
    from tof_sims_studio.pipeline.ion_report import MAX_IONS
    from tof_sims_studio.pipeline.spectral_tools import SpectralToolError, validate_formula

    if len(request.ions) > MAX_IONS:
        raise HTTPException(status_code=400, detail=f"ions must not exceed {MAX_IONS}")
    hw = float(request.half_width)
    if not (math.isfinite(hw) and 0.001 <= hw <= MAX_HALF_WIDTH):
        raise HTTPException(status_code=400,
                            detail=f"half_width must be within 0.001..{MAX_HALF_WIDTH} Da")
    peak_masses = [float(p["mass"]) for p in peaks
                   if isinstance(p, dict) and isinstance(p.get("mass"), (int, float))]
    specs: list[dict] = []
    for entry in request.ions:
        evidence: dict = {}
        if entry.lo is not None or entry.hi is not None:
            if entry.lo is None or entry.hi is None:
                raise HTTPException(status_code=400, detail="lo and hi must be given together")
            lo, hi = float(entry.lo), float(entry.hi)
            if not (math.isfinite(lo) and math.isfinite(hi) and hi > lo and lo >= 0):
                raise HTTPException(status_code=400,
                                    detail="Ion window must be finite with 0 <= lo < hi")
        else:
            if entry.mass is not None:
                mass = float(entry.mass)
                if not (math.isfinite(mass) and mass > 0):
                    raise HTTPException(status_code=400, detail="mass must be finite and positive")
            elif entry.formula:
                try:
                    text = validate_formula(entry.formula)
                except SpectralToolError as exc:
                    raise HTTPException(status_code=400, detail=exc.to_dict()) from exc
                mass = float(mass_calculator(text).exact_mass)
                if not (math.isfinite(mass) and mass > 0):
                    raise HTTPException(status_code=400,
                                        detail="Calculated formula mass is invalid")
            else:
                raise HTTPException(status_code=400,
                                    detail="Each ion needs a formula, a mass or a lo/hi window")
            snapped = None
            if peak_masses:
                nearest = min(peak_masses, key=lambda m: abs(m - mass))
                if abs(nearest - mass) <= SNAP_TOLERANCE:
                    snapped = nearest
            center = snapped if snapped is not None else mass
            lo, hi = center - hw, center + hw
            evidence = {"requested_mass": mass, "detected_peak": snapped,
                        "snapped": snapped is not None}
        label = (entry.label or entry.formula or f"{(lo + hi) / 2:.4f}").strip()
        if not label:
            raise HTTPException(status_code=400, detail="ion labels must not be empty")
        specs.append({"label": label, "lo": max(lo, 0.0), "hi": hi, **evidence})
    return specs


def install_ion_report_routes(app, bundle) -> None:
    from tof_sims_studio.server.app import _REPORTS_DIR

    @app.post("/api/ion-report")
    def ion_report(request: IonReportRequest) -> dict:
        from tof_sims_studio.reporting.cube_render import validate_render_params
        from tof_sims_studio.server.app import _publish_derived, _reserve_analysis

        try:
            validate_render_params(request.render_params)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        state = bundle.state
        with state.lock:
            dataset, reservation = _reserve_analysis(
                state, "ion-report", depth=True,
                expected_session_id=request.expected_session_id,
                expected_generation=request.expected_generation,
                expected_source_path=request.expected_source_path)
            annotation = state.annotation
            calibration = deepcopy(getattr(annotation, "calibration", None)
                                   or {"status": "not_applied"})
            peaks = deepcopy(getattr(annotation, "peaks", None) or [])
            polarity = str(getattr(dataset.metadata, "polarity", None) or "Unknown")
            raw_path = dataset.metadata.source_path
        specs = _resolve_ions(request, peaks)
        ions = [(spec["label"], spec["lo"], spec["hi"]) for spec in specs]

        def work(progress, cancel):
            from tof_sims_studio.pipeline.ion_report import build_ion_report

            progress(0.01, "ionreport.preparing")
            result = build_ion_report(
                raw_path, ions=ions, calibration=calibration, polarity=polarity,
                output_root=_REPORTS_DIR, render_params=request.render_params,
                should_cancel=cancel, progress_cb=progress)
            package_name = Path(result["package_root"]).name
            payload = {
                "stale": False,
                "status": result["status"],
                "package_root": result["package_root"],
                "pptx_url": "/reports/{}/{}".format(
                    quote(package_name), quote(Path(result["pptx_path"]).name)),
                "zip_url": "/reports/{}/{}".format(
                    quote(package_name), quote(Path(result["zip_path"]).name)),
                "ions": result["ions"],
                "n_cycles": result["n_cycles"],
                "warnings": result["warnings"],
            }
            if not _publish_derived(state, reservation, cancel, ion_report=payload):
                return {"stale": True}
            progress(1.0, "Done")
            return payload

        job_id = bundle.jobs.submit("ion-report", work, label="ion report")
        return {"job_id": job_id}

    @app.get("/api/ion-report/latest")
    def latest_ion_report() -> JSONResponse:
        from tof_sims_studio.server.app import jsonify

        payload = getattr(bundle.state, "ion_report", None)
        if payload is None:
            raise HTTPException(status_code=404, detail="No ion report yet")
        return JSONResponse(content=jsonify(payload))
