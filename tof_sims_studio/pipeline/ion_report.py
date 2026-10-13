"""One-click targeted-ion report: depth curves + 3D cube figures + raw data.

Given explicit ion windows on the displayed (calibrated) mass axis, this
builds one auditable result package containing

- a PPTX report (depth-curve page, then 3D cube pages, at most 2 per page),
- the exact per-cycle counts behind the depth figure as a UTF-8 TXT table,
- every 3D cube PNG at full resolution,
- an audit JSON with calibration, windows, totals and render parameters,
- a zip of all of the above.

Depth counts come from the event-level ``summarize_calibrated_depth_windows``
(never the coarse summary grid); volumes come from
``build_calibrated_ion_volume``; cubes are drawn by the deterministic
software renderer in ``reporting.cube_render`` (no Qt/GL needed).
"""
from __future__ import annotations

import hashlib
import math
import platform
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from tof_sims_studio.core.cancellation import CancelCheck, raise_if_cancelled
from tof_sims_studio.pipeline.auto_analyze import (
    ReportProgress,
    _ensure_output_root_chain_safe,
    _phase_progress,
    _report_progress,
    _reserve_next_package_root,
    _validate_supported_qc,
)
from tof_sims_studio.pipeline.depth_profile import summarize_calibrated_depth_windows
from tof_sims_studio.pipeline.report_volume import build_calibrated_ion_volume
from tof_sims_studio.qc import run_phi_raw_qc
from tof_sims_studio.reporting.cube_render import (
    make_axis_icon,
    render_ion_cube,
    validate_render_params,
)
from tof_sims_studio.results import (
    PackageStatus,
    Provenance,
    ResultPackage,
    ResultPackageWriter,
)
from tof_sims_studio.results.naming import report_package_name

PIPELINE_VERSION = "targeted_ion_report_v1"
MAX_IONS = 32
PALETTE = ["#e33a35", "#2ca02c", "#1f77b4", "#9467bd", "#ff7f0e",
           "#17becf", "#e377c2", "#8c564b", "#bcbd22", "#7f7f7f"]
POLARITY_CN = {"positive": "正离子模式", "negative": "负离子模式"}
_HOSTILE = set('/\\?%*:|"<>')


def validate_ions(ions: Any) -> list[tuple[str, float, float]]:
    """Normalize ``[(label, lo, hi)]`` entries with product-side guard rails."""
    if not isinstance(ions, (list, tuple)) or not 1 <= len(ions) <= MAX_IONS:
        raise ValueError(f"ions must contain 1..{MAX_IONS} entries")
    seen: set[str] = set()
    specs: list[tuple[str, float, float]] = []
    for entry in ions:
        try:
            label_raw, lo_raw, hi_raw = entry
        except (TypeError, ValueError) as exc:
            raise ValueError("each ion must be a (label, lo, hi) triple") from exc
        label = str(label_raw).strip()
        if not label or len(label) > 64:
            raise ValueError("ion labels must be 1..64 characters")
        if label in seen:
            raise ValueError(f"duplicate ion label: {label}")
        lo, hi = float(lo_raw), float(hi_raw)
        if not (math.isfinite(lo) and math.isfinite(hi) and hi > lo and lo >= 0):
            raise ValueError(f"ion window must be finite with 0 <= lo < hi: {label}")
        seen.add(label)
        specs.append((label, lo, hi))
    return specs


def _safe_filename(label: str) -> str:
    return "".join("_" if char in _HOSTILE else char for char in label).strip() or "ion"


def _source_hash(path: Path, should_cancel: CancelCheck | None) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1_048_576), b""):
            raise_if_cancelled(should_cancel)
            hasher.update(chunk)
    return hasher.hexdigest()


