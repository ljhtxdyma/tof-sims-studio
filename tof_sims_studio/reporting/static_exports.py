"""Static PDF and PPTX report exporters."""
from __future__ import annotations

import os
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from tof_sims_studio.reporting.figure_captions import (
    depth_curve_caption, kmeans_caption, pca_caption, volume_caption,
)


def export_static_report_pdf(
    output_path: str | Path,
    *,
    title: str,
    manifest: dict[str, Any],
    artifacts: dict[str, Any],
    warnings: list[dict[str, Any] | str],
    package_root: str | Path,
) -> Path:
    """Export a lightweight static PDF report from generated artifacts."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    package_root = Path(package_root)
    figures = _collect_figure_artifacts(package_root, artifacts)
    text_font = _pdf_text_font_properties()

    # Stage through a sibling temp file so the destination only appears on full
    # success. PdfPages finalizes the document in __exit__ even when the body
    # raises, so a mid-render failure used to leave a structurally valid but
    # figure-less report.pdf next to a "PDF export skipped" warning.
    staged = output_path.with_name(output_path.name + ".tmp")
    try:
        _render_pdf_pages(staged, title, manifest, warnings, figures, text_font)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise

    os.replace(staged, output_path)
    return output_path


def _render_pdf_pages(staged, title, manifest, warnings, figures, text_font) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.figure import Figure
    from matplotlib.image import imread

    with PdfPages(staged) as pdf:
        lines = [title, "", "Manifest"]
        lines.extend(f"{key}: {value}" for key, value in manifest.items())
        if warnings:
            lines.extend(["", "Warnings"])
            lines.extend(_warning_text(warning) for warning in warnings)
        wrapped = [part for line in lines for part in
                   _wrap_report_text(line, text_font.get_name(), 10, 8.27 * 72 * 0.84)]
        for start in range(0, len(wrapped), 46):
            # Report workers must never ask pyplot to construct a GUI canvas
            # or switch the backend used by the application's live figures.
            fig = Figure(figsize=(8.27, 11.69))
            FigureCanvasAgg(fig)
            try:
                fig.text(
                    0.08, 0.92, "\n".join(wrapped[start:start + 46]),
                    va="top", ha="left", fontsize=10, linespacing=1.4,
                    fontproperties=text_font,
                )
                pdf.savefig(fig)
            finally:
                fig.clear()

        for caption, image_path in figures:
            caption_lines = _wrap_report_text(caption, text_font.get_name(), 12, 11.69 * 72 * 0.84)
            # A long imported ion label is evidence too: move a full caption
            # to preceding pages when it would leave too little image space.
            if len(caption_lines) > 4:
                for start in range(0, len(caption_lines), 24):
                    fig = Figure(figsize=(11.69, 8.27))
                    FigureCanvasAgg(fig)
                    try:
                        fig.text(
                            0.08, 0.92, "\n".join(caption_lines[start:start + 24]),
                            va="top", ha="left", fontsize=12, linespacing=1.4,
                            fontproperties=text_font,
                        )
                        pdf.savefig(fig)
                    finally:
                        fig.clear()
                caption_lines = _figure_identity_lines(
                    caption, text_font.get_name(), 12, 11.69 * 72 * 0.84,
                )
            fig = Figure(figsize=(11.69, 8.27))
            FigureCanvasAgg(fig)
            try:
                if caption_lines:
                    fig.text(
                        0.08, 0.95, "\n".join(caption_lines),
                        va="top", ha="left", fontsize=12, linespacing=1.4,
                        fontproperties=text_font,
                    )
                image_top = 0.92 - len(caption_lines) * 18 / (8.27 * 72)
                ax = fig.add_axes((0.08, 0.08, 0.84, image_top - 0.08))
                ax.axis("off")
                image = imread(image_path)
                ax.imshow(image)
                pdf.savefig(fig)
            finally:
                fig.clear()


def export_static_report_pptx(
    output_path: str | Path,
    *,
    title: str,
    manifest: dict[str, Any],
    artifacts: dict[str, Any],
    warnings: list[dict[str, Any] | str],
    package_root: str | Path,
) -> Path:
    """Export a lightweight PPTX report from generated artifacts."""
    from pptx import Presentation
    from pptx.util import Inches

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    package_root = Path(package_root)
    figures = _collect_figure_artifacts(package_root, artifacts)

    prs = Presentation()
    font = _pdf_text_font_properties().get_name()
    # Measure wrapping using the actual export font; long source paths and CJK
    # text cannot safely be laid out by character count or PowerPoint defaults.
    text_width = 8.6 * 72
    summary_lines = []
    for line in [*(f"{key}: {value}" for key, value in manifest.items()),
                 *(f"Warning: {_warning_text(warning)}" for warning in warnings)]:
        summary_lines.extend(_wrap_report_text(line, font, 16, text_width))

    title_lines = _wrap_report_text(title, font, 28, text_width)
    for index in range(0, len(title_lines), 8):
        title_slide = prs.slides.add_slide(prs.slide_layouts[6])
        _pptx_text_box(title_slide, title_lines[index:index + 8], font, 28,
                       left=0.7, top=1.3, width=8.6, height=4.7, line_height=38)
        _pptx_text_box(title_slide, ["TOF-SIMS Studio automated report"], font, 18,
                       left=0.7, top=6.35, width=8.6, height=0.55, line_height=24)

    # Explicit line spacing and pagination keep every manifest field and
    # warning visible. A default content placeholder silently overflowed.
    chunks = [summary_lines[i:i + 18] for i in range(0, len(summary_lines), 18)] or [[]]
    for index, lines in enumerate(chunks, 1):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        heading = "Summary" if len(chunks) == 1 else f"Summary ({index}/{len(chunks)})"
        _pptx_text_box(slide, [heading], font, 28, left=0.7, top=0.35,
                       width=8.6, height=0.7, line_height=36)
        _pptx_text_box(slide, lines, font, 16, left=0.7, top=1.3,
                       width=8.6, height=5.7, line_height=22)

    for caption, image_path in figures:
        from PIL import Image

        caption_lines = _wrap_report_text(caption, font, 22, text_width)
        # Very long captions get separate evidence pages instead of covering
        # the figure. The ordinary two-line caption fits above the image.
        if len(caption_lines) > 4:
            for start in range(0, len(caption_lines), 14):
                caption_slide = prs.slides.add_slide(prs.slide_layouts[6])
                _pptx_text_box(caption_slide, caption_lines[start:start + 14], font, 22,
                               left=0.7, top=0.5, width=8.6, height=6.3, line_height=30)
            caption_lines = _figure_identity_lines(caption, font, 22, text_width)
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        heading_height = max(0.5, len(caption_lines) * 30 / 72)
        _pptx_text_box(slide, caption_lines, font, 22, left=0.7, top=0.3,
                       width=8.6, height=heading_height, line_height=30)
        image_top = 0.3 + heading_height + 0.2
        max_width = Inches(8.6)
        max_height = prs.slide_height - Inches(image_top + 0.35)
        with Image.open(image_path) as image:
            image_width, image_height = image.size
        scale = min(max_width / image_width, max_height / image_height)
        width, height = int(image_width * scale), int(image_height * scale)
        slide.shapes.add_picture(
            str(image_path), (prs.slide_width - width) // 2,
            Inches(image_top) + (max_height - height) // 2,
            width=width, height=height,
        )

    # Same staging rule as the PDF exporter: a half-written deck must never be
    # left where callers expect a finished one.
    staged = output_path.with_name(output_path.name + ".tmp")
    try:
        prs.save(staged)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
    os.replace(staged, output_path)
    return output_path


def _wrap_report_text(text: str, font: str, size: float, width: float) -> list[str]:
    """Wrap even unbroken paths to a measured point width without dropping text."""
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextToPath

    properties = FontProperties(family=font, size=size)
    measure = TextToPath()
    result = []
    for line in str(text).split("\n"):
        if not line:
            result.append("")
        while line:
            low, high = 1, len(line)
            while low < high:
                middle = (low + high + 1) // 2
                measured = measure.get_text_width_height_descent(line[:middle], properties, False)[0]
                # Leave room for small font-metric differences between viewers.
                if measured <= width * 0.92:
                    low = middle
                else:
                    high = middle - 1
            split = low
            if split < len(line):
                word_break = line.rfind(" ", 0, split + 1)
                if word_break > split // 2:
                    split = word_break + 1
            result.append(line[:split])
            line = line[split:]
    return result


def _figure_identity_lines(caption: str, font: str, size: float, width: float) -> list[str]:
    """Keep a figure identifiable when its complete caption needs separate pages."""
    identity = caption.split(";", 1)[0].split(" — ", 1)[0].split("\n", 1)[0].strip()
    note = " (full caption on preceding pages)"
    lines = _wrap_report_text(identity + note, font, size, width)
    if len(lines) <= 2:
        return lines

    # Truncate only the repeated identity, never the preceding evidence pages.
    # Measure the suffix too so long CJK or unbroken labels cannot overflow.
    low, high = 0, len(identity)
    while low < high:
        middle = (low + high + 1) // 2
        candidate = identity[:middle].rstrip() + "..." + note
        if len(_wrap_report_text(candidate, font, size, width)) <= 2:
            low = middle
        else:
            high = middle - 1
    return _wrap_report_text(identity[:low].rstrip() + "..." + note, font, size, width)


def _pptx_text_box(slide, lines, font, size, *, left, top, width, height, line_height):
    from pptx.util import Inches, Pt

    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    frame = box.text_frame
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.word_wrap = False  # wrapping is measured and paginated above
    for index, line in enumerate(lines):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.text = line
        paragraph.font.name = font
        paragraph.font.size = Pt(size)
        paragraph.space_before = paragraph.space_after = Pt(0)
        paragraph.line_spacing = Pt(line_height)
    return box


def _pdf_text_font_properties():
    from matplotlib import font_manager

    candidate_families = (
        "Microsoft YaHei",
        "SimHei",
        "SimSun",
        "Noto Sans CJK SC",
        "Noto Sans CJK JP",
        "Arial Unicode MS",
        "DejaVu Sans",
    )
    for family in candidate_families:
        properties = font_manager.FontProperties(family=family)
        try:
            font_manager.findfont(properties, fallback_to_default=False)
        except (OSError, ValueError):
            continue
        return properties
    return font_manager.FontProperties(family="DejaVu Sans")


def _collect_figure_artifacts(
    package_root: Path,
    artifacts: dict[str, Any],
) -> list[tuple[str, Path]]:
    candidates: list[tuple[str, Any]] = [
        ("TIC", artifacts.get("tic")),
        ("Total Spectrum", artifacts.get("total_spectrum")),
        ("Depth TIC by Cycle", artifacts.get("depth_tic")),
    ]

    for entry in artifacts.get("ion_image_renders", []):
        if not isinstance(entry, dict):
            continue
        label = entry.get("ion_label") or ""
        caption = f"2D Ion Image {label} m/z {entry.get('mass', '')}".replace("Image  m/z", "Image m/z")
        method = entry.get("integration_method")
        if method == "inclusive_raw_event_mass_bounds" and entry.get("all_cycles") is True:
            caption += f" — exact RAW events, sum of all {entry.get('n_cycles', '')} cycles"
        elif method == "dataset_histogram_mass_bins":
            caption += f" — current dataset mass bins, cycle {entry.get('cycle', 0)}"
        window = entry.get("display_window")
        if isinstance(window, (list, tuple)) and len(window) == 2:
            caption += f"; displayed window [{window[0]}, {window[1]}] amu"
        else:
            caption += "; displayed window unavailable"
        if "total_counts" in entry:
            caption += f"; integrated counts/intensity {entry['total_counts']}"
        candidates.append((caption, entry.get("path")))

    for entry in artifacts.get("depth_peak_curves", []):
        if isinstance(entry, dict):
            candidates.append((depth_curve_caption(entry), entry.get("path")))

    for entry in artifacts.get("depth_representative_images", []):
        if isinstance(entry, dict):
            candidates.append((f"Representative Cycle {entry.get('cycle', '')}", entry.get("path")))

    for entry in artifacts.get("pca_renders", []):
        if isinstance(entry, dict):
            candidates.append((pca_caption(entry), entry.get("path")))
    cluster = artifacts.get("kmeans_render")
    if isinstance(cluster, dict):
        candidates.append((kmeans_caption(cluster), cluster.get("path")))

    # 3D ion-volume renders. napari records carry "png"; the matplotlib
    # montage records carry "path" — accept either so both render kinds
    # reach the PDF/PPTX pages.
    for entry in artifacts.get("ion_volume_renders", []):
        if not isinstance(entry, dict):
            continue
        image_ref = entry.get("png") or entry.get("path")
        if not image_ref:
            continue
        candidates.append((volume_caption(entry), image_ref))

    resolved: list[tuple[str, Path]] = []
    for caption, raw_path in candidates:
        path = _resolve_safe_artifact_path(package_root, raw_path)
        if path is None:
            continue
        # An explicitly declared, safe figure is part of the promised report.
        # Silently omitting it produces a plausible incomplete export that the
        # pipeline wrongly publishes as completed. Optional/unsafe references
        # remain excluded, but missing declared evidence fails before staging.
        if not path.is_file():
            relative = path.relative_to(package_root.resolve()).as_posix()
            raise FileNotFoundError(f"Declared report figure is missing or not a file: {relative}")
        resolved.append((caption, path))
    return resolved


def _resolve_safe_artifact_path(package_root: Path, raw_path: Any) -> Path | None:
    if not raw_path:
        return None

    value = str(raw_path).strip()
    if not value:
        return None

    posix = PurePosixPath(value.replace("\\", "/"))
    windows = PureWindowsPath(value)
    if (
        posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or any(part == ".." for part in posix.parts)
        or any(part == ".." for part in windows.parts)
        or ":" in value
    ):
        return None

    root = package_root.resolve()
    candidate = (package_root / Path(*posix.parts)).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def _warning_text(warning: dict[str, Any] | str) -> str:
    if isinstance(warning, str):
        return warning
    if isinstance(warning, dict):
        return str(warning.get("message", warning))
    return repr(warning)
