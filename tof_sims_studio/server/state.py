"""Qt-free application state for the local web server.

Mirrors the data-side responsibilities of ``workers/load_worker.py`` and the
spectrum display path of ``ui/main_window.py`` without importing Qt: reader
registry dispatch, PHI RAW QC gate, dense-vs-streamed load fallback, and the
spectrum source priority (calibrated annotation axis > dense cube total >
streamed summary).
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Callable
from uuid import uuid4
import numpy as np

from tof_sims_studio.core.cancellation import AnalysisCancelled, raise_if_cancelled
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.io.registry import get_readers

ProgressCallback = Callable[[float], None]
CancelCheck = Callable[[], bool]

_DEPTH_PROFILE_METADATA_ONLY_MESSAGE = (
    "Depth profile metadata loaded; full in-memory cube was skipped. "
    "Ion images sum all cycles; depth profiles and 3D use streaming analysis."
)
_SPECTRUM_METADATA_ONLY_MESSAGE = (
    "Spectrum metadata loaded; the dense in-memory cube was skipped. "
    "Total spectrum and ion images use streaming analysis."
)


@dataclass(frozen=True)
class DatasetInfo:
    """Serializable summary of the currently loaded dataset."""

    source_path: str
    name: str
    instrument: str
    polarity: str
    image_shape: list[int]
    mass_range_amu: list[float]
    n_cycles: int
    is_depth_profile: bool
    load_mode: str
    notice: str
    pixel_size_um: float
    generation: int
    analysis_supported: bool = True
    raw_analysis_supported: bool = False
    raw_image_supported: bool = False
    session_id: str = ""


@dataclass(frozen=True)
class DerivedRequest:
    """Dataset and submission identity for one derived operation."""

    operation: str
    generation: int
    token: int


class ServerState:
    """Owns the current dataset, its streamed fallback, and the annotation."""

    def __init__(self) -> None:
        self.lock = RLock()
        self.session_id = uuid4().hex
        self._open_token = 0
        self._derived_tokens: dict[str, int] = {}
        self._derived_sequence = 0
        self._load_mode: str | None = None
        self._load_notice = ""
        self.analysis_supported = True
        self.generation = 0
        self.dataset: SpectrumDataset | None = None
        self.streamed_summary: object | None = None
        self.annotation: object | None = None
        self.depth_summary: object | None = None
        self.depth_window_curves: dict | None = None
        self.volume_payload: dict | None = None
        self.report: dict | None = None
        self.peak_edit_session: object | None = None
        self.manual_calibration_active = False
        self.calibration_baseline_annotation: object | None = None
        self.calibration_baseline_peak_edit_session: object | None = None
        self.calibration_source_summary: object | None = None
        self.calibration_history: list[dict] = []
        # Cube-render tuner: {(source_path, generation, lo, hi): (volume, meta)},
        # LRU-capped by cube_render_api so re-renders skip the RAW rescan.
        self.cube_volume_cache: OrderedDict = OrderedDict()

    # -- loading -----------------------------------------------------------

    def reserve_open(self) -> int:
        """Reserve an open request before scheduling its background work."""
        with self.lock:
            self._open_token += 1
            return self._open_token

    def open_dataset(
        self,
        path: str | Path,
        *,
        progress_cb: ProgressCallback | None = None,
        should_cancel: CancelCheck | None = None,
        open_token: int | None = None,
    ) -> DatasetInfo:
        """Publish a complete load only if its request is still current."""
        token = self.reserve_open() if open_token is None else open_token

        def cancelled() -> bool:
            if should_cancel is not None and should_cancel():
                return True
            with self.lock:
                return token != self._open_token

        raise_if_cancelled(cancelled)
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"No such file: {path}")

        dataset, load_mode, notice = self._load(path, progress_cb, cancelled)
        raise_if_cancelled(cancelled)
        summary = None
        if load_mode == "metadata_streamed":
            try:
                summary = self._stream_total_spectrum(path, cancelled)
            except AnalysisCancelled:
                raise
            except Exception as exc:
                notice = f"{notice} Total spectrum streaming failed: {exc}".strip()
        with self.lock:
            raise_if_cancelled(cancelled)
            info = self._info_for(
                dataset, load_mode, notice,
                generation=self.generation + 1,
                analysis_supported=load_mode != "metadata_only",
            )
            self.invalidate_derived()
            self.dataset = dataset
            self.streamed_summary = summary
            self._load_mode = load_mode
            self._load_notice = notice
            self.analysis_supported = load_mode != "metadata_only"
            self.manual_calibration_active = False
            self.calibration_baseline_annotation = None
            self.calibration_source_summary = None
            self.calibration_history = []
            return info

    def _load(
        self,
        path: Path,
        progress_cb: ProgressCallback | None,
        should_cancel: CancelCheck | None,
    ) -> tuple[SpectrumDataset, str, str]:
        from tof_sims_studio.qc import run_phi_raw_qc

        for reader_cls in get_readers():
            reader = reader_cls()
            if not reader.supports(path):
                continue
            if path.suffix.lower() == ".raw":
                qc = run_phi_raw_qc(path, sample_records=20_000)
                if (
                    qc.data_type == "unknown"
                    or not qc.header_ok
                    or not qc.record_alignment_ok
                ):
                    return (
                        SpectrumDataset(
                            metadata=_metadata_from_qc_summary(path, qc)
                        ),
                        "metadata_only",
                        (
                            "Unsupported or legacy RAW header; automated analysis "
                            "is disabled until a validated legacy importer is "
                            "available."
                        ),
                    )
            try:
                dataset = reader.read(path, progress_cb=self._read_progress(progress_cb, should_cancel))
            except ValueError as exc:
                if _is_streaming_cube_error(exc) and hasattr(reader, "read_header"):
                    metadata = DatasetMetadata.from_phi_raw(reader.read_header(path))
                    metadata.source_path = str(path)
                    dataset = SpectrumDataset(metadata=metadata)
                    notice = (
                        _DEPTH_PROFILE_METADATA_ONLY_MESSAGE
                        if metadata.is_depth_profile
                        else _SPECTRUM_METADATA_ONLY_MESSAGE
                    )
                    return dataset, "metadata_streamed", notice
                raise
            return dataset, "dense", ""
        raise ValueError(f"No reader for file: {path}")

    @staticmethod
    def _read_progress(
        progress_cb: ProgressCallback | None,
        should_cancel: CancelCheck | None,
    ) -> ProgressCallback | None:
        if progress_cb is None and should_cancel is None:
            return None

        def wrapped(fraction: float) -> None:
            if should_cancel is not None:
                raise_if_cancelled(should_cancel)
            if progress_cb is not None:
                progress_cb(fraction)

        return wrapped

    def _stream_total_spectrum(
        self, path: Path, should_cancel: CancelCheck | None
    ) -> object:
        """Stream a total spectrum; the load transaction records failure notices."""
        from tof_sims_studio.pipeline.peak_annotation import (
            build_total_spectrum_summary,
        )

        summary = build_total_spectrum_summary(path, should_cancel=should_cancel)
        intensity = getattr(summary, "intensity", None)
        if intensity is None or intensity.size == 0 or float(intensity.max()) <= 0:
            raise ValueError("No nonzero total spectrum was produced")
        return summary

    # -- derived state ------------------------------------------------------

    def reserve_derived(self, operation: str) -> DerivedRequest:
        """Reserve before queueing so the latest submission owns publication.

        Call while holding ``lock`` when also capturing source dataset or
        calibration inputs. A failed/cancelled newer request never revives an
        older reservation; the last already-published payload is retained.
        """
        with self.lock:
            self._derived_sequence += 1
            token = self._derived_sequence
            self._derived_tokens[operation] = token
            return DerivedRequest(operation, self.generation, token)

    def derived_is_current(self, request: DerivedRequest) -> bool:
        with self.lock:
            return (
                request.generation == self.generation
                and self._derived_tokens.get(request.operation) == request.token
            )

    def invalidate_derived(self) -> None:
        """Clear scientific results and invalidate jobs on load/calibration changes.

        The dataset and its original streamed spectrum remain available. The
        generation also tells clients to discard pending requests for old axes.
        """
        with self.lock:
            self.generation += 1
            self._derived_tokens.clear()
            self.annotation = None
            self.depth_summary = None
            self.depth_window_curves = None
            self.volume_payload = None
            self.report = None
            self.peak_edit_session = None
            self.calibration_baseline_peak_edit_session = None

    def invalidate_peak_derivations(self) -> None:
        """Retire jobs and products based on previous peak assignments/windows."""
        with self.lock:
            self._derived_tokens.clear()
            self.depth_window_curves = None
            self.volume_payload = None
            self.report = None

    def clear(self) -> None:
        with self.lock:
            self._open_token += 1
            self.invalidate_derived()
            self.dataset = None
            self.streamed_summary = None
            self._load_mode = None
            self._load_notice = ""
            self.analysis_supported = True
            self.manual_calibration_active = False
            self.calibration_baseline_annotation = None
            self.calibration_source_summary = None
            self.calibration_history = []

    def set_annotation(self, annotation: object) -> None:
        with self.lock:
            self.annotation = annotation

    def set_volume(self, payload: dict) -> None:
        with self.lock:
            self.volume_payload = payload

    # -- depth profile --------------------------------------------------------

    def set_depth_summary(self, summary: object) -> None:
        with self.lock:
            self.depth_summary = summary

    def depth_curve(
        self,
        mass: float,
        lo: float | None = None,
        hi: float | None = None,
        *,
        mass_bounds: tuple[float, float] | None = None,
    ) -> dict[str, object] | None:
        """Window-integrated per-cycle curve from a cached depth summary.

        This legacy endpoint retains edge-overlap selection on the summary's
        coarse grid. Current Web and Qt windows use separate exact-event
        passes. Interface candidates here are on the cycle axis, never nm.
        """
        import numpy as np

        from tof_sims_studio.core.analysis.depth_axis import detect_interfaces

        with self.lock:
            summary = self.depth_summary
        if summary is None:
            return None
        mass_axis = np.asarray(summary.mass_axis, dtype=float)
        spectra = np.asarray(summary.spectra_by_cycle, dtype=float)
        if mass_axis.size < 1 or spectra.shape[1] != mass_axis.size:
            return None
        if lo is not None and hi is not None and hi > lo:
            center, half = (lo + hi) / 2.0, (hi - lo) / 2.0
        else:
            center, half = float(mass), 0.4
        if mass_axis.size >= 2:
            half_step = float(np.median(np.abs(np.diff(mass_axis)))) / 2.0
        else:
            half_step = 0.0
        source_lo, source_hi = mass_bounds or (center - half, center + half)
        window = (mass_axis + half_step >= source_lo) & (
            mass_axis - half_step <= source_hi
        )
        curve = spectra[:, window].sum(axis=1) + 1.0
        detection = detect_interfaces(curve)
        interfaces = [
            {"cycle": int(cycle), "axis_value": float(depth), "axis_unit": "cycle"}
            for cycle, depth in zip(detection.cycle_indices, detection.depth_values)
        ]
        return {
            "mass": center,
            "window": [center - half, center + half],
            "source_window": [source_lo, source_hi],
            "integration_method": "coarse_histogram_bins",
            "cycles": list(range(int(curve.size))),
            "intensity": [float(v) for v in curve],
            "sputter_interval_s": float(
                getattr(summary, "sputter_interval_s", 0.0) or 0.0
            ),
            "interfaces": interfaces,
        }

    def dataset_info(self) -> DatasetInfo | None:
        with self.lock:
            if self.dataset is None:
                return None
            load_mode = self._load_mode or ("dense" if self.dataset.spectra_cube is not None else (
                "metadata_streamed" if self.streamed_summary is not None else "metadata_only"
            ))
            return self._info_for(self.dataset, load_mode, self._load_notice)

    def _info_for(
        self,
        dataset: SpectrumDataset,
        load_mode: str,
        notice: str,
        *,
        generation: int | None = None,
        analysis_supported: bool | None = None,
    ) -> DatasetInfo:
        metadata = dataset.metadata
        source_path = metadata.source_path or ""
        h, w = metadata.image_shape
        lo, hi = metadata.mass_range_amu
        return DatasetInfo(
            source_path=source_path,
            name=Path(source_path).name if source_path else "",
            instrument=metadata.instrument,
            polarity=metadata.polarity,
            image_shape=[int(h), int(w)],
            mass_range_amu=[float(lo), float(hi)],
            n_cycles=int(metadata.n_cycles),
            is_depth_profile=bool(metadata.is_depth_profile),
            load_mode=load_mode,
            notice=notice,
            pixel_size_um=float(metadata.pixel_size_um),
            generation=self.generation if generation is None else generation,
            session_id=self.session_id,
            analysis_supported=(
                self.analysis_supported if analysis_supported is None else analysis_supported
            ),
            raw_analysis_supported=(
                (self.analysis_supported if analysis_supported is None else analysis_supported)
                and Path(source_path).suffix.lower() == ".raw"
            ),
            raw_image_supported=(
                (self.analysis_supported if analysis_supported is None else analysis_supported)
                and Path(source_path).suffix.lower() == ".raw"
                and dataset.raw_event_compatible
            ),
        )

    # -- spectrum -----------------------------------------------------------

    def spectrum(
        self,
        x0: float | None = None,
        x1: float | None = None,
        max_points: int = 4000,
    ) -> dict[str, object] | None:
        """Return the display spectrum, decimated for canvas transport.

        Source priority mirrors the Qt workbench: the calibrated annotation
        axis (once analysis has run), then the dense total across all cycles, then the
        streamed summary for metadata-only loads.
        """
        mass, intensity = self._spectrum_source()
        if mass is None or intensity is None or mass.size == 0:
            return None
        mass = np.asarray(mass, dtype=float)
        intensity = np.asarray(intensity, dtype=float)
        total_counts = float(intensity.sum())

        if x0 is None and x1 is None:
            lo, hi = float(mass[0]), float(mass[-1])
        else:
            lo = float(x0) if x0 is not None else float(mass[0])
            hi = float(x1) if x1 is not None else float(mass[-1])
        mask = (mass >= lo) & (mass <= hi)
        mass, intensity = mass[mask], intensity[mask]
        if mass.size == 0:
            return {
                "mass": [],
                "intensity": [],
                "full_range": [lo, hi],
                "decimated": False,
                "total_counts": total_counts,
                "window_counts": 0.0,
            }

        window_counts = float(intensity.sum())
        decimated = False
        if max_points > 0 and mass.size > max_points:
            mass, intensity = _minmax_decimate(mass, intensity, max_points)
            decimated = True
        return {
            "mass": [float(v) for v in mass],
            "intensity": [float(v) for v in intensity],
            "full_range": [float(mass[0]), float(mass[-1])],
            "decimated": decimated,
            "total_counts": total_counts,
            "window_counts": window_counts,
        }

    def _spectrum_source(self) -> tuple[np.ndarray | None, np.ndarray | None]:
        with self.lock:
            annotation = self.annotation
            dataset = self.dataset
            summary = self.streamed_summary
        if annotation is not None and getattr(annotation, "mass_axis", None) is not None:
            return annotation.mass_axis, annotation.intensity
        if dataset is not None and dataset.spectra_cube is not None and dataset.mass_axis is not None:
            # The Web spectrum has no cycle selector: its source total must
            # include every cycle even before annotation completes.
            total = dataset.spectra_cube.sum(axis=(0, 1, 2))
            return dataset.mass_axis, total
        if summary is not None:
            return summary.mass_axis, summary.intensity
        return None, None


def _minmax_decimate(
    mass: np.ndarray, intensity: np.ndarray, max_points: int
) -> tuple[np.ndarray, np.ndarray]:
    """Peak-preserving decimation: min/max pair per uniform block.

    Splits into at most ``max_points`` blocks (partial final block included),
    so the output never exceeds ``2 * max_points`` points and no block's
    extreme values can be dropped.
    """
    block = int(np.ceil(mass.size / max_points))
    parts_m = np.array_split(mass, int(np.ceil(mass.size / block)))
    parts_v = np.array_split(intensity, int(np.ceil(mass.size / block)))
    mass_out: list[np.ndarray] = []
    value_out: list[np.ndarray] = []
    for m_part, v_part in zip(parts_m, parts_v):
        if m_part.size == 0:
            continue
        min_idx = int(np.argmin(v_part))
        max_idx = int(np.argmax(v_part))
        first, second = (min_idx, max_idx) if min_idx <= max_idx else (max_idx, min_idx)
        mass_out.append(m_part[[first, second]])
        value_out.append(v_part[[first, second]])
    return np.concatenate(mass_out), np.concatenate(value_out)


def _is_streaming_cube_error(exc: ValueError) -> bool:
    message = str(exc)
    return (
        "use the streaming depth profile analysis pipeline instead" in message
        or "use the streaming total-spectrum pipeline instead" in message
    )


def _metadata_from_qc_summary(path: Path, qc) -> DatasetMetadata:
    metadata = qc.metadata
    image_shape = metadata.get("image_shape") or [0, 0]
    mass_range = metadata.get("mass_range_amu") or [0.0, 0.0]
    return DatasetMetadata(
        source_path=str(path),
        instrument=str(metadata.get("instrument") or "unknown"),
        polarity=str(metadata.get("polarity") or "Unknown"),
        pixel_size_um=0.0,
        image_shape=(int(image_shape[0]), int(image_shape[1])),
        mass_range_amu=(float(mass_range[0]), float(mass_range[1])),
        n_cycles=int(metadata.get("n_cycles") or 1),
        is_depth_profile=bool(metadata.get("is_depth_profile")),
        raw_metadata=dict(metadata.get("raw_header") or {}),
        calibration=None,
        ion_species=str(metadata.get("ion_species") or ""),
    )