def _write_depth_txt(path: Path, raw_name: str, polarity_cn: str, calibration: dict,
                     specs: list[tuple[str, float, float]], curves) -> None:
    rms = calibration.get("rms_residual_ppm")
    rms = f"{float(rms):.2f}" if isinstance(rms, (int, float)) else "—"
    lines = [
        "# TOF-SIMS 深度曲线原始数据（逐 cycle 事件级精确积分）",
        f"# 样品: {raw_name} · {polarity_cn}",
        f"# 校准: status={calibration.get('status')} · sqrt_slope={calibration.get('sqrt_slope')}"
        f" · sqrt_intercept={calibration.get('sqrt_intercept')}"
        f" · RMS={rms} ppm · {calibration.get('matched_lock_count', '—')} 锚点",
        "# 窗口(校准后质量轴, Da): "
        + "；".join(f"{label} [{lo:.4f}, {hi:.4f}]" for label, lo, hi in specs),
        f"# 生成: tof_sims_studio {PIPELINE_VERSION} summarize_calibrated_depth_windows",
    ]
    tic = np.asarray(curves.tic_by_cycle)
    cols = [np.asarray(curves.counts_by_cycle[label]) for label, _, _ in specs]
    data = ["\t".join(["cycle", "TIC"] + [label for label, _, _ in specs])]
    for c in range(len(tic)):
        data.append("\t".join([str(c), str(int(tic[c]))]
                              + [str(int(col[c])) for col in cols]))
    path.write_text("\n".join(lines + data) + "\n", encoding="utf-8-sig")


def _write_depth_png(path: Path, specs, curves, colors) -> None:
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(11.5, 6.2), dpi=150)
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(1, 1, 1)
    tic = np.asarray(curves.tic_by_cycle)
    for (label, _, _), color in zip(specs, colors):
        counts = np.asarray(curves.counts_by_cycle[label])
        ax.plot(counts, lw=1.8, color=color, label=f"{label} (Σ{int(counts.sum()):,})")
    ax.plot(tic, lw=1.2, color="0.6", alpha=0.85,
            label=f"Total ion counts (Σ{int(tic.sum()):,})")
    ax.set_xlim(0, max(len(tic) - 1, 1))   # X axis starts at cycle 0
    ax.set_yscale("log")
    ax.set_xlabel("Cycle")
    ax.set_ylabel("Counts per cycle (log)")
    ax.grid(alpha=0.25, which="both")
    ax.legend(fontsize=9, ncol=2)
    fig.tight_layout()
    fig.savefig(path)


def _add_header(slide, title: str, subtitle: str = "") -> None:
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt

    box = slide.shapes.add_textbox(Inches(0.35), Inches(0.12), Inches(12.6), Inches(0.8))
    tf = box.text_frame
    tf.paragraphs[0].text = title
    tf.paragraphs[0].font.size = Pt(22)
    tf.paragraphs[0].font.bold = True
    if subtitle:
        sub = tf.add_paragraph()
        sub.text = subtitle
        sub.font.size = Pt(11)
        sub.font.color.rgb = RGBColor(0x55, 0x5F, 0x6E)


