"""HTML report renderer for TOF-SIMS Studio."""

from __future__ import annotations

import json
import re
from html import escape
from pathlib import Path
from urllib.parse import urlparse
from typing import Any

from tof_sims_studio.reporting.figure_captions import (
    depth_curve_caption, kmeans_caption, pca_caption, volume_caption,
)


def _escape(value: Any) -> str:
    return escape(str(value), quote=True)


def _render_manifest(manifest: dict[str, Any]) -> str:
    rows = []
    for key, value in manifest.items():
        rows.append(
            "<tr>"
            f"<th>{_escape(key)}</th>"
            f"<td>{_escape(value)}</td>"
            "</tr>"
        )
    if not rows:
        rows.append("<tr><td colspan=\"2\">No manifest entries</td></tr>")
    return "\n".join(rows)


def _render_qc_summary(qc_summary: dict[str, Any]) -> str:
    lines = json.dumps(qc_summary, ensure_ascii=False, indent=2, sort_keys=True)
    return (
        '<details class="qc-evidence"><summary>QC evidence (JSON)</summary>'
        f"<pre>{_escape(lines)}</pre></details>"
    )


def _sanitize_artifact_path(path: str | None) -> str | None:
    if path is None:
        return None

    artifact_path = str(path).strip()
    if not artifact_path:
        return None

    parsed = urlparse(artifact_path)
    if parsed.scheme:
        return None
    if parsed.netloc:
        return None
    if artifact_path.startswith(("/", "\\")):
        return None
    if re.match(r"^[A-Za-z]:[\\/]", artifact_path):
        return None
    normalized = artifact_path.replace("\\", "/")
    if normalized.startswith("//"):
        return None
    if ".." in normalized.split("/"):
        return None
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", normalized):
        return None

    return normalized


def _render_warning_items(warnings: list[dict[str, Any] | str]) -> str:
    if not warnings:
        return "<p>No warnings.</p>"
    items = []
    for warning in warnings:
        if isinstance(warning, str):
            items.append(f"<li>{_escape(warning)}</li>")
            continue
        if isinstance(warning, dict):
            serial = json.dumps(warning, ensure_ascii=False, indent=2, sort_keys=True)
            items.append(f"<li><pre>{_escape(serial)}</pre></li>")
            continue
        items.append(f"<li>{_escape(repr(warning))}</li>")
    return "<ul>\n" + "\n".join(items) + "\n</ul>"


