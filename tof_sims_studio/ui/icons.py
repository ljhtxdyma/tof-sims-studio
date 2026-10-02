"""Semantic vector icons for the instrument workbench.

Every command gets a *distinct* glyph drawn with QPainter (1x + 2x device-pixel
assets), in the compact icon-over-text spirit of the PHI TOF-DR toolbar while
staying on the Studio light instrument palette. Icons are intentionally simple
geometric marks: they must stay legible at 16-24 px and survive Windows theme
and DPI changes.
"""
from __future__ import annotations

from collections.abc import Callable

from qtpy.QtCore import QPointF, QRectF, Qt
from qtpy.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPolygonF


# Semantic accent palette (light instrument theme)
_BLUE = "#1268b3"
_TEAL = "#0e8074"
_ORANGE = "#c05621"
_PURPLE = "#6b46c1"
_RED = "#b83232"
_GREEN = "#2f7d32"
_SLATE = "#4a5568"

_GLYPH_COLORS: dict[str, str] = {
    "open": _BLUE,
    "analyze": _GREEN,
    "spectrum": _BLUE,
    "images": _ORANGE,
    "profiles": _TEAL,
    "volume": _PURPLE,
    "peaks": _RED,
    "qc": _GREEN,
    "plot_reset": _SLATE,
    "plot_fit_y": _SLATE,
    "spectrum_log": _SLATE,
    "go_to_mass": _BLUE,
    "peak_search": _BLUE,
    "compound_id": _PURPLE,
    "isotopes": _TEAL,
    "mass_calibration": _ORANGE,
    "mass_calculator": _SLATE,
    "tic_normalize": _TEAL,
    "mass_filter": _BLUE,
    "roi_crop": _ORANGE,
    "rgb_overlay": _RED,
    "image_math": _PURPLE,
    "bin_image": _TEAL,
    "linescan": _TEAL,
    "topographic_strip": _SLATE,
    "export_spectrum": _GREEN,
    "export_image": _GREEN,
    "clear_spectrum": _RED,
    "clear_layers": _RED,
    "system_plugins": _SLATE,
    "run_console": _SLATE,
}


def _draw_bars(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    for x, h in ((0.16, 0.42), (0.40, 0.72), (0.64, 0.55)):
        p.drawRect(QRectF(x * s, (0.86 - h) * s, 0.16 * s, h * s))
    p.setPen(QPen(color, s * 0.055))
    p.drawLine(QPointF(0.06 * s, 0.88 * s), QPointF(0.94 * s, 0.88 * s))


def _draw_grid(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.05))
    p.setBrush(Qt.NoBrush)
    p.drawRect(QRectF(0.12 * s, 0.12 * s, 0.76 * s, 0.76 * s))
    p.drawLine(QPointF(0.37 * s, 0.12 * s), QPointF(0.37 * s, 0.88 * s))
    p.drawLine(QPointF(0.63 * s, 0.12 * s), QPointF(0.63 * s, 0.88 * s))
    p.drawLine(QPointF(0.12 * s, 0.37 * s), QPointF(0.88 * s, 0.37 * s))
    p.drawLine(QPointF(0.12 * s, 0.63 * s), QPointF(0.88 * s, 0.63 * s))
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawRect(QRectF(0.40 * s, 0.40 * s, 0.20 * s, 0.20 * s))
    p.drawRect(QRectF(0.15 * s, 0.15 * s, 0.19 * s, 0.19 * s))


