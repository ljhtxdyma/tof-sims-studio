"""Figure helpers for writing pipeline visual outputs."""

from __future__ import annotations

from pathlib import Path

import numpy as np


def _new_figure(figsize, rows=1, columns=1):
    """Own an Agg canvas per figure without switching the Qt app's backend."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=figsize, dpi=180, facecolor="#ffffff")
    FigureCanvasAgg(fig)
    return fig, fig.subplots(rows, columns)


def _save_figure(fig, path, *, rect=None):
    """Style only this report figure, leaving global rcParams unchanged."""
    from matplotlib import font_manager
    from matplotlib.text import Text

    for ax in fig.axes:
        for spine in ax.spines.values():
            spine.set_edgecolor("#2f3b4a")
        ax.tick_params(colors="#314154")
        for label in (ax.xaxis.label, ax.yaxis.label):
            label.set_color("#1d2733")
            label.set_fontsize(9)
        ax.title.set_fontsize(11)
        ax.title.set_fontweight("bold")
        for line in [*ax.get_xgridlines(), *ax.get_ygridlines()]:
            line.set_color("#c8d1dc")
            line.set_linewidth(.45)
    available_fonts = {font.name for font in font_manager.fontManager.ttflist}
    font = next((name for name in (
        "Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans CJK SC",
        "Segoe UI", "DejaVu Sans", "Arial",
    ) if name in available_fonts), "sans-serif")
    for text in fig.findobj(match=Text):
        text.set_fontfamily(font)
    fig.tight_layout(**({"rect": rect} if rect is not None else {}))
    fig.savefig(path, facecolor="#ffffff", dpi=180)


def write_image_figure(
    image: np.ndarray, output_path: str | Path, *, title: str, cmap: str = "viridis",
    colorbar_label: str = "Intensity",
) -> Path:
    """Write a 2D image map to a PNG file and return its path."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    fig, ax = _new_figure((5.2, 4.0))
    try:
        im = ax.imshow(image, origin="upper", cmap=cmap)
        fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04, label=colorbar_label)
        ax.set_xlabel("x pixel")
        ax.set_ylabel("y pixel")
        ax.set_title(title)
        _save_figure(fig, path)
    finally:
        fig.clear()

    return path


def write_spectrum_figure(mass_axis, intensity, output_path, *, title, ylabel="Intensity") -> Path:
    """Write a 1D spectrum plot to a PNG file and return its path."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    fig, ax = _new_figure((7.2, 3.1))
    try:
        ax.plot(mass_axis, intensity, linewidth=0.8, color="#0b6fa4")
        ax.set_xlabel("m/z (amu)")
        ax.set_ylabel(ylabel)
        ax.set_title(title)
        ax.grid(alpha=0.55)
        _save_figure(fig, path)
    finally:
        fig.clear()

    return path


def write_line_figure(
    x,
    y,
    output_path,
    *,
    title: str,
    xlabel: str,
    ylabel: str,
    yscale: str = "linear",
) -> Path:
    """Write a generic 1D line plot to a PNG file and return its path."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    fig, ax = _new_figure((7.2, 3.1))
    try:
        ax.plot(x, y, linewidth=1.15, color="#0b6fa4")
        if yscale == "log":
            ax.set_yscale("log", nonpositive="clip")
        elif yscale != "linear":
            ax.set_yscale(yscale)
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
        ax.set_title(title)
        ax.grid(alpha=0.55)
        _save_figure(fig, path)
    finally:
        fig.clear()

    return path


def write_volume_figure(
    volume: np.ndarray,
    output_path: str | Path,
    *,
    title: str,
    cmap: str = "viridis",
    colorbar_label: str = "Intensity",
) -> Path:
    """Write a four-view 3D volume montage to a PNG and return its path.

    Renders the ion volume ``volume[cycle, y, x]`` as a maximum projection,
    two orthogonal center slices and a mid-cycle image, showing the volume
    in a single Qt-free figure:

    - XY: max projection over cycles (depth collapsed);
    - XZ: center-y slice (depth vs x — the layer cross-section);
    - YZ: center-x slice (depth vs y);
    - XY @ mid cycle: the raw mid-depth image.
    """
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    vol = np.asarray(volume, dtype=np.float64)
    fig, axes = _new_figure((8.6, 7.0), 2, 2)
    try:
        n_cycles, height, width = vol.shape

        views = [
            (vol.max(axis=0), "XY: max over depth", "x pixel", "y pixel"),
            (vol[:, height // 2, :], "XZ: center-y slice", "x pixel", "sampled cycle index"),
            (vol[:, :, width // 2], "YZ: center-x slice", "y pixel", "sampled cycle index"),
            (vol[n_cycles // 2], "XY: mid-depth cycle", "x pixel", "y pixel"),
        ]
        for ax, (img, label, xlabel, ylabel) in zip(axes.flat, views):
            im = ax.imshow(img, cmap=cmap, aspect="auto", origin="upper")
            fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04, label=colorbar_label)
            ax.set_title(f"{label} ({img.shape[0]}x{img.shape[1]})")
            ax.set_xlabel(xlabel)
            ax.set_ylabel(ylabel)
        fig.suptitle(title)
        _save_figure(fig, path, rect=(0, 0, 1, 0.96))
    finally:
        fig.clear()

    return path