def _render_overview(artifacts: dict[str, Any]) -> str:
    tic = artifacts.get("tic")
    total_spectrum = artifacts.get("total_spectrum")
    peaks = artifacts.get("peaks")
    annotated_peaks = artifacts.get("annotated_peaks")
    formula_candidates = artifacts.get("formula_candidates")
    reference_spectrum_matches = artifacts.get("reference_spectrum_matches")
    peak_annotation_qc = artifacts.get("peak_annotation_qc")
    annotated_peak_count = artifacts.get("annotated_peak_count")
    unmatched_peak_count = artifacts.get("unmatched_peak_count")

    figure_cards = []
    if tic:
        figure_cards.append(_render_figure(tic, "TIC", alt="TIC image"))
    if total_spectrum:
        figure_cards.append(_render_figure(total_spectrum, "Total Spectrum", alt="Total spectrum image"))

    for record in artifacts.get("ion_image_renders") or []:
        if not isinstance(record, dict):
            continue
        caption = f"Ion image {record.get('ion_label', '')} m/z {record.get('mass', '')}"
        window = record.get("display_window")
        if isinstance(window, (list, tuple)) and len(window) == 2:
            caption += f" | displayed window [{window[0]}, {window[1]}] amu"
        if record.get("total_counts") is not None:
            caption += f" | total counts: {record['total_counts']}"
        if record.get("integration_method") == "inclusive_raw_event_mass_bounds":
            if record.get("all_cycles") is True:
                caption += f" | all {record.get('n_cycles', '—')} cycles, exact RAW events"
            else:
                caption += " | exact RAW events, cycle scope unavailable"
            if record.get("invalid_spatial_events"):
                caption += f" | unprojected events: {record['invalid_spatial_events']}"
        elif record.get("integration_method") == "dataset_histogram_mass_bins":
            caption += f" | current dataset mass bins, cycle {record.get('cycle', 0)}"
        else:
            caption += " | integration scope unavailable"
        figure_cards.append(_render_figure(record.get("path"), caption))

    # 3D ion-volume renders (napari or matplotlib fallback montages).
    volume_records = artifacts.get("ion_volume_renders") or []
    for record in volume_records:
        if not isinstance(record, dict):
            continue
        image_ref = record.get("png") or record.get("path")
        safe_png = _sanitize_artifact_path(str(image_ref or ""))
        if not safe_png:
            continue
        render_kind = record.get("render") or "3D ion volume"
        caption = volume_caption(record)
        turntable = _sanitize_artifact_path(str(record.get("turntable", "")))
        turntable_html = ""
        if turntable:
            turntable_html = (
                f'<p class="vol-turntable">Turntable: '
                f'<a href="{_escape(turntable)}">{_escape("rotation animation")}</a></p>'
            )
        figure_cards.append(
            "<figure>"
            f"<figcaption>{_escape(caption)} ({_escape(render_kind)})</figcaption>"
            f"{_render_original_image_link(safe_png, caption)}"
            f"{turntable_html}"
            "</figure>"
        )

    for record in artifacts.get("pca_renders") or []:
        if isinstance(record, dict):
            figure_cards.append(_render_figure(record.get("path"), pca_caption(record)))
    cluster = artifacts.get("kmeans_render")
    if isinstance(cluster, dict):
        figure_cards.append(_render_figure(cluster.get("path"), kmeans_caption(cluster)))

    for key, label in (("pca_explained_variance", "Download PCA explained variance"),
                       ("kmeans_labels_csv", "Download K-Means labels")):
        if artifacts.get(key):
            figure_cards.append(_render_artifact_link(label, artifacts[key]))

    if not figure_cards:
        figure_cards.append("<p>No figure artifacts were provided.</p>")

    if peaks:
        safe_peaks = _sanitize_artifact_path(peaks)
        if safe_peaks:
            peaks_block = (
                "<p>"
                f'Peaks table: <a href="{_escape(safe_peaks)}">'
                "Download peaks output</a>"
                f" ({_escape(safe_peaks)})</p>"
            )
        else:
            peaks_block = "<p>Artifact omitted: unsafe path</p>"
    else:
        peaks_block = "<p>No peaks artifact was provided.</p>"

    annotation_links = []
    for artifact_path, label in (
        (artifacts.get("ion_images_json"), "Download ion-image windows, counts and provenance"),
        (annotated_peaks, "Download annotated peaks"),
        (formula_candidates, "Download formula candidates"),
        (reference_spectrum_matches, "Download reference spectrum matches"),
        (peak_annotation_qc, "Download peak annotation QC"),
    ):
        if artifact_path:
            annotation_links.append(_render_artifact_link(label, artifact_path))
    annotation_block = "\n".join(annotation_links)
    if annotated_peak_count is not None:
        annotation_block = (
            "<p><strong>Peak annotation:</strong> "
            f"{_escape(annotated_peak_count)} peaks processed, "
            f"{_escape(unmatched_peak_count if unmatched_peak_count is not None else 0)} unmatched. "
            "Formula labels are ranked candidates pending validation.</p>"
            + annotation_block
        )

    return (
        "<section class=\"grid\">"
        + "\n".join(figure_cards)
        + "</section>"
        + peaks_block
        + annotation_block
    )


