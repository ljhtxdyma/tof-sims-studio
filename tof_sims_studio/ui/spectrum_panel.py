"""Matplotlib spectrum display panel with interactive mass selection."""
from __future__ import annotations

from pathlib import Path
from time import monotonic

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.backend_bases import MouseButton
from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties
from matplotlib.patches import Rectangle
from qtpy.QtCore import QTimer, Qt, Signal
from qtpy.QtWidgets import QWidget, QVBoxLayout

from tof_sims_studio.ui.i18n import Literal, normalize_language, source_text, translate


def _as_title_parts(title, default: str) -> list[str | Literal]:
    """Normalize a title into translatable sources plus literal segments."""
    if not title:
        return [default]
    if isinstance(title, Literal):
        return [title]
    if isinstance(title, str):
        return [source_text(title)]
    return list(title)


class SpectrumPanel(QWidget):
    """Matplotlib canvas for displaying mass spectra.

    Provides a 1D plot of mass axis vs intensity with interactive
    mass range selection via drag and peak annotation.
    """

    mass_selected = Signal(float, float)  # (center_mass, tolerance)
    cursor_moved = Signal(float, float)  # (x, y) in data coordinates
    cursor_left = Signal()
    data_state_changed = Signal(bool)  # True when a spectrum is available
    # Ordered (lo, hi) after the user drags an integration-boundary line.
    window_bounds_changed = Signal(float, float)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        peak_selection_enabled: bool = True,
        x_minimum: float | None = None,
        title_source: str = "Mass Spectrum",
        x_label_source: str = "m/z",
        y_label_source: str = "Intensity (counts)",
        empty_message_source: str = (
            "Open a RAW file to display the total mass spectrum."
        ),
    ):
        super().__init__(parent)
        self._language = "en"
        self._peak_selection_enabled = bool(peak_selection_enabled)
        self._x_minimum = None if x_minimum is None else float(x_minimum)
        self._default_title_source = source_text(str(title_source))
        self._title_parts: list[str | Literal] = [self._default_title_source]
        self._title_context = ""
        self._x_label_source = source_text(str(x_label_source))
        self._y_label_source = source_text(str(y_label_source))
        self._empty_message_source = source_text(str(empty_message_source))
        self._empty_artist = None
        if self._x_minimum is not None and not np.isfinite(self._x_minimum):
            raise ValueError("x_minimum must be finite or None")
        self._log_scale = False
        self._home_xlim: tuple[float, float] | None = None
        self._home_ylim: tuple[float, float] | None = None
        self._gesture: dict[str, object] | None = None
        self._gesture_background = None
        self._drag_threshold_logical_px = 6.0
        self._axis_x_tight = None
        self._axis_y_tight = None
        self._pan_draw_interval = 1.0 / 30.0
        self._pan_last_draw_at = 0.0
        self._pan_draw_timer = QTimer(self)
        self._pan_draw_timer.setSingleShot(True)
        self._pan_draw_timer.timeout.connect(self._flush_pan_redraw)
        self._primary_line = None
        self._peak_highlight = None
        self._overlay_lines: list = []
        self._window_bound_lines: list = []
        self._window_bounds_editable = False
        self._window_grab_tolerance_px = 7.0
        # TOF-DR-style integer-mass marks on prominent peaks (main spectrum).
        self._peak_marks_enabled = False
        self._peak_marks_max = 15
        self._peak_mark_artists: list = []
        # TOF-DR "Expander": linear-Y upper limit = max / factor, so the
        # low-intensity region stretches while tall peaks saturate off-scale.
        self._y_expander = 1.0
        # One min/max pair per physical display pixel preserves every visible
        # extremum while avoiding work for samples the screen cannot resolve.
        self._display_points_per_pixel = 2.0
        self._minimum_display_points = 2_000
        self._font_properties = self._find_ui_font()
        self.setMinimumHeight(300)
        self._figure = Figure(figsize=(9, 4.2), dpi=100)
        self._figure.patch.set_facecolor("#ffffff")
        self._ax = self._figure.add_subplot(111)
        self._canvas = FigureCanvasQTAgg(self._figure)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._canvas)
        self.setLayout(layout)

        self._apply_axes_theme()
        self._show_empty_state()
        self._figure.tight_layout()

        self._install_gesture_artists()

        self._canvas.mpl_connect("scroll_event", self._on_scroll)
        self._canvas.mpl_connect("button_press_event", self._on_button_press)
        self._canvas.mpl_connect("button_release_event", self._on_button_release)
        self._canvas.mpl_connect("motion_notify_event", self._on_motion)
        self._canvas.mpl_connect("key_press_event", self._on_key_press)
        self._canvas.mpl_connect("figure_leave_event", self._on_figure_leave)
        self._canvas.mpl_connect("draw_event", self._on_draw)
        self._canvas.setFocusPolicy(Qt.StrongFocus)

        self._current_mass_axis: np.ndarray | None = None
        self._current_spectrum: np.ndarray | None = None
        self._current_x_monotonic = True
        self._isotope_lines: list = []
        self._isotope_texts: list = []
        self._update_canvas_tooltip()

    @property
    def figure(self) -> Figure:
        """Access the matplotlib Figure."""
        return self._figure

    def resizeEvent(self, event) -> None:
        """Keep axis labels inside the canvas across DPI and splitter changes."""
        super().resizeEvent(event)
        if hasattr(self, "_figure") and hasattr(self, "_canvas"):
            self._update_figure_margins()

    @property
    def ax(self):
        """Access the matplotlib Axes."""
        return self._ax

    @property
    def home_limits(
        self,
    ) -> tuple[tuple[float, float] | None, tuple[float, float] | None]:
        """Full-data X/Y limits used by Reset view and pan clamping."""
        return self._home_xlim, self._home_ylim

    def reset_view(self, axes: str = "both") -> None:
        """Restore one or both axes to the full-data limits."""
        if axes not in {"x", "y", "both"}:
            raise ValueError("axes must be 'x', 'y', or 'both'")
        if self._home_xlim is None or self._home_ylim is None:
            self.autoscale()
            return
        if axes in {"x", "both"}:
            self._set_xlim_checked(*self._home_xlim)
        if axes in {"y", "both"}:
            self._set_ylim_checked(*self._home_ylim)
        self._update_primary_line_for_view()
        self._canvas.draw_idle()

    def set_view_limits(
        self,
        *,
        xlim: tuple[float, float] | None = None,
        ylim: tuple[float, float] | None = None,
    ) -> bool:
        """Apply validated view limits while preserving panel axis constraints."""
        if xlim is None and ylim is None:
            return False
        old_xlim = tuple(map(float, self._ax.get_xlim()))
        old_ylim = tuple(map(float, self._ax.get_ylim()))
        if xlim is not None and not self._set_xlim_checked(*xlim):
            return False
        if ylim is not None and not self._set_ylim_checked(*ylim):
            if xlim is not None:
                self._set_xlim_checked(*old_xlim)
            self._set_ylim_checked(*old_ylim)
            return False
        self._update_primary_line_for_view()
        self._canvas.draw_idle()
        return True

    def zoom_at(
        self,
        factor: float,
        *,
        axes: str = "both",
        center: tuple[float, float] | None = None,
    ) -> None:
        """Zoom around a data point; supports independent X and Y scaling."""
        if not np.isfinite(factor) or factor <= 0.0:
            raise ValueError("zoom factor must be finite and positive")
        if axes not in {"x", "y", "both"}:
            raise ValueError("axes must be 'x', 'y', or 'both'")
        xlim = tuple(map(float, self._ax.get_xlim()))
        ylim = tuple(map(float, self._ax.get_ylim()))
        if center is None:
            x_center = (xlim[0] + xlim[1]) / 2.0
            y_center = self._interval_center(ylim, logarithmic=self._log_scale)
        else:
            x_center, y_center = map(float, center)

        if axes in {"x", "both"}:
            new_xlim = self._scaled_interval(xlim, x_center, factor)
            new_xlim = self._clamp_interval(new_xlim, self._home_xlim)
            self._set_xlim_checked(*new_xlim)
        if axes in {"y", "both"}:
            if self._log_scale:
                new_ylim = self._scaled_log_interval(ylim, y_center, factor)
                new_ylim = self._clamp_log_interval(new_ylim, self._home_ylim)
            else:
                new_ylim = self._scaled_interval(ylim, y_center, factor)
                new_ylim = self._clamp_interval(new_ylim, self._home_ylim)
            self._set_ylim_checked(*new_ylim)
        self._update_primary_line_for_view()
        self._canvas.draw_idle()

    def plot_spectrum(
        self,
        mass_axis: np.ndarray,
        spectrum: np.ndarray,
        title: str | None = None,
        color: str = "blue",
    ) -> None:
        """Plot a mass spectrum."""
        self._ax.clear()
        self._install_gesture_artists()
        self._isotope_lines = []
        self._isotope_texts = []
        self._overlay_lines = []
        self._title_parts = _as_title_parts(title, self._default_title_source)
        self._apply_axes_theme()
        line_color = "#0b76b7" if color == "blue" else color
        self._current_mass_axis = np.asarray(mass_axis, dtype=float)
        self._current_spectrum = np.asarray(spectrum, dtype=float)
        self._current_x_monotonic = self._is_monotonic(self._current_mass_axis)
        display_x, display_y = self._decimate_series(
            self._current_mass_axis,
            self._current_spectrum,
            self._display_point_budget(),
        )
        self._primary_line = self._ax.plot(
            display_x,
            display_y,
            color=line_color,
            linewidth=0.8,
        )[0]
        self._apply_y_scale_limits(spectrum)
        # The (invisible) drag-feedback Rectangle at (0, 0) still feeds
        # autoscale's data limits, so a spectrum that starts above m/z 0 would
        # render with the left edge pinned at 0. Pin the view to the data —
        # after the Y limits so a log-scaled zero spectrum stays warning-free.
        if self._current_mass_axis.size:
            self._set_xlim_checked(
                float(self._current_mass_axis.min()),
                float(self._current_mass_axis.max()),
            )
        self._apply_peak_marks()
        self._capture_home_limits()
        self._canvas.draw_idle()
        self.data_state_changed.emit(True)

    def plot_annotated(
        self,
        mass_axis: np.ndarray,
        spectrum: np.ndarray,
        peaks: list[dict],
        title: str | None = None,
    ) -> None:
        """Plot a calibrated spectrum and label annotated peaks with their ion formula."""
        self._ax.clear()
        self._install_gesture_artists()
        self._isotope_lines = []
        self._isotope_texts = []
        self._overlay_lines = []
        self._title_parts = _as_title_parts(title, self._default_title_source)
        self._apply_axes_theme()
        mass_axis = np.asarray(mass_axis, dtype=float)
        spectrum = np.asarray(spectrum, dtype=float)
        self._current_mass_axis = mass_axis
        self._current_spectrum = spectrum
        self._current_x_monotonic = self._is_monotonic(mass_axis)
        display_x, display_y = self._decimate_series(
            mass_axis,
            spectrum,
            self._display_point_budget(),
        )
        self._primary_line = self._ax.plot(
            display_x,
            display_y,
            color="#0b76b7",
            linewidth=0.8,
        )[0]
        self._apply_y_scale_limits(spectrum, upper_factor=1.28)
        # See plot_spectrum: the invisible gesture Rectangle at (0, 0) would
        # otherwise pin the left edge of a sub-range plot to m/z 0. Done after
        # the Y limits so a log-scaled zero spectrum stays warning-free.
        if self._current_mass_axis.size:
            self._set_xlim_checked(
                float(self._current_mass_axis.min()),
                float(self._current_mass_axis.max()),
            )
        span = float(mass_axis.max() - mass_axis.min()) if mass_axis.size else 1.0
        # De-crowding radius: scale with the visible span so dense regions still
        # collapse, but keep it small enough that isotope labels ~1-2 Da apart
        # (e.g. 69Ga+/71Ga+ on a 0-150 full scan) both survive. The previous
        # span * 0.025 (3.75 Da on a full scan) silently swallowed them.
        min_label_gap = min(max(span * 0.008, 0.05), 1.5)
        labelled: list[float] = []
        for peak in sorted(peaks, key=lambda d: float(d.get("intensity", 0.0)), reverse=True):
            mass = float(peak.get("mass", 0.0))
            intensity = float(peak.get("intensity", 0.0))
            label = str(peak.get("ion_label") or peak.get("formula") or "")
            if not label:
                continue
            if any(abs(mass - other) < min_label_gap for other in labelled):
                continue
            labelled.append(mass)
            self._ax.plot([mass], [intensity], marker="v", markersize=4, color="#c23a46")
            self._ax.annotate(
                label,
                xy=(mass, intensity),
                xytext=(0, 6),
                textcoords="offset points",
                ha="center",
                fontsize=7,
                fontweight="bold",
                color="#c23a46",
                fontproperties=self._font_properties,
            )
        self._capture_home_limits()
        self._canvas.draw_idle()
        self.data_state_changed.emit(True)

    def annotate_peaks(self, peaks: list[dict]) -> None:
        """Annotate peak positions on the current spectrum."""
        for peak in peaks:
            mass = peak["mass"]
            intensity = peak["intensity"]
            self._ax.annotate(
                f"{mass:.1f}",
                xy=(mass, intensity),
                xytext=(0, 5),
                textcoords="offset points",
                fontsize=7,
                ha="center",
                color="#a66d00",
            )
        self._canvas.draw_idle()

    def clear_spectrum(self) -> None:
        """Remove all plotted lines."""
        self._ax.clear()
        self._install_gesture_artists()
        self._isotope_lines = []
        self._isotope_texts = []
        self._overlay_lines = []
        self._title_parts = [self._default_title_source]
        self._apply_axes_theme()
        self._show_empty_state()
        self._apply_y_scale_limits(())
        self._capture_home_limits()
        self._canvas.draw_idle()
        self._current_mass_axis = None
        self._current_spectrum = None
        self._current_x_monotonic = True
        self._primary_line = None
        self.data_state_changed.emit(False)

    def overlay_spectrum(
        self,
        mass_axis: np.ndarray,
        spectrum: np.ndarray,
        *,
        color: str = "#e74c3c",
        label: str | None = None,
        alpha: float = 0.7,
    ) -> None:
        """Overlay a second spectrum on the current plot without clearing.

        The primary spectrum must already be plotted (via ``plot_spectrum`` or
        ``plot_annotated``). The overlay uses the same X/Y axis; Y autoscale
        expands to include the overlay if it exceeds the current range.
        """
        if self._current_mass_axis is None:
            self.plot_spectrum(mass_axis, spectrum, title=label, color=color)
            return
        mass_axis = np.asarray(mass_axis, dtype=float)
        spectrum = np.asarray(spectrum, dtype=float)
        display_x, display_y = self._decimate_series(
            mass_axis, spectrum, self._display_point_budget()
        )
        line = self._ax.plot(
            display_x, display_y, color=color, linewidth=0.8, alpha=alpha,
            label=label,
        )[0]
        self._overlay_lines.append(line)
        # Expand Y to include the overlay if needed.
        cur_min, cur_max = self._ax.get_ylim()
        new_max = max(cur_max, float(np.nanmax(spectrum)) if spectrum.size else cur_max)
        self._set_ylim_checked(cur_min, new_max)
        if label:
            self._ax.legend(fontsize=8, loc="upper right")
        self._canvas.draw_idle()

    def clear_overlays(self) -> None:
        """Remove all overlay spectra, keeping the primary spectrum."""
        for line in self._overlay_lines:
            try:
                line.remove()
            except ValueError:
                pass
        self._overlay_lines = []
        # Remove legend if no overlays remain.
        if self._ax.get_legend():
            self._ax.get_legend().remove()
        self._canvas.draw_idle()

    @property
    def log_scale(self) -> bool:
        """Whether the intensity axis is currently logarithmic."""
        return self._log_scale

    def set_log_scale(self, enabled: bool) -> None:
        """Switch the Y axis between linear and logarithmic scaling.

        The scale is persistent: clearing or re-plotting the spectrum keeps the
        selected mode. Zero-count bins remain in the data but the logarithmic
        view limits are derived only from finite positive values.
        """
        self._log_scale = bool(enabled)
        if self._log_scale:
            self._ax.set_yscale("log", nonpositive="clip")
        else:
            self._ax.set_yscale("linear")
        self._apply_y_scale_limits(self._plotted_y_values())
        self._capture_home_limits(update_x=False)
        self._canvas.draw_idle()

    def autoscale(self) -> None:
        """Fit both axes to the plotted data without changing scale mode."""
        self._ax.relim()
        # set_xlim/set_ylim disable Matplotlib autoscaling. Explicitly re-enable
        # both dimensions so Reset/Fit really restores X as well as Y.
        self._ax.autoscale(enable=True, axis="both", tight=False)
        self._ax.autoscale_view()
        self._apply_y_scale_limits(self._plotted_y_values())
        # relim() counts the invisible gesture rectangles parked at (0, 0), so
        # autoscale_view above may have stretched X beyond the data; re-pin X
        # exactly like plot_spectrum does (Y first, for log-zero safety).
        if self._current_mass_axis is not None and self._current_mass_axis.size:
            self._set_xlim_checked(
                float(self._current_mass_axis.min()),
                float(self._current_mass_axis.max()),
            )
        self._capture_latest_series()
        self._capture_home_limits()
        self._update_primary_line_for_view()
        self._canvas.draw_idle()

    def fit_visible_y(self) -> bool:
        """Fit intensity limits to samples inside the currently visible X range."""
        xmin, xmax = sorted(map(float, self._ax.get_xlim()))
        visible: list[np.ndarray] = []
        if self._current_mass_axis is not None and self._current_spectrum is not None:
            primary_mask = (
                np.isfinite(self._current_mass_axis)
                & (self._current_mass_axis >= xmin)
                & (self._current_mass_axis <= xmax)
            )
            if np.any(primary_mask):
                visible.append(self._current_spectrum[primary_mask])
        for line in self._ax.lines:
            if line is self._primary_line:
                continue
            xdata = np.asarray(line.get_xdata(), dtype=float).ravel()
            ydata = np.asarray(line.get_ydata(), dtype=float).ravel()
            if not xdata.size or xdata.size != ydata.size:
                continue
            mask = np.isfinite(xdata) & (xdata >= xmin) & (xdata <= xmax)
            if np.any(mask):
                visible.append(ydata[mask])
        if not visible:
            return False
        values = np.concatenate(visible)
        self._apply_y_scale_limits(values)
        self._canvas.draw_idle()
        return True

    def overlay_isotopes(self, markers, *, color: str = "#8e44ad") -> None:
        """Overlay an isotope-pattern as sticks scaled to the current y-range.

        ``markers`` is any sequence of objects with ``mass``,
        ``relative_intensity`` and ``label`` attributes (e.g. the result of
        :func:`tof_sims_studio.core.annotation.tools.isotope_overlay`).
        """
        self.clear_isotope_overlay()
        if not markers:
            return
        top = self._ax.get_ylim()[1]
        if not top or top <= 0:
            top = 1.0
        for marker in markers:
            height = float(marker.relative_intensity) * top * 0.92
            line = self._ax.plot(
                [marker.mass, marker.mass],
                [0.0, height],
                color=color,
                linewidth=1.3,
                alpha=0.9,
                zorder=5,
            )[0]
            self._isotope_lines.append(line)
            text = self._ax.annotate(
                str(marker.label),
                xy=(marker.mass, height),
                xytext=(0, 3),
                textcoords="offset points",
                ha="center",
                fontsize=7,
                color=color,
                fontproperties=self._font_properties,
            )
            self._isotope_texts.append(text)
        self._canvas.draw_idle()

    def clear_isotope_overlay(self) -> None:
        """Remove any isotope-pattern overlay, leaving the spectrum intact."""
        for artist in (*self._isotope_lines, *self._isotope_texts):
            try:
                artist.remove()
            except (ValueError, NotImplementedError):
                pass
        self._isotope_lines = []
        self._isotope_texts = []
        self._canvas.draw_idle()

    def set_title(self, title) -> None:
        """Set the plot title (a source string or composed parts)."""
        self._title_parts = _as_title_parts(title, self._default_title_source)
        self._apply_axis_text()
        self._canvas.draw_idle()

    def highlight_mass(self, mass: float | None) -> None:
        """Highlight the peak selected in the linked peak table.

        The marker is a short stem that rises from the baseline to the peak
        apex (plus a small triangle at the top), not a full-height vertical
        line: a floor-to-ceiling stripe reads like a rendering artifact and
        hides the spectrum behind it.
        """
        if self._peak_highlight is not None:
            try:
                self._peak_highlight.remove()
            except (ValueError, NotImplementedError):
                pass
            self._peak_highlight = None
        if (
            mass is not None
            and np.isfinite(mass)
            and self._current_mass_axis is not None
            and self._current_spectrum is not None
            and len(self._current_mass_axis)
        ):
            axis = np.asarray(self._current_mass_axis, dtype=float)
            spectrum = np.asarray(self._current_spectrum, dtype=float)
            index = int(np.argmin(np.abs(axis - float(mass))))
            apex = max(float(spectrum[index]), 0.0)
            if self._ax.get_yscale() == "log":
                base = max(float(self._ax.get_ylim()[0]), apex * 1e-4, 1e-12)
            else:
                base = 0.0
            self._peak_highlight = self._ax.plot(
                [float(mass), float(mass)],
                [base, apex],
                color="#e08a1e",
                linewidth=1.1,
                alpha=0.9,
                zorder=12,
                marker="v",
                markevery=[1],
                markersize=6,
            )[0]
        self._canvas.draw_idle()

    def set_window_bounds(self, lo: float, hi: float, *, editable: bool = True) -> None:
        """Draw two integration-boundary lines at ``lo``/``hi``.

        With ``editable=True`` the user can grab either red line directly and
        drag it to re-frame the target peak; the ordered result is emitted as
        ``window_bounds_changed`` on mouse release.  Programmatic calls never
        emit that signal, so callers can refresh the lines from the model
        without feedback loops.
        """
        lo, hi = sorted((float(lo), float(hi)))
        if not np.isfinite([lo, hi]).all():
            return
        if len(self._window_bound_lines) != 2:
            self._window_bound_lines = [
                self._ax.axvline(lo, color="#c23a46", linewidth=1.4, zorder=11),
                self._ax.axvline(hi, color="#c23a46", linewidth=1.4, zorder=11),
            ]
        else:
            self._window_bound_lines[0].set_xdata([lo, lo])
            self._window_bound_lines[1].set_xdata([hi, hi])
        self._window_bounds_editable = bool(editable)
        self._canvas.draw_idle()

    def set_peak_marks_enabled(self, enabled: bool, *, max_marks: int = 15) -> None:
        """Toggle TOF-DR-style integer-mass marks on prominent peaks."""
        self._peak_marks_enabled = bool(enabled)
        self._peak_marks_max = max(1, int(max_marks))
        self._remove_peak_marks()
        self._apply_peak_marks()
        self._canvas.draw_idle()

    @property
    def peak_marks_enabled(self) -> bool:
        return self._peak_marks_enabled

    def set_y_expander(self, factor: float) -> None:
        """Stretch the low-intensity region: linear-Y upper = max / factor.

        ``1.0`` disables the expander.  Logarithmic Y already expands small
        signals, so the factor is ignored while log scale is active.
        """
        factor = float(factor)
        if not np.isfinite(factor) or factor < 1.0:
            raise ValueError("expander factor must be finite and >= 1.0")
        self._y_expander = factor
        self._apply_y_scale_limits(self._plotted_y_values())
        self._capture_home_limits(update_x=False)
        self._canvas.draw_idle()

    @property
    def y_expander(self) -> float:
        return self._y_expander

    def _remove_peak_marks(self) -> None:
        for artist in self._peak_mark_artists:
            try:
                artist.remove()
            except (ValueError, NotImplementedError):
                pass
        self._peak_mark_artists = []

    def _apply_peak_marks(self) -> None:
        """Label the strongest well-separated local maxima with integer m/z."""
        if (
            not self._peak_marks_enabled
            or self._current_mass_axis is None
            or self._current_spectrum is None
        ):
            return
        axis = np.asarray(self._current_mass_axis, dtype=float)
        spectrum = np.asarray(self._current_spectrum, dtype=float)
        if axis.size < 3 or not bool(np.isfinite(spectrum).any()):
            return
        maximum = float(np.nanmax(spectrum))
        if not np.isfinite(maximum) or maximum <= 0.0:
            return
        is_peak = (spectrum[1:-1] >= spectrum[:-2]) & (spectrum[1:-1] > spectrum[2:])
        candidates = np.flatnonzero(is_peak) + 1
        candidates = candidates[spectrum[candidates] >= maximum * 0.01]
        if not candidates.size:
            return
        order = candidates[np.argsort(spectrum[candidates])[::-1]]
        span = float(axis.max() - axis.min()) or 1.0
        chosen: list[int] = []
        used_labels: set[int] = set()
        used_masses: list[float] = []
        for index in order:
            mass = float(axis[index])
            label = int(round(mass))
            if label in used_labels:
                continue
            if any(abs(mass - other) < span * 0.02 for other in used_masses):
                continue
            used_labels.add(label)
            used_masses.append(mass)
            chosen.append(int(index))
            if len(chosen) >= self._peak_marks_max:
                break
        for index in sorted(chosen, key=lambda i: float(axis[i])):
            mass = float(axis[index])
            intensity = float(spectrum[index])
            text = self._ax.annotate(
                str(int(round(mass))),
                xy=(mass, intensity),
                xytext=(0, 7),
                textcoords="offset points",
                ha="center",
                fontsize=8,
                color="#4a637d",
                zorder=9,
                fontproperties=self._font_properties,
            )
            self._peak_mark_artists.append(text)

    def set_axis_labels(self, x_label: str, y_label: str) -> None:
        """Set persistent quantity/unit labels for this reusable plot panel."""
        self._x_label_source = source_text(str(x_label))
        self._y_label_source = source_text(str(y_label))
        self._apply_axis_text()
        self._canvas.draw_idle()

    def set_title_context(self, context: str = "") -> None:
        """Append a non-translated dataset identity to every plot title."""
        self._title_context = str(context)
        self._apply_axis_text()
        self._canvas.draw_idle()

    def set_language(self, language: str) -> None:
        self._language = normalize_language(language)
        self._apply_axes_theme()
        if self._current_mass_axis is None:
            self._show_empty_state()
        self._update_canvas_tooltip()
        self._canvas.draw_idle()

    def _on_scroll(self, event) -> None:
        """Zoom at the pointer, including independent X/Y axis gutters."""
        region = self._event_region(event)
        if region == "outside" or event.x is None or event.y is None:
            return
        step = self._normalized_scroll_step(event)
        if step == 0.0:
            button = getattr(event, "button", None)
            if button not in {"up", "down"}:
                return
            step = 1.0 if button == "up" else -1.0
        if region == "x_axis":
            axes = "x"
        elif region == "y_axis":
            axes = "y"
        else:
            key = self._event_key(event)
            axes = "x" if "shift" in key else "y" if self._has_control(key) else "both"
        xdata, ydata = self._event_data(event)
        xlim = tuple(map(float, self._ax.get_xlim()))
        ylim = tuple(map(float, self._ax.get_ylim()))
        if not np.isfinite(xdata):
            xdata = self._interval_center(xlim, logarithmic=False)
        if not np.isfinite(ydata) or (self._log_scale and ydata <= 0.0):
            ydata = self._interval_center(ylim, logarithmic=self._log_scale)
        self.zoom_at(
            1.25 ** (-step),
            axes=axes,
            center=(float(xdata), float(ydata)),
        )

    def _on_button_press(self, event) -> None:
        region = self._event_region(event)
        if region == "outside" or event.x is None or event.y is None:
            return
        if getattr(event, "dblclick", False) and self._button_is(
            event.button,
            MouseButton.LEFT,
        ):
            self._cancel_gesture(restore=False)
            axes = "x" if region == "x_axis" else "y" if region == "y_axis" else "both"
            self.reset_view(axes)
            return

        key = self._event_key(event)
        is_left = self._button_is(event.button, MouseButton.LEFT)
        is_middle = self._button_is(event.button, MouseButton.MIDDLE)
        is_right = self._button_is(event.button, MouseButton.RIGHT)
        # Grabbing an integration-boundary line wins over pan/box/select so
        # the red lines always stay directly draggable in the peak window.
        if is_left and region == "plot":
            bound_index = self._window_bound_hit(event)
            if bound_index is not None:
                start_x, _ = self._event_data(event)
                self._gesture = {
                    "kind": "window_bound",
                    "which": int(bound_index),
                    "region": region,
                    "button": event.button,
                    "start_px": (float(event.x), float(event.y)),
                    "last_px": (float(event.x), float(event.y)),
                    "start_data": (float(start_x), 0.0),
                    "original": (
                        float(self._window_bound_lines[0].get_xdata()[0]),
                        float(self._window_bound_lines[1].get_xdata()[0]),
                    ),
                    "moved": False,
                }
                self._canvas.setCursor(Qt.SizeHorCursor)
                return
        if is_right and region == "plot":
            kind = "box"
        elif (
            is_left
            and region == "plot"
            and self._peak_selection_enabled
            and self._has_control(key)
        ):
            kind = "select"
        elif is_left and region == "plot" and "shift" in key:
            kind = "box"
        elif is_left or is_middle:
            kind = "pan"
        else:
            return

        axes = "x" if region == "x_axis" else "y" if region == "y_axis" else "both"
        inverse = self._ax.transData.inverted().frozen()
        start_x, start_y = self._event_data(event)
        self._gesture = {
            "kind": kind,
            "region": region,
            "axes": axes,
            "inverse": inverse,
            "start_data": (float(start_x), float(start_y)),
            "start_px": (float(event.x), float(event.y)),
            "last_px": (float(event.x), float(event.y)),
            "xlim": tuple(map(float, self._ax.get_xlim())),
            "ylim": tuple(map(float, self._ax.get_ylim())),
            "button": event.button,
            "moved": False,
        }
        if kind in {"box", "select"}:
            self._gesture_background = self._canvas.copy_from_bbox(self._ax.bbox)
            self._canvas.setCursor(Qt.CrossCursor)
        else:
            self._canvas.setCursor(Qt.ClosedHandCursor)

    def _on_button_release(self, event) -> None:
        gesture = self._gesture
        if gesture is None:
            return
        self._gesture = None
        self._clear_gesture_overlay()
        if not self._buttons_match(event.button, gesture["button"]):
            self._update_cursor_for_region(self._event_region(event), self._event_key(event))
            return
        if not bool(gesture["moved"]):
            self._update_cursor_for_region(self._event_region(event), self._event_key(event))
            return

        kind = str(gesture["kind"])
        region = self._event_region(event)
        if kind == "window_bound":
            self._emit_window_bounds()
            self._update_cursor_for_region(region, self._event_key(event))
            return
        if kind in {"box", "select"} and region != "outside" and event.x is not None:
            if region == "plot":
                end_x, end_y = self._event_data(event)
            else:
                end_x, end_y = self._clamped_event_data(event)
            start_x, start_y = gesture["start_data"]
            if kind == "box":
                self._apply_box_zoom(
                    (float(start_x), float(start_y)),
                    (float(end_x), float(end_y)),
                )
            else:
                self._emit_mass_selection(float(start_x), float(end_x))
        if kind == "pan":
            self._finish_pan_redraw()
        self._update_cursor_for_region(region, self._event_key(event))

    def _on_motion(self, event) -> None:
        region = self._event_region(event)
        if region == "plot" and event.xdata is not None and event.ydata is not None:
            if np.isfinite(event.xdata) and np.isfinite(event.ydata):
                sample = self._nearest_sample(float(event.xdata))
                if sample is None:
                    sample = (float(event.xdata), float(event.ydata))
                self.cursor_moved.emit(*sample)
        else:
            self.cursor_left.emit()
        gesture = self._gesture
        if gesture is None:
            self._update_cursor_for_region(region, self._event_key(event))
            # Hover affordance: an editable boundary line shows a ↔ cursor.
            if region == "plot" and self._window_bound_hit(event) is not None:
                self._canvas.setCursor(Qt.SizeHorCursor)
            return
        if event.x is None or event.y is None:
            return
        current_px = (float(event.x), float(event.y))
        gesture["last_px"] = current_px
        start_px = gesture["start_px"]
        distance = float(np.hypot(current_px[0] - start_px[0], current_px[1] - start_px[1]))
        drag_threshold = (
            self._drag_threshold_logical_px * float(self._canvas.devicePixelRatioF())
        )
        if distance < drag_threshold:
            return
        gesture["moved"] = True
        kind = str(gesture["kind"])
        if kind == "window_bound":
            self._drag_window_bound(int(gesture["which"]), current_px)
            return
        if kind == "box":
            self._draw_box_overlay(start_px, current_px)
            return
        if kind == "select":
            self._draw_selection_overlay(float(start_px[0]), float(current_px[0]))
            return

        inverse = gesture["inverse"]
        current_x, current_y = inverse.transform((float(event.x), float(event.y)))
        start_x, start_y = gesture["start_data"]
        initial_xlim = gesture["xlim"]
        initial_ylim = gesture["ylim"]
        axes = str(gesture["axes"])
        if axes in {"x", "both"}:
            dx = float(start_x) - float(current_x)
            new_xlim = (float(initial_xlim[0]) + dx, float(initial_xlim[1]) + dx)
            self._set_xlim_checked(*self._clamp_interval(new_xlim, self._home_xlim))
        if axes in {"y", "both"}:
            if self._log_scale:
                if current_y <= 0.0 or start_y <= 0.0:
                    return
                ratio = float(start_y) / float(current_y)
                new_ylim = (
                    float(initial_ylim[0]) * ratio,
                    float(initial_ylim[1]) * ratio,
                )
                new_ylim = self._clamp_log_interval(new_ylim, self._home_ylim)
            else:
                dy = float(start_y) - float(current_y)
                new_ylim = (
                    float(initial_ylim[0]) + dy,
                    float(initial_ylim[1]) + dy,
                )
                new_ylim = self._clamp_interval(new_ylim, self._home_ylim)
            self._set_ylim_checked(*new_ylim)
        self._update_primary_line_for_view()
        self._request_pan_redraw()

    def _on_key_press(self, event) -> None:
        if self._event_key(event) in {"escape", "esc"}:
            self._cancel_gesture(restore=True)

    def _on_figure_leave(self, _event) -> None:
        self.cursor_left.emit()
        self._cancel_gesture(restore=False)
        self._canvas.setCursor(Qt.ArrowCursor)

    def _on_draw(self, event) -> None:
        """Cache rendered axis targets; recomputing them per motion is costly."""
        renderer = getattr(event, "renderer", None) or self._canvas.get_renderer()
        self._axis_x_tight = self._ax.xaxis.get_tightbbox(renderer)
        self._axis_y_tight = self._ax.yaxis.get_tightbbox(renderer)

    def _apply_axes_theme(self) -> None:
        self._ax.set_facecolor("#ffffff")
        if self._log_scale:
            self._ax.set_yscale("log", nonpositive="clip")
        else:
            self._ax.set_yscale("linear")
        self._apply_axis_text()
        self._ax.tick_params(colors="#5c7185", labelsize=9, length=4, width=0.8)
        # Publication-style framing: drop the top/right spines, keep a light
        # horizontal-only grid so intensities are easy to read without clutter.
        self._ax.spines["top"].set_visible(False)
        self._ax.spines["right"].set_visible(False)
        for side in ("left", "bottom"):
            self._ax.spines[side].set_color("#afc6d8")
            self._ax.spines[side].set_linewidth(0.9)
        self._ax.grid(True, axis="y", color="#e4edf5", alpha=0.9, linewidth=0.7)
        self._ax.grid(False, axis="x")
        self._update_figure_margins()

    def _update_figure_margins(self) -> None:
        """Reserve DPI-aware space for the Y title and wide count labels."""
        device_ratio = max(float(self._canvas.devicePixelRatioF()), 1.0)
        figure_width = max(
            float(self._figure.bbox.width),
            float(self._canvas.width()) * device_ratio,
            1.0,
        )
        # A fixed 7% margin clipped six-digit intensities on real RAW spectra.
        left_margin = min(0.22, max(0.09, (96.0 * device_ratio) / figure_width))
        self._figure.subplots_adjust(
            left=left_margin,
            right=0.985,
            top=0.90,
            bottom=0.15,
        )

    def _apply_axis_text(self) -> None:
        self._ax.set_xlabel(
            self._tr(self._x_label_source),
            color="#274a68",
            fontsize=10,
            fontproperties=self._font_properties,
        )
        self._ax.set_ylabel(
            self._tr(self._y_label_source),
            color="#274a68",
            fontsize=10,
            fontproperties=self._font_properties,
        )
        title = "".join(
            str(part) if isinstance(part, Literal) else self._tr(part)
            for part in self._title_parts
        ) + self._title_context
        self._ax.set_title(
            title,
            color="#123b63",
            fontsize=12,
            fontweight="bold",
            pad=10,
            fontproperties=self._font_properties,
        )
        self._canvas.setAccessibleName(title)
        self._canvas.setAccessibleDescription(
            f"{self._tr(self._x_label_source)}; {self._tr(self._y_label_source)}"
        )

    def _show_empty_state(self) -> None:
        """Render one quiet, view-specific instruction when no trace is loaded."""
        if self._empty_artist is not None:
            try:
                self._empty_artist.remove()
            except (ValueError, NotImplementedError):
                pass
        message = self._tr(self._empty_message_source)
        # Long single-line instructions (e.g. the Profiles empty state) used to
        # overflow the axes and get clipped by neighbouring panels; wrap them.
        import textwrap

        wrapped = "\n".join(
            textwrap.fill(line, width=58) if line else ""
            for line in message.splitlines()
        )
        self._empty_artist = self._ax.text(
            0.5,
            0.52,
            wrapped,
            transform=self._ax.transAxes,
            ha="center",
            va="center",
            color="#6d8295",
            fontsize=10,
            fontproperties=self._font_properties,
        )

    def _install_gesture_artists(self) -> None:
        """Recreate lightweight drag feedback after every ``Axes.clear()``."""
        self._pan_draw_timer.stop()
        self._gesture = None
        self._gesture_background = None
        self._axis_x_tight = None
        self._axis_y_tight = None
        self._primary_line = None
        self._peak_highlight = None
        self._peak_mark_artists = []
        self._window_bound_lines = []
        self._window_bounds_editable = False
        self._canvas.setCursor(Qt.ArrowCursor)
        self.cursor_left.emit()
        self._box_artist = Rectangle(
            (0.0, 0.0),
            0.0,
            0.0,
            facecolor="#2d8fd5",
            edgecolor="#1268b3",
            linewidth=1.0,
            alpha=0.14,
            visible=False,
            animated=True,
            zorder=20,
        )
        self._ax.add_patch(self._box_artist)
        self._selection_artist = Rectangle(
            (0.0, 0.0),
            0.0,
            1.0,
            transform=self._ax.get_xaxis_transform(),
            facecolor="#2d8fd5",
            edgecolor="#1268b3",
            linewidth=1.0,
            alpha=0.18,
            visible=False,
            animated=True,
            zorder=20,
        )
        self._ax.add_patch(self._selection_artist)

    def _event_region(self, event) -> str:
        """Return ``plot``, ``x_axis``, ``y_axis`` or ``outside`` for an event."""
        x = getattr(event, "x", None)
        y = getattr(event, "y", None)
        if x is None or y is None or not np.isfinite([x, y]).all():
            return "outside"
        x = float(x)
        y = float(y)
        # Matplotlib mouse coordinates are physical display pixels.  Qt widget
        # width/height are logical pixels on high-DPI screens, so use the
        # Figure bbox rather than ``canvas.get_width_height()`` here.
        figure_bbox = self._figure.bbox
        if not figure_bbox.contains(x, y):
            return "outside"
        bbox = self._ax.bbox
        pixel_ratio = float(self._canvas.devicePixelRatioF())
        spine_target = 4.0 * pixel_ratio
        near_x_spine = (
            bbox.x0 <= x <= bbox.x1
            and bbox.y0 - spine_target <= y <= bbox.y0 + spine_target
        )
        near_y_spine = (
            bbox.x0 - spine_target <= x <= bbox.x0 + spine_target
            and bbox.y0 <= y <= bbox.y1
        )
        if near_x_spine and near_y_spine:
            return "x_axis" if abs(y - bbox.y0) <= abs(x - bbox.x0) else "y_axis"
        if near_x_spine:
            return "x_axis"
        if near_y_spine:
            return "y_axis"
        if bbox.contains(x, y):
            return "plot"

        # Matplotlib reports ``inaxes=None`` over ticks, labels and spines.  Use
        # both the rendered axis bounds and a modest edge band so those familiar
        # scientific-software targets remain interactive even with short labels.
        if self._axis_x_tight is None or self._axis_y_tight is None:
            renderer = self._canvas.get_renderer()
            self._axis_x_tight = self._ax.xaxis.get_tightbbox(renderer)
            self._axis_y_tight = self._ax.yaxis.get_tightbbox(renderer)
        x_tight = self._axis_x_tight
        y_tight = self._axis_y_tight
        x_hit = (
            bbox.x0 <= x <= bbox.x1
            and bbox.y0 - 72.0 * pixel_ratio <= y < bbox.y0
        )
        y_hit = (
            bbox.x0 - 88.0 * pixel_ratio <= x < bbox.x0
            and bbox.y0 <= y <= bbox.y1
        )
        if x_tight is not None:
            x_hit = x_hit or bool(x_tight.contains(x, y))
        if y_tight is not None:
            y_hit = y_hit or bool(y_tight.contains(x, y))
        if x_hit and y_hit:
            return "x_axis" if abs(y - bbox.y0) <= abs(x - bbox.x0) else "y_axis"
        if x_hit:
            return "x_axis"
        if y_hit:
            return "y_axis"
        return "outside"

    def _data_from_pixel(self, x: float, y: float) -> tuple[float, float]:
        data_x, data_y = self._ax.transData.inverted().transform((float(x), float(y)))
        return float(data_x), float(data_y)

    def _event_data(self, event) -> tuple[float, float]:
        """Prefer Matplotlib's sub-pixel data coordinates inside the plot."""
        xdata = getattr(event, "xdata", None)
        ydata = getattr(event, "ydata", None)
        if (
            event.inaxes is self._ax
            and xdata is not None
            and ydata is not None
            and np.isfinite([xdata, ydata]).all()
        ):
            return float(xdata), float(ydata)
        return self._data_from_pixel(float(event.x), float(event.y))

    def _clamped_event_data(self, event) -> tuple[float, float]:
        """Convert an axis-gutter release at the nearest plot boundary."""
        bbox = self._ax.bbox
        x = float(np.clip(float(event.x), bbox.x0, bbox.x1))
        y = float(np.clip(float(event.y), bbox.y0, bbox.y1))
        return self._data_from_pixel(x, y)

    @staticmethod
    def _event_key(event) -> str:
        """Combine legacy key state with backend-native mouse modifiers."""
        parts = [str(getattr(event, "key", "") or "").lower()]
        modifiers = getattr(event, "modifiers", ()) or ()
        if isinstance(modifiers, str):
            modifiers = (modifiers,)
        parts.extend(str(modifier).lower() for modifier in modifiers)
        return "+".join(part for part in parts if part)

    @staticmethod
    def _normalized_scroll_step(event) -> float:
        """Return bounded wheel notches, normalizing Qt precision-touchpad pixels."""
        raw_step = float(getattr(event, "step", 0.0) or 0.0)
        gui_event = getattr(event, "guiEvent", None)
        if gui_event is not None and hasattr(gui_event, "pixelDelta"):
            try:
                pixel_delta = gui_event.pixelDelta()
                if not pixel_delta.isNull():
                    pixels = float(pixel_delta.y())
                    if np.isfinite(pixels) and pixels != 0.0:
                        # Qt reports precision-touchpad movement in screen
                        # pixels.  Roughly 60 px per wheel notch gives smooth,
                        # controllable zoom without a 9x jump from a light swipe.
                        return float(np.clip(pixels / 60.0, -3.0, 3.0))
            except (AttributeError, RuntimeError, TypeError, ValueError):
                pass
        if not np.isfinite(raw_step):
            return 0.0
        return float(np.clip(raw_step, -3.0, 3.0))

    @staticmethod
    def _has_control(key: str) -> bool:
        return "control" in key or "ctrl" in key

    @staticmethod
    def _button_is(button, expected: MouseButton) -> bool:
        try:
            return button == expected or int(button) == int(expected.value)
        except (TypeError, ValueError):
            return False

    @classmethod
    def _buttons_match(cls, first, second) -> bool:
        return any(
            cls._button_is(first, candidate) and cls._button_is(second, candidate)
            for candidate in (MouseButton.LEFT, MouseButton.MIDDLE, MouseButton.RIGHT)
        )

    def _apply_box_zoom(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
    ) -> None:
        xmin, xmax = sorted((float(start[0]), float(end[0])))
        ymin, ymax = sorted((float(start[1]), float(end[1])))
        if not np.isfinite([xmin, xmax, ymin, ymax]).all():
            return
        old_xlim = tuple(map(float, self._ax.get_xlim()))
        old_ylim = tuple(map(float, self._ax.get_ylim()))
        if not self._set_xlim_checked(xmin, xmax):
            return
        if not self._set_ylim_checked(ymin, ymax):
            self._set_xlim_checked(*old_xlim)
            self._set_ylim_checked(*old_ylim)
            return
        self._update_primary_line_for_view()
        self._canvas.draw_idle()

    def _emit_mass_selection(self, start_x: float, end_x: float) -> None:
        xmin, xmax = sorted((float(start_x), float(end_x)))
        minimum_span = np.finfo(float).eps * max(1.0, abs(xmin), abs(xmax))
        if not np.isfinite([xmin, xmax]).all() or xmax - xmin <= minimum_span:
            return
        self.mass_selected.emit((xmin + xmax) / 2.0, (xmax - xmin) / 2.0)

    def _window_bound_hit(self, event) -> int | None:
        """Index of the editable boundary line under the pointer, if any."""
        if not self._window_bounds_editable or len(self._window_bound_lines) != 2:
            return None
        x = getattr(event, "x", None)
        if x is None or not np.isfinite(float(x)):
            return None
        tolerance = self._window_grab_tolerance_px * float(
            self._canvas.devicePixelRatioF()
        )
        pointer_px = float(x)
        best: tuple[int, float] | None = None
        for index, line in enumerate(self._window_bound_lines):
            bound = float(line.get_xdata()[0])
            line_px = float(self._ax.transData.transform((bound, 0.0))[0])
            distance = abs(line_px - pointer_px)
            if distance <= tolerance and (best is None or distance < best[1]):
                best = (index, distance)
        return best[0] if best is not None else None

    def _drag_window_bound(self, index: int, current_px: tuple[float, float]) -> None:
        if len(self._window_bound_lines) != 2:
            return
        xdata, _ = self._data_from_pixel(*current_px)
        if not np.isfinite(xdata):
            return
        xlim = tuple(sorted(map(float, self._ax.get_xlim())))
        xdata = min(max(float(xdata), xlim[0]), xlim[1])
        self._window_bound_lines[index].set_xdata([xdata, xdata])
        self._canvas.draw_idle()

    def _emit_window_bounds(self) -> None:
        if len(self._window_bound_lines) != 2:
            return
        lo, hi = sorted(float(line.get_xdata()[0]) for line in self._window_bound_lines)
        if np.isfinite([lo, hi]).all() and hi > lo:
            self.window_bounds_changed.emit(lo, hi)

    def _draw_box_overlay(
        self,
        start_px: tuple[float, float],
        current_px: tuple[float, float],
    ) -> None:
        start_x, start_y = self._data_from_pixel(*start_px)
        end_x, end_y = self._data_from_pixel(*current_px)
        xmin, xmax = sorted((start_x, end_x))
        ymin, ymax = sorted((start_y, end_y))
        if self._log_scale and ymin <= 0.0:
            ymin = max(np.finfo(float).tiny, float(self._ax.get_ylim()[0]))
        if not np.isfinite([xmin, xmax, ymin, ymax]).all() or ymax <= ymin:
            return
        self._selection_artist.set_visible(False)
        self._box_artist.set_bounds(xmin, ymin, xmax - xmin, ymax - ymin)
        self._box_artist.set_visible(True)
        self._blit_gesture_artist(self._box_artist)

    def _draw_selection_overlay(self, start_x_px: float, current_x_px: float) -> None:
        start_x, _ = self._data_from_pixel(start_x_px, float(self._ax.bbox.y0))
        end_x, _ = self._data_from_pixel(current_x_px, float(self._ax.bbox.y0))
        xmin, xmax = sorted((start_x, end_x))
        if not np.isfinite([xmin, xmax]).all():
            return
        self._box_artist.set_visible(False)
        self._selection_artist.set_x(xmin)
        self._selection_artist.set_width(xmax - xmin)
        self._selection_artist.set_visible(True)
        self._blit_gesture_artist(self._selection_artist)

    def _blit_gesture_artist(self, artist) -> None:
        if self._gesture_background is None:
            self._canvas.draw_idle()
            return
        self._canvas.restore_region(self._gesture_background)
        self._ax.draw_artist(artist)
        self._canvas.blit(self._ax.bbox)

    def _clear_gesture_overlay(self) -> None:
        self._box_artist.set_visible(False)
        self._selection_artist.set_visible(False)
        if self._gesture_background is not None:
            self._canvas.restore_region(self._gesture_background)
            self._canvas.blit(self._ax.bbox)
        self._gesture_background = None

    def _request_pan_redraw(self) -> None:
        now = monotonic()
        remaining = self._pan_draw_interval - (now - self._pan_last_draw_at)
        if remaining <= 0.0:
            self._pan_last_draw_at = now
            self._canvas.draw_idle()
            return
        if not self._pan_draw_timer.isActive():
            self._pan_draw_timer.start(max(1, round(remaining * 1000.0)))

    def _flush_pan_redraw(self) -> None:
        self._pan_last_draw_at = monotonic()
        self._canvas.draw_idle()

    def _finish_pan_redraw(self) -> None:
        self._pan_draw_timer.stop()
        self._pan_last_draw_at = monotonic()
        self._canvas.draw_idle()

    def _cancel_gesture(self, *, restore: bool) -> None:
        gesture = self._gesture
        self._gesture = None
        self._pan_draw_timer.stop()
        self._clear_gesture_overlay()
        if restore and gesture is not None:
            if str(gesture["kind"]) == "window_bound":
                original = gesture.get("original")
                if original and len(self._window_bound_lines) == 2:
                    self._window_bound_lines[0].set_xdata(
                        [float(original[0]), float(original[0])]
                    )
                    self._window_bound_lines[1].set_xdata(
                        [float(original[1]), float(original[1])]
                    )
            else:
                self._set_xlim_checked(*gesture["xlim"])
                self._set_ylim_checked(*gesture["ylim"])
            self._canvas.draw_idle()
        elif gesture is not None and str(gesture["kind"]) == "pan":
            self._finish_pan_redraw()

    def _update_cursor_for_region(self, region: str, key: str = "") -> None:
        if region == "plot":
            semantic_modifier = "shift" in key or (
                self._peak_selection_enabled and self._has_control(key)
            )
            cursor = Qt.CrossCursor if semantic_modifier else Qt.OpenHandCursor
        elif region == "x_axis":
            cursor = Qt.SizeHorCursor
        elif region == "y_axis":
            cursor = Qt.SizeVerCursor
        else:
            cursor = Qt.ArrowCursor
        self._canvas.setCursor(cursor)

    def _capture_latest_series(self) -> None:
        """Keep cursor readout aligned when callers plot directly on ``ax``."""
        for line in reversed(self._ax.lines):
            xdata = np.asarray(line.get_xdata(), dtype=float).ravel()
            ydata = np.asarray(line.get_ydata(), dtype=float).ravel()
            if xdata.size > 2 and xdata.size == ydata.size:
                if (
                    line is self._primary_line
                    and self._current_mass_axis is not None
                    and self._current_spectrum is not None
                ):
                    return
                self._current_mass_axis = xdata
                self._current_spectrum = ydata
                self._current_x_monotonic = self._is_monotonic(xdata)
                self._primary_line = line
                return

    @staticmethod
    def _is_monotonic(xdata: np.ndarray) -> bool:
        return xdata.size < 2 or bool(np.all(np.diff(xdata) >= 0.0))

    def _display_point_budget(self) -> int:
        width = max(float(self._ax.bbox.width), 1.0)
        return max(
            self._minimum_display_points,
            int(round(width * self._display_points_per_pixel)),
        )

    @staticmethod
    def _decimate_series(
        xdata: np.ndarray,
        ydata: np.ndarray,
        max_points: int,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Build a pixel-scale min/max envelope without losing narrow peaks."""
        xdata = np.asarray(xdata, dtype=float).ravel()
        ydata = np.asarray(ydata, dtype=float).ravel()
        if xdata.size != ydata.size or xdata.size <= max(max_points, 4):
            return xdata, ydata

        block_size = max(1, int(np.ceil((2.0 * xdata.size) / max_points)))
        starts = np.arange(0, xdata.size, block_size, dtype=int)
        finite = np.isfinite(ydata)
        minimum_source = np.where(finite, ydata, np.inf)
        maximum_source = np.where(finite, ydata, -np.inf)
        minima = np.minimum.reduceat(minimum_source, starts)
        maxima = np.maximum.reduceat(maximum_source, starts)
        valid = np.logical_or.reduceat(finite, starts)
        minima[~valid] = np.nan
        maxima[~valid] = np.nan
        centers = np.minimum(starts + block_size // 2, xdata.size - 1)
        envelope_x = np.repeat(xdata[centers], 2)
        envelope_y = np.column_stack((minima, maxima)).ravel()
        return (
            np.concatenate(([xdata[0]], envelope_x, [xdata[-1]])),
            np.concatenate(([ydata[0]], envelope_y, [ydata[-1]])),
        )

    def _update_primary_line_for_view(self) -> None:
        line = self._primary_line
        xdata = self._current_mass_axis
        ydata = self._current_spectrum
        if line is None or xdata is None or ydata is None or not xdata.size:
            return
        xmin, xmax = sorted(map(float, self._ax.get_xlim()))
        if self._current_x_monotonic:
            lower = max(0, int(np.searchsorted(xdata, xmin, side="left")) - 1)
            upper = min(xdata.size, int(np.searchsorted(xdata, xmax, side="right")) + 1)
            visible_x = xdata[lower:upper]
            visible_y = ydata[lower:upper]
        else:
            mask = np.isfinite(xdata) & (xdata >= xmin) & (xdata <= xmax)
            visible_x = xdata[mask]
            visible_y = ydata[mask]
        if not visible_x.size:
            return
        display_x, display_y = self._decimate_series(
            visible_x,
            visible_y,
            self._display_point_budget(),
        )
        line.set_data(display_x, display_y)

    def _capture_home_limits(
        self,
        *,
        update_x: bool = True,
        update_y: bool = True,
    ) -> None:
        if update_x:
            lower, upper = map(float, self._ax.get_xlim())
            if self._x_minimum is not None:
                lower = self._x_minimum
                if upper <= lower:
                    upper = lower + 1.0
                self._ax.set_xlim(lower, upper)
            self._home_xlim = (lower, upper)
        if update_y:
            ylim = tuple(map(float, self._ax.get_ylim()))
            if not self._log_scale or ylim[0] > 0.0:
                self._home_ylim = ylim

    def _set_ylim_checked(self, lower: float, upper: float) -> bool:
        lower, upper = sorted((float(lower), float(upper)))
        if not np.isfinite([lower, upper]).all() or upper <= lower:
            return False
        if self._log_scale:
            if upper <= 0.0:
                return False
            lower = max(lower, np.finfo(float).tiny)
        if upper - lower <= np.finfo(float).eps * max(1.0, abs(upper)):
            return False
        self._ax.set_ylim(lower, upper)
        return True

    def _set_xlim_checked(self, lower: float, upper: float) -> bool:
        lower, upper = sorted((float(lower), float(upper)))
        if self._x_minimum is not None:
            lower = max(lower, self._x_minimum)
        if not np.isfinite([lower, upper]).all() or upper <= lower:
            return False
        home_span = (
            abs(self._home_xlim[1] - self._home_xlim[0])
            if self._home_xlim is not None
            else upper - lower
        )
        minimum_span = max(home_span * 1e-9, np.finfo(float).eps * 100.0)
        if upper - lower < minimum_span:
            return False
        self._ax.set_xlim(lower, upper)
        return True

    @staticmethod
    def _scaled_interval(
        interval: tuple[float, float],
        center: float,
        factor: float,
    ) -> tuple[float, float]:
        lower, upper = map(float, interval)
        return (
            center + (lower - center) * factor,
            center + (upper - center) * factor,
        )

    @staticmethod
    def _scaled_log_interval(
        interval: tuple[float, float],
        center: float,
        factor: float,
    ) -> tuple[float, float]:
        lower, upper = map(float, interval)
        if lower <= 0.0 or upper <= 0.0:
            return interval
        if center <= 0.0 or not np.isfinite(center):
            center = float(np.sqrt(lower * upper))
        log_lower, log_upper, log_center = np.log10((lower, upper, center))
        return (
            float(10.0 ** (log_center + (log_lower - log_center) * factor)),
            float(10.0 ** (log_center + (log_upper - log_center) * factor)),
        )

    @staticmethod
    def _interval_center(
        interval: tuple[float, float],
        *,
        logarithmic: bool,
    ) -> float:
        lower, upper = map(float, interval)
        if logarithmic and lower > 0.0 and upper > 0.0:
            return float(np.sqrt(lower * upper))
        return (lower + upper) / 2.0

    @staticmethod
    def _clamp_interval(
        interval: tuple[float, float],
        home: tuple[float, float] | None,
    ) -> tuple[float, float]:
        lower, upper = sorted(map(float, interval))
        if home is None:
            return lower, upper
        home_lower, home_upper = sorted(map(float, home))
        span = upper - lower
        home_span = home_upper - home_lower
        if span >= home_span:
            return home_lower, home_upper
        if lower < home_lower:
            upper += home_lower - lower
            lower = home_lower
        if upper > home_upper:
            lower -= upper - home_upper
            upper = home_upper
        return max(home_lower, lower), min(home_upper, upper)

    @staticmethod
    def _clamp_log_interval(
        interval: tuple[float, float],
        home: tuple[float, float] | None,
    ) -> tuple[float, float]:
        lower, upper = sorted(map(float, interval))
        if lower <= 0.0 or upper <= 0.0 or home is None:
            return lower, upper
        home_lower, home_upper = sorted(map(float, home))
        if home_lower <= 0.0 or home_upper <= 0.0:
            return lower, upper
        log_lower, log_upper = np.log10((lower, upper))
        home_log_lower, home_log_upper = np.log10((home_lower, home_upper))
        span = float(log_upper - log_lower)
        home_span = float(home_log_upper - home_log_lower)
        if span >= home_span:
            return home_lower, home_upper
        if log_lower < home_log_lower:
            log_upper += home_log_lower - log_lower
            log_lower = home_log_lower
        if log_upper > home_log_upper:
            log_lower -= log_upper - home_log_upper
            log_upper = home_log_upper
        return float(10.0**log_lower), float(10.0**log_upper)

    def _update_canvas_tooltip(self) -> None:
        if self._peak_selection_enabled:
            hint = (
                "Wheel: zoom · Drag: pan · Right/Shift-drag: box zoom · "
                "Ctrl-drag: Peak ID · Double-click: reset"
            )
        else:
            hint = (
                "Wheel: zoom · Drag: pan · Right/Shift-drag: box zoom · "
                "Double-click: reset"
            )
        self._canvas.setToolTip(self._tr(hint))

    def _nearest_sample(self, x_value: float) -> tuple[float, float] | None:
        """Return the nearest plotted sample without scanning a large RAW trace."""
        if self._current_mass_axis is not None and self._current_spectrum is not None:
            xdata = self._current_mass_axis
            ydata = self._current_spectrum
        else:
            candidates = [
                line
                for line in self._ax.lines
                if np.asarray(line.get_xdata()).size == np.asarray(line.get_ydata()).size
                and np.asarray(line.get_xdata()).size > 2
            ]
            if not candidates:
                return None
            line = max(candidates, key=lambda item: np.asarray(item.get_xdata()).size)
            xdata = np.asarray(line.get_xdata(), dtype=float).ravel()
            ydata = np.asarray(line.get_ydata(), dtype=float).ravel()
        if xdata.size == 0 or xdata.size != ydata.size:
            return None
        index = int(np.searchsorted(xdata, x_value))
        index = min(max(index, 0), xdata.size - 1)
        if index and abs(x_value - xdata[index - 1]) <= abs(xdata[index] - x_value):
            index -= 1
        x_sample = float(xdata[index])
        y_sample = float(ydata[index])
        if not np.isfinite(x_sample) or not np.isfinite(y_sample):
            return None
        return x_sample, y_sample

    def _plotted_y_values(self) -> np.ndarray:
        values = [np.asarray(line.get_ydata(), dtype=float) for line in self._ax.lines]
        values = [value.ravel() for value in values if value.size]
        return np.concatenate(values) if values else np.empty(0, dtype=float)

    def _apply_y_scale_limits(
        self,
        values,
        *,
        upper_factor: float = 1.15,
    ) -> None:
        data = np.asarray(values, dtype=float).ravel()
        finite = data[np.isfinite(data)]
        if not self._log_scale:
            if finite.size:
                top = float(np.max(finite))
                bottom = float(np.min(finite))
                if bottom >= 0.0:
                    if top > 0.0:
                        upper = top * upper_factor / self._y_expander
                    else:
                        upper = 1.0
                    self._ax.set_ylim(0.0, upper)
            return

        positive = finite[finite > 0.0]
        if not positive.size:
            # A valid logarithmic axis still needs positive display limits even
            # before data is loaded or when a spectrum contains only zero bins.
            # Matplotlib tries to derive log limits from the plotted data before
            # accepting ``set_ylim``; with an all-zero spectrum that emits a
            # misleading "no positive values" warning despite these explicit
            # positive limits.  Establish the limits while linear, then restore
            # the requested scale so drawing is warning-free.
            self._ax.set_yscale("linear")
            self._ax.set_ylim(1.0, 10.0)
            self._ax.set_yscale("log", nonpositive="clip")
            return
        low = float(np.min(positive))
        high = float(np.max(positive))
        lower = max(low * 0.8, np.finfo(float).tiny)
        upper = high * upper_factor
        if upper <= lower:
            lower = max(low / 10.0, np.finfo(float).tiny)
            upper = high * 10.0
        self._ax.set_ylim(lower, upper)

    def _tr(self, text: str) -> str:
        return translate(text, self._language)

    @staticmethod
    def _find_ui_font() -> FontProperties | None:
        for font_path in (
            Path(r"C:\Windows\Fonts\msyh.ttc"),
            Path(r"C:\Windows\Fonts\simhei.ttf"),
            Path(r"C:\Windows\Fonts\simsun.ttc"),
            Path(r"C:\Windows\Fonts\segoeui.ttf"),
        ):
            if font_path.exists():
                return FontProperties(fname=str(font_path))
        return None