def _draw_profile(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.06, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath(QPointF(0.10 * s, 0.22 * s))
    path.lineTo(0.34 * s, 0.22 * s)
    path.lineTo(0.50 * s, 0.62 * s)
    path.lineTo(0.68 * s, 0.62 * s)
    path.lineTo(0.90 * s, 0.82 * s)
    p.drawPath(path)
    p.drawLine(QPointF(0.10 * s, 0.90 * s), QPointF(0.92 * s, 0.90 * s))


def _draw_cube(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.05, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    front = QRectF(0.16 * s, 0.34 * s, 0.48 * s, 0.48 * s)
    p.drawRect(front)
    p.drawLine(QPointF(0.16 * s, 0.34 * s), QPointF(0.36 * s, 0.16 * s))
    p.drawLine(QPointF(0.64 * s, 0.34 * s), QPointF(0.84 * s, 0.16 * s))
    p.drawLine(QPointF(0.64 * s, 0.82 * s), QPointF(0.84 * s, 0.64 * s))
    p.drawRect(QRectF(0.36 * s, 0.16 * s, 0.48 * s, 0.48 * s))


def _draw_peak_flag(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.06, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath(QPointF(0.12 * s, 0.84 * s))
    path.lineTo(0.42 * s, 0.30 * s)
    path.lineTo(0.72 * s, 0.84 * s)
    p.drawPath(path)
    p.drawLine(QPointF(0.08 * s, 0.88 * s), QPointF(0.92 * s, 0.88 * s))
    p.drawLine(QPointF(0.42 * s, 0.14 * s), QPointF(0.42 * s, 0.30 * s))


def _draw_shield(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.05, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath(QPointF(0.50 * s, 0.10 * s))
    path.lineTo(0.84 * s, 0.24 * s)
    path.lineTo(0.84 * s, 0.52 * s)
    path.quadTo(0.84 * s, 0.78 * s, 0.50 * s, 0.92 * s)
    path.quadTo(0.16 * s, 0.78 * s, 0.16 * s, 0.52 * s)
    path.lineTo(0.16 * s, 0.24 * s)
    path.closeSubpath()
    p.drawPath(path)
    check = QPainterPath(QPointF(0.32 * s, 0.50 * s))
    check.lineTo(0.46 * s, 0.64 * s)
    check.lineTo(0.70 * s, 0.36 * s)
    p.setPen(QPen(color, s * 0.07, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPath(check)


def _draw_folder(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.05, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath(QPointF(0.12 * s, 0.26 * s))
    path.lineTo(0.38 * s, 0.26 * s)
    path.lineTo(0.46 * s, 0.36 * s)
    path.lineTo(0.88 * s, 0.36 * s)
    path.lineTo(0.88 * s, 0.78 * s)
    path.lineTo(0.12 * s, 0.78 * s)
    path.closeSubpath()
    p.drawPath(path)


def _draw_play(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.06))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QRectF(0.10 * s, 0.10 * s, 0.80 * s, 0.80 * s))
    tri = QPolygonF(
        [QPointF(0.40 * s, 0.30 * s), QPointF(0.72 * s, 0.50 * s), QPointF(0.40 * s, 0.70 * s)]
    )
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawPolygon(tri)


def _draw_reset(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.06, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(0.16 * s, 0.16 * s, 0.68 * s, 0.68 * s), 40 * 16, 290 * 16)
    head = QPolygonF(
        [QPointF(0.86 * s, 0.30 * s), QPointF(0.68 * s, 0.30 * s), QPointF(0.82 * s, 0.14 * s)]
    )
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawPolygon(head)


def _draw_fit_y(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.06, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    for tip_y, base_y in ((0.12, 0.34), (0.88, 0.66)):
        p.drawLine(QPointF(0.50 * s, tip_y * s), QPointF(0.50 * s, base_y * s))
        p.drawLine(QPointF(0.34 * s, (base_y if tip_y < 0.5 else base_y) * s),
                   QPointF(0.50 * s, tip_y * s))
        p.drawLine(QPointF(0.66 * s, base_y * s), QPointF(0.50 * s, tip_y * s))
    p.drawLine(QPointF(0.14 * s, 0.50 * s), QPointF(0.86 * s, 0.50 * s))


def _draw_text(p: QPainter, s: float, color: QColor, text: str) -> None:
    p.setPen(QPen(color))
    font = QFont()
    font.setBold(True)
    font.setPixelSize(int(s * 0.42))
    p.setFont(font)
    p.drawText(QRectF(0, 0, s, s), Qt.AlignCenter, text)


def _draw_crosshair(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.05))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QRectF(0.24 * s, 0.24 * s, 0.52 * s, 0.52 * s))
    p.drawLine(QPointF(0.50 * s, 0.06 * s), QPointF(0.50 * s, 0.24 * s))
    p.drawLine(QPointF(0.50 * s, 0.76 * s), QPointF(0.50 * s, 0.94 * s))
    p.drawLine(QPointF(0.06 * s, 0.50 * s), QPointF(0.24 * s, 0.50 * s))
    p.drawLine(QPointF(0.76 * s, 0.50 * s), QPointF(0.94 * s, 0.50 * s))


def _draw_peak_search(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.055, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath(QPointF(0.08 * s, 0.66 * s))
    path.lineTo(0.30 * s, 0.22 * s)
    path.lineTo(0.52 * s, 0.66 * s)
    p.drawPath(path)
    p.drawEllipse(QRectF(0.42 * s, 0.42 * s, 0.36 * s, 0.36 * s))
    p.drawLine(QPointF(0.72 * s, 0.72 * s), QPointF(0.92 * s, 0.92 * s))


def _draw_flask(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.05, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath(QPointF(0.40 * s, 0.14 * s))
    path.lineTo(0.40 * s, 0.44 * s)
    path.lineTo(0.18 * s, 0.82 * s)
    path.lineTo(0.82 * s, 0.82 * s)
    path.lineTo(0.60 * s, 0.44 * s)
    path.lineTo(0.60 * s, 0.14 * s)
    p.drawPath(path)
    p.drawLine(QPointF(0.32 * s, 0.14 * s), QPointF(0.68 * s, 0.14 * s))
    p.drawLine(QPointF(0.28 * s, 0.62 * s), QPointF(0.72 * s, 0.62 * s))


def _draw_isotopes(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawRect(QRectF(0.16 * s, 0.30 * s, 0.14 * s, 0.56 * s))
    p.drawRect(QRectF(0.40 * s, 0.46 * s, 0.14 * s, 0.40 * s))
    p.drawRect(QRectF(0.64 * s, 0.62 * s, 0.14 * s, 0.24 * s))
    p.setPen(QPen(color, s * 0.05))
    p.drawLine(QPointF(0.10 * s, 0.88 * s), QPointF(0.90 * s, 0.88 * s))


def _draw_ruler(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.05, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(Qt.NoBrush)
    p.drawRect(QRectF(0.10 * s, 0.36 * s, 0.80 * s, 0.28 * s))
    for i, frac in enumerate((0.22, 0.36, 0.50, 0.64, 0.78)):
        tick = 0.14 if i % 2 == 0 else 0.09
        p.drawLine(QPointF(frac * s, 0.36 * s), QPointF(frac * s, (0.36 + tick) * s))


def _draw_export(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.055, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath(QPointF(0.34 * s, 0.44 * s))
    path.lineTo(0.34 * s, 0.86 * s)
    path.lineTo(0.88 * s, 0.86 * s)
    path.lineTo(0.88 * s, 0.44 * s)
    p.drawPath(path)
    p.drawLine(QPointF(0.12 * s, 0.30 * s), QPointF(0.66 * s, 0.30 * s))
    p.drawLine(QPointF(0.52 * s, 0.16 * s), QPointF(0.68 * s, 0.30 * s))
    p.drawLine(QPointF(0.52 * s, 0.44 * s), QPointF(0.68 * s, 0.30 * s))


def _draw_funnel(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.05, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath(QPointF(0.14 * s, 0.20 * s))
    path.lineTo(0.86 * s, 0.20 * s)
    path.lineTo(0.58 * s, 0.52 * s)
    path.lineTo(0.58 * s, 0.84 * s)
    path.lineTo(0.42 * s, 0.76 * s)
    path.lineTo(0.42 * s, 0.52 * s)
    path.closeSubpath()
    p.drawPath(path)


def _draw_crop(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.06, Qt.SolidLine, Qt.RoundCap))
    for x1, y1, x2, y2, x3, y3 in (
        (0.20, 0.38, 0.20, 0.20, 0.38, 0.20),
        (0.62, 0.20, 0.80, 0.20, 0.80, 0.38),
        (0.80, 0.62, 0.80, 0.80, 0.62, 0.80),
        (0.38, 0.80, 0.20, 0.80, 0.20, 0.62),
    ):
        p.drawLine(QPointF(x1 * s, y1 * s), QPointF(x2 * s, y2 * s))
        p.drawLine(QPointF(x2 * s, y2 * s), QPointF(x3 * s, y3 * s))


def _draw_rgb(p: QPainter, s: float, color: QColor) -> None:  # noqa: ARG001 - palette key colour unused; RGB glyph is inherently multicolour
    p.setPen(Qt.NoPen)
    for rect, hexcolor in (
        (QRectF(0.12 * s, 0.12 * s, 0.44 * s, 0.44 * s), "#c0392b"),
        (QRectF(0.44 * s, 0.12 * s, 0.44 * s, 0.44 * s), "#27ae60"),
        (QRectF(0.28 * s, 0.44 * s, 0.44 * s, 0.44 * s), "#2980b9"),
    ):
        c = QColor(hexcolor)
        c.setAlpha(190)
        p.setBrush(c)
        p.drawRect(rect)


def _draw_math(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.06, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(0.18 * s, 0.30 * s), QPointF(0.48 * s, 0.30 * s))
    p.drawLine(QPointF(0.33 * s, 0.15 * s), QPointF(0.33 * s, 0.45 * s))
    p.drawLine(QPointF(0.52 * s, 0.70 * s), QPointF(0.82 * s, 0.70 * s))


def _draw_linescan(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.05))
    p.setBrush(Qt.NoBrush)
    p.drawRect(QRectF(0.12 * s, 0.12 * s, 0.76 * s, 0.76 * s))
    p.setPen(QPen(color, s * 0.06, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(0.20 * s, 0.78 * s), QPointF(0.80 * s, 0.22 * s))
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawEllipse(QPointF(0.20 * s, 0.78 * s), s * 0.06, s * 0.06)
    p.drawEllipse(QPointF(0.80 * s, 0.22 * s), s * 0.06, s * 0.06)


def _draw_normalize(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.055, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(0.14 * s, 0.26 * s), QPointF(0.86 * s, 0.26 * s))
    p.setPen(QPen(color, s * 0.055, Qt.SolidLine, Qt.RoundCap))
    for x, top in ((0.30, 0.55), (0.50, 0.40), (0.70, 0.62)):
        p.drawLine(QPointF(x * s, 0.86 * s), QPointF(x * s, top * s))


def _draw_layers_clear(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.055, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(0.20 * s, 0.20 * s), QPointF(0.80 * s, 0.80 * s))
    p.drawLine(QPointF(0.80 * s, 0.20 * s), QPointF(0.20 * s, 0.80 * s))


def _draw_plugins(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.05, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawRect(QRectF(0.14 * s, 0.14 * s, 0.34 * s, 0.34 * s))
    p.drawRect(QRectF(0.52 * s, 0.52 * s, 0.34 * s, 0.34 * s))
    p.drawLine(QPointF(0.48 * s, 0.31 * s), QPointF(0.69 * s, 0.31 * s))
    p.drawLine(QPointF(0.69 * s, 0.31 * s), QPointF(0.69 * s, 0.52 * s))
    p.drawLine(QPointF(0.31 * s, 0.48 * s), QPointF(0.31 * s, 0.69 * s))
    p.drawLine(QPointF(0.31 * s, 0.69 * s), QPointF(0.52 * s, 0.69 * s))


def _draw_console(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.06, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawRect(QRectF(0.10 * s, 0.18 * s, 0.80 * s, 0.64 * s))
    p.drawLine(QPointF(0.20 * s, 0.36 * s), QPointF(0.34 * s, 0.48 * s))
    p.drawLine(QPointF(0.34 * s, 0.48 * s), QPointF(0.20 * s, 0.60 * s))
    p.drawLine(QPointF(0.44 * s, 0.64 * s), QPointF(0.70 * s, 0.64 * s))


def _draw_calculator(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.05))
    p.setBrush(Qt.NoBrush)
    p.drawRect(QRectF(0.20 * s, 0.12 * s, 0.60 * s, 0.76 * s))
    p.drawRect(QRectF(0.28 * s, 0.20 * s, 0.44 * s, 0.16 * s))
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    for row in (0.46, 0.62, 0.78):
        for col in (0.30, 0.46, 0.62):
            p.drawRect(QRectF(col * s, row * s - 0.05 * s, 0.10 * s, 0.10 * s))


def _draw_topographic(p: QPainter, s: float, color: QColor) -> None:
    p.setPen(QPen(color, s * 0.05, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath(QPointF(0.10 * s, 0.70 * s))
    path.quadTo(0.32 * s, 0.30 * s, 0.50 * s, 0.58 * s)
    path.quadTo(0.68 * s, 0.82 * s, 0.90 * s, 0.42 * s)
    p.drawPath(path)
    p.drawLine(QPointF(0.10 * s, 0.88 * s), QPointF(0.90 * s, 0.88 * s))


_DRAWERS: dict[str, Callable[[QPainter, float, QColor], None]] = {
    "open": _draw_folder,
    "analyze": _draw_play,
    "spectrum": _draw_bars,
    "images": _draw_grid,
    "profiles": _draw_profile,
    "volume": _draw_cube,
    "peaks": _draw_peak_flag,
    "qc": _draw_shield,
    "plot_reset": _draw_reset,
    "plot_fit_y": _draw_fit_y,
    "go_to_mass": _draw_crosshair,
    "peak_search": _draw_peak_search,
    "compound_id": _draw_flask,
    "isotopes": _draw_isotopes,
    "mass_calibration": _draw_ruler,
    "mass_calculator": _draw_calculator,
    "tic_normalize": _draw_normalize,
    "mass_filter": _draw_funnel,
    "roi_crop": _draw_crop,
    "rgb_overlay": _draw_rgb,
    "image_math": _draw_math,
    "linescan": _draw_linescan,
    "topographic_strip": _draw_topographic,
    "export_spectrum": _draw_export,
    "export_image": _draw_export,
    "clear_spectrum": _draw_layers_clear,
    "clear_layers": _draw_layers_clear,
    "system_plugins": _draw_plugins,
    "run_console": _draw_console,
}

_TEXT_GLYPHS: dict[str, str] = {
    "spectrum_log": "Ln",
    "bin_image": "Bin",
    "spawn_subspectrum": "Sub",
}


def command_icon(key: str, size: int = 20, color: str | None = None) -> QIcon:
    """Return the semantic icon for a command key (null icon when unknown)."""
    drawer = _DRAWERS.get(key)
    text = _TEXT_GLYPHS.get(key)
    if drawer is None and text is None:
        return QIcon()
    icon = QIcon()
    tone = QColor(color or _GLYPH_COLORS.get(key, _SLATE))
    for ratio in (1, 2):
        from qtpy.QtGui import QPixmap

        pixmap = QPixmap(size * ratio, size * ratio)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        if drawer is not None:
            drawer(painter, float(size * ratio), tone)
        else:
            _draw_text(painter, float(size * ratio), tone, text)
        painter.end()
        pixmap.setDevicePixelRatio(ratio)
        icon.addPixmap(pixmap)
    return icon


def has_icon(key: str) -> bool:
    """Whether a distinct glyph exists for the command key."""
    return key in _DRAWERS or key in _TEXT_GLYPHS