def _write_pptx(path: Path, stem: str, polarity_cn: str, n_cycles: int,
                calibration: dict, depth_png: Path, renders: list[dict],
                axis_png: Path) -> None:
    from pptx import Presentation
    from pptx.enum.text import PP_ALIGN
    from pptx.util import Emu, Inches, Pt

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    slide = prs.slides.add_slide(blank)
    rms = calibration.get("rms_residual_ppm")
    rms = f"{float(rms):.2f}" if isinstance(rms, (int, float)) else "—"
    _add_header(slide, f"{stem} · {polarity_cn} · 目标离子深度曲线",
                f"{stem} · 校准 RMS {rms} ppm（{calibration.get('matched_lock_count', '—')} 锚点）"
                f" · {n_cycles} cycles · 事件级精确积分")
    pic_w = Inches(10.4)
    slide.shapes.add_picture(str(depth_png), int((prs.slide_width - pic_w) / 2),
                             Inches(1.0), width=pic_w)

    per_page = 2
    pages = max((len(renders) + per_page - 1) // per_page, 0)
    for page in range(pages):
        slide = prs.slides.add_slide(blank)
        chunk = renders[page * per_page:(page + 1) * per_page]
        _add_header(slide, f"{stem} · {polarity_cn} · 目标离子 3D 分布（{page + 1}/{pages}）",
                    "颜色深浅/透明度 ∝ 局部离子密度；稀疏离子为逐体素点云 · "
                    "Z = cycle 表面在上（显示拉伸，非物理标定）")
        cell_w = int(Inches(12.63) / 2)
        label_h = Emu(int(Inches(0.34)))
        axis_h = Emu(int(Inches(0.58)))
        img_h = int(Inches(6.08)) - label_h - axis_h
        top = Inches(0.95)
        for i, record in enumerate(chunk):
            x = Inches(0.35) + i * cell_w
            if record.get("png"):
                pic = slide.shapes.add_picture(record["png"], x, top, height=img_h)
                pic.left = int(x + (cell_w - pic.width) / 2)
                ax_pic = slide.shapes.add_picture(str(axis_png), x, top + img_h,
                                                  height=axis_h)
                ax_pic.left = int(x + (cell_w - ax_pic.width) / 2)
            box = slide.shapes.add_textbox(x, top + img_h + axis_h, cell_w, label_h)
            tf = box.text_frame
            total = record["total_counts"]
            tf.paragraphs[0].text = (f"{record['label']}  ·  窗口 "
                                     f"[{record['window'][0]:.4f}, {record['window'][1]:.4f}]"
                                     f"  ·  Σ{total:,}" if total else
                                     f"{record['label']}  ·  窗口内无计数")
            tf.paragraphs[0].alignment = PP_ALIGN.CENTER
            for run in tf.paragraphs[0].runs:
                run.font.size = Pt(13)
    prs.save(str(path))


def build_ion_report(
    raw_path: str | Path,
    *,
    ions: Any,
    calibration: dict | None = None,
    polarity: str = "Unknown",
    output_root: str | Path,
    max_cycles: int = 0,
    render_params: Any = None,
    should_cancel: CancelCheck | None = None,
    progress_cb: ReportProgress | None = None,
) -> dict:
    """Build the targeted-ion report package; returns paths + audit records.

    ``ions`` is a list of ``(label, lo, hi)`` windows on the displayed
    (calibrated) mass axis. ``max_cycles`` <= 0 keeps every acquired cycle.
    ``render_params`` optionally overrides the cube renderer's accepted
    defaults (validated by ``reporting.cube_render.validate_render_params``)
    and is recorded in the audit trail.
    """
    raise_if_cancelled(should_cancel)
    raw_path, output_root = Path(raw_path), Path(output_root)
    _ensure_output_root_chain_safe(output_root)
    specs = validate_ions(ions)
    cube_params = validate_render_params(render_params)
    calibration = dict(calibration or {"status": "not_applied"})
    polarity_cn = POLARITY_CN.get(str(polarity).strip().lower(), str(polarity))

    _report_progress(progress_cb, 0.02, "ionreport.qc")
    qc = run_phi_raw_qc(raw_path)
    _validate_supported_qc(qc)
    package_root = _reserve_next_package_root(
        output_root / report_package_name(raw_path.stem, prefix="ion"))
    package = ResultPackage.create(
        root=package_root, project_name=raw_path.stem, input_files=[raw_path],
        data_type=qc.data_type, pipeline_version=PIPELINE_VERSION)
    pptx_name = f"{package_root.name}_报告.pptx"
    package = replace(package, report=pptx_name)
    writer = ResultPackageWriter(package)
    writer.initialize()

    depth_progress = _phase_progress(progress_cb, 0.05, 0.40, "ionreport.depth")
    curves, evidence = summarize_calibrated_depth_windows(
        raw_path, specs, calibration=calibration,
        progress_cb=depth_progress, should_cancel=should_cancel)
    n_cycles = int(len(curves.tic_by_cycle))
    cycles_for_volume = n_cycles if max_cycles <= 0 else min(int(max_cycles), n_cycles)

    _write_depth_txt(package_root / "深度曲线数据.txt", raw_path.name, polarity_cn,
                     calibration, specs, curves)
    colors = [PALETTE[i % len(PALETTE)] for i in range(len(specs))]
    depth_png = package_root / "深度曲线.png"
    _write_depth_png(depth_png, specs, curves, colors)

    cube_dir = package_root / "3D图"
    cube_dir.mkdir(parents=True, exist_ok=True)
    renders: list[dict] = []
    for index, ((label, lo, hi), color) in enumerate(zip(specs, colors)):
        raise_if_cancelled(should_cancel)
        _report_progress(progress_cb, 0.40 + 0.45 * index / len(specs),
                         "ionreport.volumes")
        result, vol_evidence = build_calibrated_ion_volume(
            raw_path, mass=(lo + hi) / 2.0, lo=lo, hi=hi,
            calibration=calibration, max_cycles=cycles_for_volume,
            should_cancel=should_cancel)
        volume = np.asarray(result.volume)
        total = int(volume.sum())
        record: dict[str, Any] = {
            "label": label, "window": [lo, hi], "total_counts": total,
            "shape": [int(v) for v in volume.shape],
            "source_window": vol_evidence.get("window") or None,
            "color": color, "png": None, "mode": "empty",
        }
        if total:
            png = cube_dir / f"3D_{_safe_filename(label)}.png"
            info = render_ion_cube(volume, png, color, label, params=cube_params)
            record.update({"png": str(png), "mode": info["mode"]})
            if "p98" in info:
                record["render"] = {"p98": info["p98"], "gamma": info["gamma"],
                                    "tau": info["tau"], "params": info["params"]}
        renders.append(record)

    axis_png = cube_dir / "axis_icon.png"
    make_axis_icon(axis_png)
    _report_progress(progress_cb, 0.87, "ionreport.pptx")
    pptx_path = package_root / pptx_name
    _write_pptx(pptx_path, raw_path.stem, polarity_cn, n_cycles, calibration,
                depth_png, renders, axis_png)

    warnings = [{"level": "warning",
                 "message": "Targeted-ion report: depth and 3D evidence for the "
                            "requested windows only; not a full-spectrum review."}]
    warnings.extend({"level": "warning", "message": str(w)} for w in qc.warnings)
    empty = [r["label"] for r in renders if not r["total_counts"]]
    if empty:
        warnings.append({"level": "warning",
                         "message": f"No counts inside the windows of: {', '.join(empty)}"})

    _report_progress(progress_cb, 0.93, "ionreport.audit")
    source_hash = _source_hash(raw_path, should_cancel)
    writer.write_parameters({
        "method": "targeted_ion_report",
        "source_file": str(raw_path), "source_sha256": source_hash,
        "polarity": polarity, "ions": [
            {"label": label, "lo": lo, "hi": hi} for label, lo, hi in specs],
        "mass_calibration": calibration, "max_cycles": cycles_for_volume,
        "render_params": {k: getattr(cube_params, k)
                          for k in cube_params.__dataclass_fields__},
        "pipeline_version": PIPELINE_VERSION,
    })
    writer.write_json("审计_summary.json", {
        "source": str(raw_path), "polarity": polarity, "n_cycles": n_cycles,
        "calibration": calibration, "ions": renders,
        "segmentation": evidence.get("integration"),
        "curves_total_counts": {
            label: int(np.asarray(curves.counts_by_cycle[label]).sum())
            for label, _, _ in specs},
        "warnings": warnings, "pipeline_version": PIPELINE_VERSION,
    })
    writer.write_provenance(Provenance(
        parser="phi_raw_v1", input_file_hash=source_hash,
        kernels={"report": PIPELINE_VERSION},
        runtime={"python": platform.python_version(), "platform": platform.platform(),
                 "mass_calibration": calibration}))
    writer.write_warnings(warnings)
    raise_if_cancelled(should_cancel)
    status = PackageStatus.COMPLETED_WITH_WARNINGS
    writer.write_json("manifest.json", {
        **package.manifest_dict(status), "method": "targeted_ion_report",
        "artifacts": {"pptx": pptx_name, "depth_txt": "深度曲线数据.txt",
                      "depth_png": "深度曲线.png", "cubes_dir": "3D图",
                      "audit": "审计_summary.json"},
        "source_sha256": source_hash,
    })

    _report_progress(progress_cb, 0.97, "ionreport.zip")
    zip_path = package_root / f"{package_root.name}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file in sorted(package_root.rglob("*")):
            if file.is_file() and file != zip_path:
                zf.write(file, file.relative_to(package_root))
    return {
        "package_root": str(package_root), "pptx_path": str(pptx_path),
        "zip_path": str(zip_path), "ions": renders, "n_cycles": n_cycles,
        "status": status.value, "warnings": warnings,
    }