def _render_artifact_link(label: str, artifact_path: Any) -> str:
    safe_path = _sanitize_artifact_path(str(artifact_path)) if artifact_path else None
    if not safe_path:
        return "<p>Artifact omitted: unsafe path</p>"
    return (
        "<p>"
        f'<a href="{_escape(safe_path)}">{_escape(label)}</a>'
        f" ({_escape(safe_path)})</p>"
    )


def _render_original_image_link(safe_path: str, alt: str) -> str:
    """Link a validated package image to its original resolution without scripts."""
    return (
        f'<a class="figure-image-link" href="{_escape(safe_path)}" '
        'target="_blank" rel="noopener noreferrer" '
        f'aria-label="{_escape(f"Open original image in a new tab: {alt}")}">'
        f'<img src="{_escape(safe_path)}" alt="{_escape(alt)}" />'
        '<span class="figure-open-label">Open original image &#8599;</span>'
        "</a>"
    )


def _render_figure(path: Any, caption: str, *, alt: str | None = None) -> str:
    safe_path = _sanitize_artifact_path(str(path)) if path else None
    if not safe_path:
        return "<p>Artifact omitted: unsafe path</p>"
    return (
        "<figure>"
        f"<figcaption>{_escape(caption)}</figcaption>"
        f"{_render_original_image_link(safe_path, alt or caption)}"
        "</figure>"
    )


def _render_depth_profile(artifacts: dict[str, Any]) -> str:
    if not any(key.startswith("depth_") for key in artifacts):
        return ""

    figure_cards = []
    if artifacts.get("depth_tic"):
        figure_cards.append(_render_figure(artifacts["depth_tic"], "TIC by Cycle"))

    for entry in artifacts.get("depth_peak_curves", []):
        if not isinstance(entry, dict):
            continue
        figure_cards.append(_render_figure(entry.get("path"), depth_curve_caption(entry)))

    for entry in artifacts.get("depth_representative_images", []):
        if not isinstance(entry, dict):
            continue
        cycle = entry.get("cycle", "")
        figure_cards.append(_render_figure(entry.get("path"), f"Representative Cycle {cycle}"))

    if not figure_cards:
        figure_cards.append("<p>No depth figure artifacts were provided.</p>")

    links = []
    for key, label in (
        ("depth_tic_csv", "Download TIC by cycle"),
        ("depth_cycle_forensics_csv", "Download cycle forensics CSV"),
        ("depth_cycle_forensics_json", "Download cycle forensics JSON"),
        ("depth_peaks_csv", "Download depth peaks"),
        ("depth_peak_curves_csv", "Download peak depth curves"),
    ):
        if artifacts.get(key):
            links.append(_render_artifact_link(label, artifacts[key]))

    segmentation = artifacts.get("depth_segmentation", {})
    segmentation_block = ""
    if segmentation:
        lines = json.dumps(segmentation, ensure_ascii=False, indent=2, sort_keys=True)
        segmentation_block = (
            "<h3>Segmentation Evidence</h3>"
            f"<pre>{_escape(lines)}</pre>"
        )

    return (
        "<section class=\"grid\">"
        + "\n".join(figure_cards)
        + "</section>"
        + "\n".join(links)
        + segmentation_block
    )


def _render_acquisition_metadata(artifacts: dict[str, Any]) -> str:
    links = []
    for key, label in (
        ("raw_test_info_json", "Download complete RAW test information JSON"),
        ("raw_test_info_txt", "Download complete RAW test information text"),
    ):
        if artifacts.get(key):
            links.append(_render_artifact_link(label, artifacts[key]))
    if not links:
        return ""
    return "\n".join(links)


