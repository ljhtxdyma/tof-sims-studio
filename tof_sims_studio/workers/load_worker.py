"""Background worker for loading TOF-SIMS data files."""
from __future__ import annotations

from pathlib import Path
from qtpy.QtCore import QThread, Signal

from tof_sims_studio.core.cancellation import AnalysisCancelled, raise_if_cancelled
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.io.registry import get_readers
from tof_sims_studio.qc import run_phi_raw_qc


DEPTH_PROFILE_METADATA_ONLY_MESSAGE = (
    "Depth profile metadata loaded; full in-memory cube was skipped. "
    "Use Analyze for the streaming depth-profile pipeline."
)
SPECTRUM_METADATA_ONLY_MESSAGE = (
    "Spectrum metadata loaded; the dense in-memory cube was skipped. "
    "A total spectrum will be streamed instead."
)


class LoadWorker(QThread):
    """Thread worker for loading data files without blocking UI.

    Signals:
        result_ready: Emitted with SpectrumDataset when loading succeeds
        error_occurred: Emitted with error message string when loading fails
        progress_update: Emitted with (current, total, message) for progress
    """

    result_ready = Signal(object)
    metadata_ready = Signal(object, str)
    total_spectrum_ready = Signal(object, object)  # (mass_axis, intensity)
    total_spectrum_summary_ready = Signal(object)
    error_occurred = Signal(str)
    progress_update = Signal(int, int, str)

    def __init__(self, file_path: Path, n_mass_bins: int = 500, parent=None):
        super().__init__(parent)
        self._file_path = Path(file_path)
        self._n_mass_bins = n_mass_bins
        self._abort = False

    @property
    def file_path(self) -> Path:
        return self._file_path

    def abort(self) -> None:
        """Request cooperative cancellation."""
        self._abort = True

    def run(self) -> None:
        try:
            self.progress_update.emit(0, 100, f"Loading {self._file_path.name}...")

            readers = get_readers()
            for reader_cls in readers:
                if self._abort:
                    return
                reader = reader_cls()
                if reader.supports(self._file_path):
                    self.progress_update.emit(5, 100, "Reading header...")
                    if self._file_path.suffix.lower() == ".raw":
                        qc = run_phi_raw_qc(self._file_path, sample_records=20_000)
                        if (
                            qc.data_type == "unknown"
                            or not qc.header_ok
                            or not qc.record_alignment_ok
                        ):
                            dataset = SpectrumDataset(
                                metadata=_metadata_from_qc_summary(self._file_path, qc)
                            )
                            self.progress_update.emit(100, 100, "Metadata loaded")
                            self.metadata_ready.emit(
                                dataset,
                                (
                                    "Unsupported or legacy RAW header; automated analysis is "
                                    "disabled until a validated legacy importer is available."
                                ),
                            )
                            return

                    def on_progress(fraction: float) -> None:
                        # Returning early here only skipped the progress signal --
                        # the read itself ran to completion, so aborting a 500 MB
                        # file still blocked for the whole pass. Raising unwinds the
                        # streaming loop at the next chunk boundary.
                        raise_if_cancelled(lambda: self._abort)
                        pct = int(5 + 90 * fraction)
                        self.progress_update.emit(pct, 100, f"Reading... {pct}%")

                    try:
                        dataset = reader.read(
                            self._file_path,
                            n_mass_bins=self._n_mass_bins,
                            progress_cb=on_progress,
                        )
                    except ValueError as exc:
                        if _is_streaming_cube_error(exc) and hasattr(
                            reader, "read_header"
                        ):
                            metadata = DatasetMetadata.from_phi_raw(
                                reader.read_header(self._file_path)
                            )
                            metadata.source_path = str(self._file_path)
                            dataset = SpectrumDataset(metadata=metadata)
                            self.progress_update.emit(100, 100, "Metadata loaded")
                            self.metadata_ready.emit(
                                dataset,
                                (
                                    DEPTH_PROFILE_METADATA_ONLY_MESSAGE
                                    if metadata.is_depth_profile
                                    else SPECTRUM_METADATA_ONLY_MESSAGE
                                ),
                            )
                            # The full cube is too large to hold in memory, but a
                            # 1D total spectrum can still be streamed cheaply so the
                            # GUI shows a real mass spectrum instead of a blank panel.
                            self._emit_streaming_total_spectrum()
                            return
                        raise
                    if self._abort:
                        return
                    self.progress_update.emit(100, 100, "Done")
                    self.result_ready.emit(dataset)
                    return

            self.error_occurred.emit(f"No reader for file: {self._file_path}")

        except AnalysisCancelled:
            # Cooperative abort: the user asked to stop, so emit nothing.
            return
        except Exception as e:
            if not self._abort:
                self.error_occurred.emit(str(e))

    def _emit_streaming_total_spectrum(self) -> None:
        """Stream a 1D total spectrum for depth-profile / oversized RAW files.

        Metadata remains available if the stream fails, but the failure must be
        surfaced so the UI can finish its progress state and publish partial-load
        evidence. Cooperative cancellation deliberately emits no failure.
        """
        if self._abort or self.isInterruptionRequested():
            return
        try:
            from tof_sims_studio.pipeline.peak_annotation import (
                build_total_spectrum_summary,
            )

            self.progress_update.emit(10, 100, "Streaming total spectrum...")
            summary = build_total_spectrum_summary(
                self._file_path,
                should_cancel=lambda: self._abort or self.isInterruptionRequested(),
            )
            raise_if_cancelled(lambda: self._abort or self.isInterruptionRequested())
            intensity = summary.intensity
            if intensity is None or intensity.size == 0 or float(intensity.max()) <= 0:
                raise ValueError("The streamed total spectrum contains no positive signal.")
        except AnalysisCancelled:
            return
        except Exception as exc:
            if not self._abort and not self.isInterruptionRequested():
                self.error_occurred.emit(f"Total spectrum streaming failed: {exc}")
            return
        if self._abort or self.isInterruptionRequested():
            return
        self.progress_update.emit(100, 100, "Total spectrum ready")
        self.total_spectrum_ready.emit(summary.mass_axis, intensity)
        self.total_spectrum_summary_ready.emit(summary)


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