def _render_tofdr_knowledge_assets(artifacts: dict[str, Any]) -> str:
    learning = artifacts.get("tofdr_learning_assets")
    reference = artifacts.get("tofdr_reference_library")
    if not isinstance(learning, dict) and not isinstance(reference, dict):
        return ""

    rows = []
    if isinstance(learning, dict):
        rows.extend(
            [
                ("ML asset status", learning.get("status", "")),
                ("ML models", learning.get("model_count", 0)),
                ("ML mass windows", learning.get("mass_window_count", 0)),
            ]
        )
    if isinstance(reference, dict):
        rows.extend(
            [
                ("Reference library status", reference.get("status", "")),
                ("Reference spectra", reference.get("spectra_count", 0)),
                ("Structure records", reference.get("structure_count", 0)),
            ]
        )
    table_rows = "\n".join(
        "<tr>"
        f"<th>{_escape(label)}</th>"
        f"<td>{_escape(value)}</td>"
        "</tr>"
        for label, value in rows
    )
    return (
        "<table>"
        "<thead><tr><th>Asset</th><th>Status</th></tr></thead>"
        f"<tbody>{table_rows}</tbody>"
        "</table>"
    )


def _resolve_artifact_mapping(
    value: Any, package_root: Path | None
) -> dict[str, Any] | None:
    """Return an artifact's contents whether it is inlined or a path reference.

    Artifacts are recorded as *paths* relative to the package root, not as
    embedded objects. Guarding a read with ``isinstance(value, dict)`` therefore
    never fires, which silently turned every fact drawn from such an artifact
    into its "absent" branch. Returns None when the artifact genuinely cannot be
    read, so the caller can say "unavailable" instead of asserting a negative.
    """
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value.strip() or package_root is None:
        return None
    try:
        candidate = _sanitize_artifact_path(value)
    except Exception:  # noqa: BLE001 - a malformed reference is simply unreadable
        return None
    if candidate is None:
        return None
    try:
        root = Path(package_root).resolve()
        target = (root / candidate).resolve()
        # Package-relative spelling alone is insufficient: a junction/symlink
        # can redirect a permitted-looking QC path outside the result package.
        target.relative_to(root)
        loaded = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, RuntimeError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _render_methods_section(
    manifest: dict[str, Any],
    qc_summary: dict[str, Any],
    artifacts: dict[str, Any],
    package_root: Path | None = None,
) -> str:
    """Render a data-driven Methods section from the manifest + QC + artifacts."""
    items: list[str] = []

    # Data source. The manifest key is "input_files" (plural); asking for the
    # singular form always missed and rendered the em-dash placeholder.
    inputs = manifest.get("input_files") or manifest.get("input_file")
    if isinstance(inputs, (list, tuple)):
        input_file = ", ".join(str(entry) for entry in inputs) or "—"
    else:
        input_file = inputs or artifacts.get("source_file") or "—"
    data_type = artifacts.get("data_type") or qc_summary.get("data_type") or "spectrum"
    items.append(
        f"<li><strong>Data source:</strong> PHI nanoTOF RAW file "
        f"&ldquo;{_escape(str(input_file))}&rdquo; "
        f"({_escape(str(data_type))} mode).</li>"
    )

    # Parsing + QC.
    checks = qc_summary.get("checks", {}) if isinstance(qc_summary, dict) else {}
    valid_frac = checks.get("valid_event_fraction")
    if valid_frac is not None:
        items.append(
            f"<li><strong>Event parsing:</strong> Header and event-stream parsed "
            f"with a valid-event fraction of {float(valid_frac) * 100:.2f}%.</li>"
        )
    else:
        items.append(
            "<li><strong>Event parsing:</strong> Header and event-stream validated.</li>"
        )

    # Mass calibration. Never assert "no calibration" from a failed read: that
    # is the one statement the report must not make when it cannot tell.
    annotation_qc = _resolve_artifact_mapping(
        artifacts.get("peak_annotation_qc"), package_root
    )
    if annotation_qc is None:
        items.append(
            "<li><strong>Mass calibration:</strong> Calibration record unavailable "
            "for this run; see qc/peak_annotation.json in the result package.</li>"
        )
    else:
        cal = annotation_qc.get("mass_calibration", {})
        cal = cal if isinstance(cal, dict) else {}
        cal_status = cal.get("status", "not_applied")
        if cal_status == "applied":
            raw_rms = cal.get("rms_residual_ppm")
            rms_ppm = f"{float(raw_rms):.2f}" if isinstance(raw_rms, (int, float)) else "—"
            n_locks = cal.get("matched_lock_count", "—")
            items.append(
                f"<li><strong>Mass calibration:</strong> Lock-mass calibration applied "
                f"(sqrt-mass model, {n_locks} anchor masses, "
                f"RMS residual {rms_ppm} ppm).</li>"
            )
        elif cal_status == "skipped":
            items.append(
                "<li><strong>Mass calibration:</strong> Incoming mass axis already "
                "calibrated; no lock-mass re-fit performed.</li>"
            )
        else:
            items.append(
                "<li><strong>Mass calibration:</strong> Vendor header calibration used "
                f"(lock-mass re-calibration {_escape(str(cal_status))}).</li>"
            )

    # Annotation.
    peak_count = annotation_qc.get("peak_count") if annotation_qc else None
    if peak_count is not None:
        unmatched = (annotation_qc or {}).get("unmatched_peak_count", 0)
        reviewed = (annotation_qc or {}).get("peak_table_source") == "current_reviewed_peak_list"
        peak_description = "peaks in the current reviewed list" if reviewed else "peaks detected"
        items.append(
            f"<li><strong>Peak annotation:</strong> {peak_count} {peak_description}; "
            f"{int(peak_count) - int(unmatched)} assigned formula candidates, "
            f"{unmatched} unmatched. Candidates are ranked, not definitive.</li>"
        )

    # Multivariate (if present).
    analyses = []
    if artifacts.get("pca_renders"):
        analyses.append("PCA")
    if artifacts.get("kmeans_render"):
        analyses.append("K-Means")
    if analyses:
        items.append(
            f"<li><strong>Multivariate analysis:</strong> {' and '.join(analyses)} performed "
            "on cycle 0 of the mass-binned spectral cube; see the recorded outputs.</li>"
        )

    # Report generation.
    sw_version = manifest.get("software_version", "—")
    items.append(
        f"<li><strong>Report:</strong> Generated by TOF-SIMS Studio v{_escape(str(sw_version))} "
        f"on {_escape(str(manifest.get('created_at', '—')))}.</li>"
    )

    return "<ul>" + "".join(items) + "</ul>"


def render_html_report(
    output_path: str | Path,
    *,
    title: str,
    manifest: dict[str, Any],
    qc_summary: dict[str, Any],
    artifacts: dict[str, Any],
    warnings: list[dict[str, Any] | str],
) -> Path:
    """Render a minimal static HTML report and return its path."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    escaped_title = _escape(title)
    safe_toc = _render_manifest(manifest)
    safe_qc = _render_qc_summary(qc_summary)
    safe_overview = _render_overview(artifacts)
    safe_depth_profile = _render_depth_profile(artifacts)
    safe_acquisition_metadata = _render_acquisition_metadata(artifacts)
    safe_tofdr_knowledge_assets = _render_tofdr_knowledge_assets(artifacts)
    depth_section = (
        f'<section class="panel"><h2>Depth Profile</h2>{safe_depth_profile}</section>'
        if safe_depth_profile
        else ""
    )
    metadata_section = (
        f'<section class="panel"><h2>Acquisition Metadata</h2>{safe_acquisition_metadata}</section>'
        if safe_acquisition_metadata
        else ""
    )
    knowledge_section = (
        f'<section class="panel"><h2>TOF-DR Knowledge Assets</h2>{safe_tofdr_knowledge_assets}</section>'
        if safe_tofdr_knowledge_assets
        else ""
    )
    safe_warnings = _render_warning_items(warnings)

    # Artifacts are recorded as paths relative to the package root, which is the
    # directory the report itself is written into.
    methods = _render_methods_section(
        manifest, qc_summary, artifacts, package_root=output_path.parent
    )

    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{escaped_title}</title>
  <style>
    :root {{
      --bg: #0b1220;
      --panel: #141f34;
      --line: #2f4468;
      --text: #ecf2ff;
      --subtext: #9fb2d8;
      --chip: #223456;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: "Segoe UI", "Microsoft YaHei", Arial, sans-serif;
      background: radial-gradient(circle at top right, #1a2a45, var(--bg) 52%);
      color: var(--text);
      line-height: 1.55;
      overflow-wrap: anywhere;
    }}
    .wrap {{
      max-width: 980px;
      margin: 0 auto;
      padding: 2rem 1.2rem 3rem;
    }}
    .panel {{
      background: rgba(20, 31, 52, 0.9);
      border: 1px solid var(--line);
      border-radius: 10px;
      padding: 1rem;
      margin-bottom: 1rem;
    }}
    h1, h2, h3 {{
      margin: 0.2rem 0 0.8rem;
    }}
    h1 {{ letter-spacing: 0.08em; }}
    table {{
      width: 100%;
      table-layout: fixed;
      border-collapse: collapse;
    }}
    th, td {{
      border: 1px solid var(--line);
      text-align: left;
      padding: 0.55rem;
      vertical-align: top;
    }}
    th {{ width: 32%; }}
    thead th {{
      background: var(--chip);
    }}
    .artifact-item {{
      margin-bottom: 0.4rem;
    }}
    a {{
      color: #8bd3ff;
    }}
    a:focus-visible {{
      outline: 2px solid #8bd3ff;
      outline-offset: 3px;
    }}
    pre {{
      white-space: pre-wrap;
      background: #0a1325;
      border: 1px solid var(--line);
      padding: 0.75rem;
      border-radius: 8px;
      overflow: auto;
    }}
    summary {{
      cursor: pointer;
      padding: 0.5rem 0;
      color: #8bd3ff;
    }}
    summary:focus-visible {{
      outline: 2px solid #8bd3ff;
      outline-offset: 3px;
    }}
    .grid {{
      display: grid;
      gap: 1rem;
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }}
    figure {{
      margin: 0;
      min-width: 0;
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 0.5rem;
      background: #0f1b30;
    }}
    figcaption {{
      padding: 0.2rem 0.25rem 0.65rem;
      font-size: 0.875rem;
      line-height: 1.6;
    }}
    .figure-image-link {{
      display: block;
      border-radius: 6px;
      text-decoration: none;
    }}
    figure img {{
      display: block;
      width: 100%;
      height: auto;
      border-radius: 6px;
      border: 1px solid #1e2f4c;
    }}
    .figure-open-label {{
      display: block;
      padding: 0.55rem 0.25rem 0.2rem;
      font-size: 0.8125rem;
      text-decoration: underline;
      text-underline-offset: 0.2em;
    }}
    @media (max-width: 700px) {{
      .wrap {{ padding: 1rem 0.75rem 2rem; }}
      .panel {{ padding: 0.75rem; }}
      .grid {{ grid-template-columns: minmax(0, 1fr); }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <section class="panel">
      <h1>TOF-SIMS Studio</h1>
      <p>Report: {escaped_title}</p>
    </section>

    <section class="panel">
      <h2>Warnings</h2>
      {safe_warnings}
    </section>

    <section class="panel">
      <h2>Overview</h2>
      {safe_overview}
    </section>

    {depth_section}

    <section class="panel">
      <h2>Executive Summary</h2>
      <p>This report summarizes the processing outputs and quality controls for the input project.</p>
      <table>
        <thead>
          <tr><th>Manifest Field</th><th>Value</th></tr>
        </thead>
        <tbody>
          {safe_toc}
        </tbody>
      </table>
    </section>

    <section class="panel">
      <h2>QC Summary</h2>
      {safe_qc}
    </section>

    {metadata_section}

    {knowledge_section}

    <section class="panel">
      <h2>Methods</h2>
      {methods}
    </section>
  </div>
</body>
</html>
"""

    output_path.write_text(html, encoding="utf-8")
    return output_path
