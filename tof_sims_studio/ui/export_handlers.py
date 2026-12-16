"""Export handlers for images, spectra and spectrum figures (moved out of
MainWindow). Atomic CSV + provenance sidecar publication and audit records
stay exactly as before; rendering and files remain outside the mixin.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from copy import deepcopy
from pathlib import Path

import numpy as np
from qtpy.QtWidgets import QFileDialog

from tof_sims_studio.core.operation_record import OperationRecord


class ExportHandlersMixin:
    """Mixin for ``MainWindow``; relies on its widget and controller state."""

    def _export_image(self) -> None:
        started = time.monotonic()
        current_view = self._current_view_key()
        if current_view == "spectrum":
            figure = self._spectrum_panel.figure if self._spectrum_panel.ax.lines else None
        elif current_view == "profiles":
            figure = (
                self._depth_panel.figure
                if self._depth_panel is not None and self._depth_panel.ax.lines
                else None
            )
        else:
            figure = None
        if figure is None and current_view not in {"images", "volume"}:
            self._status_bar.showMessage(
                self._tr("Current view has no exportable image.")
            )
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            self._tr("Export Image"),
            "",
            self._tr("PNG (*.png);;TIFF (*.tiff);;All Files (*)"),
        )
        if path:
            from qtpy.QtWidgets import QApplication
            QApplication.processEvents()
            try:
                if figure is not None:
                    figure.savefig(path, dpi=180, bbox_inches="tight")
                else:
                    self._ensure_napari_canvas().screenshot(path)
                message = f"{self._tr('Exported image')}: {path}"
                self._properties_panel.log(message)
                self._status_bar.showMessage(message)
                target = Path(path)
                self._publish_operation(
                    OperationRecord.create(
                        operation_key="export_image",
                        title="Export Image",
                        status="success",
                        summary="The current scientific view was exported successfully.",
                        dataset=self._active_dataset_label(),
                        parameters={
                            "Source view": current_view,
                            "Renderer": "Matplotlib" if figure is not None else "Image viewer",
                            "DPI": 180 if figure is not None else "Viewer native",
                        },
                        results={
                            "Output file": str(target),
                            "File size (bytes)": target.stat().st_size,
                        },
                        provenance={
                            "Input mass calibration": (
                                str(self._last_calibration_report.get("title"))
                                if self._last_calibration_report
                                else "Vendor RAW header"
                            ),
                        },
                        duration_ms=(time.monotonic() - started) * 1000.0,
                    )
                )
            except Exception as e:
                message = f"{self._tr('Export failed')}: {e}"
                self._properties_panel.log(message)
                self._status_bar.showMessage(message)
                self._publish_operation(
                    OperationRecord.create(
                        operation_key="export_image",
                        title="Export Image",
                        status="error",
                        summary="Image export failed; no successful output was recorded.",
                        dataset=self._active_dataset_label(),
                        parameters={"Source view": current_view, "Requested file": path},
                        results={"Error": str(e)},
                        duration_ms=(time.monotonic() - started) * 1000.0,
                    )
                )

    def _export_spectrum(self) -> None:
        if self._spec_mass_axis is None or self._spec_intensity is None:
            self._status_bar.showMessage(self._tr("No spectrum is available to export."))
            return
        # The save dialog pumps events: capture a matching data/calibration/source
        # revision before it opens, rather than consulting a later current dataset.
        mass_axis = np.asarray(self._spec_mass_axis, dtype=float).copy()
        intensity = np.asarray(self._spec_intensity, dtype=float).copy()
        calibration = deepcopy(self._last_calibration_report)
        dataset = self.controller.dataset
        source_grid_metadata = deepcopy(dataset.metadata.raw_metadata) if dataset is not None else {}
        origin = self._enrich_operation_record(OperationRecord.create(
            operation_key="export_spectrum", title="Export Spectrum", status="info",
            summary="Preparing spectrum export.", dataset=self._active_dataset_label(),
        ))
        source_fields = ("dataset", "dataset_source", "dataset_id",
                         "input_revision_id", "output_revision_id")
        source_context = {key: getattr(origin, key) for key in source_fields}
        source_path = Path(source_context["dataset_source"]) if source_context["dataset_source"] else None
        protected_sources = [source_path] if source_path is not None else []
        if source_path is not None and source_path.suffix.lower() == ".imzml":
            # The reader's companion-file contract is the same-name .ibd file.
            protected_sources.append(source_path.with_suffix(".ibd"))
        protected_identities: set[tuple[int, int]] = set()
        source_identity_error: OSError | None = None
        for source in protected_sources:
            try:
                info = source.stat()
                protected_identities.add((info.st_dev, info.st_ino))
            except FileNotFoundError:
                pass
            except OSError as exc:
                source_identity_error = exc
        input_mass_axis = (str(calibration.get("title")) if calibration else
                           "Vendor RAW header" if source_path is not None
                           and source_path.suffix.lower() == ".raw" else "Original input mass axis")
        path, _ = QFileDialog.getSaveFileName(
            self, self._tr("Export Spectrum"), "", self._tr("CSV (*.csv);;All Files (*)")
        )
        if not path:
            return
        started = time.monotonic()
        from uuid import uuid4

        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(".csv")
        sidecar = target.with_suffix(target.suffix + ".provenance.json")
        token = uuid4().hex
        stages = {
            target: target.with_name(f".{target.name}.{token}.tmp"),
            sidecar: sidecar.with_name(f".{sidecar.name}.{token}.tmp"),
        }
        created_stages: list[Path] = []
        staged_identity: dict[Path, tuple[int, int]] = {}
        backups: dict[Path, Path] = {}
        published: list[Path] = []
        committed = False

        def validate_destination(destination: Path) -> None:
            import stat

            for candidate in (destination, *destination.parents):
                junction_check = getattr(candidate, "is_junction", None)
                is_junction = junction_check() if callable(junction_check) else False
                if junction_check is None:
                    try:
                        info = candidate.lstat()
                        # Python 3.10/3.11 expose the Windows reparse tag but
                        # do not yet provide Path.is_junction().
                        is_junction = getattr(info, "st_reparse_tag", 0) == getattr(
                            stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003,
                        )
                    except FileNotFoundError:
                        pass
                if candidate.is_symlink() or is_junction:
                    raise ValueError(self._tr("Export destination must not contain links: {path}").format(
                        path=candidate
                    ))
            if destination.exists() and not destination.is_file():
                raise ValueError(self._tr("Export destination must be a regular file: {path}").format(
                    path=destination
                ))
            for source in protected_sources:
                same_path = os.path.normcase(os.path.abspath(destination)) == os.path.normcase(
                    os.path.abspath(source)
                )
                # Fail closed if identity cannot be checked: a .csv hard link
                # can otherwise silently overwrite the original RAW/IBD asset.
                same_file = (destination.exists() and source.exists()
                             and destination.samefile(source))
                captured_file = False
                if destination.exists():
                    info = destination.stat()
                    captured_file = (info.st_dev, info.st_ino) in protected_identities
                if same_path or same_file or captured_file:
                    raise ValueError(self._tr("Export must not overwrite an input file: {path}").format(
                        path=destination
                    ))

        try:
            if source_identity_error is not None:
                raise source_identity_error
            for destination in stages:
                validate_destination(destination)
            if target.suffix.lower() != ".csv":
                raise ValueError(self._tr("Spectrum export requires a .csv filename: {path}").format(
                    path=target
                ))
            if mass_axis.size != intensity.size:
                raise ValueError("m/z and intensity arrays have different lengths")
            with stages[target].open("x", encoding="utf-8", newline="") as handle:
                created_stages.append(stages[target])
                handle.write("m_z,intensity_counts\n")
                for mass, value in zip(mass_axis, intensity, strict=True):
                    handle.write(f"{mass:.6f},{value:.6f}\n")
                handle.flush()
                os.fsync(handle.fileno())
            csv_size = stages[target].stat().st_size
            digest = hashlib.sha256()
            with stages[target].open("rb") as handle:
                for block in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(block)
            csv_hash = digest.hexdigest()
            record = OperationRecord.create(
                operation_key="export_spectrum", title="Export Spectrum", status="success",
                summary="The displayed spectrum and a machine-readable provenance sidecar were exported.",
                **source_context,
                parameters={"Mass column": "m_z", "Intensity column": "intensity_counts",
                            "Number format": "Six decimal places"},
                results={
                    "Output file": str(target), "Provenance sidecar": str(sidecar),
                    "Rows exported": int(mass_axis.size),
                    "Mass range": (f"{float(mass_axis.min()):.6f}-{float(mass_axis.max()):.6f} m/z"
                                   if mass_axis.size else "-"),
                    "File size (bytes)": csv_size, "CSV SHA256": csv_hash,
                },
                provenance={
                    "Source view": "Current displayed spectrum",
                    "Input mass calibration": input_mass_axis,
                },
                duration_ms=(time.monotonic() - started) * 1000.0,
            )
            payload = {
                "schema": "tof-sims-studio-spectrum-export-v1",
                "operation": record.to_dict(), "mass_calibration": calibration,
                "exported_csv": {"path": str(target), "sha256": csv_hash, "size_bytes": csv_size},
                "source_grid_origin": source_grid_metadata.get("imzml_coordinate_origin"),
                "source_grid_metadata": {
                    key: source_grid_metadata[key] for key in (
                        "imzml_coordinate_origin", "imzml_mode", "imzml_z_position",
                    ) if key in source_grid_metadata
                },
            }
            with stages[sidecar].open("x", encoding="utf-8", newline="\n") as handle:
                created_stages.append(stages[sidecar])
                json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            for destination, staged in stages.items():
                info = staged.stat()
                staged_identity[destination] = (info.st_dev, info.st_ino)
                validate_destination(destination)

            # Both new files are complete before touching the old pair. Retire old
            # names first so a failed publication cannot leave new counts beside an
            # old calibration file. Backups survive until commit or successful rollback.
            for destination in stages:
                validate_destination(destination)
                if destination.exists():
                    backup = destination.with_name(f".{destination.name}.{token}.bak")
                    if backup.exists() or backup.is_symlink():
                        raise FileExistsError(f"Recovery file already exists: {backup}")
                    destination.replace(backup)
                    backups[destination] = backup
            for destination, staged in stages.items():
                validate_destination(destination)
                staged.replace(destination)
                published.append(destination)
            committed = True
        except Exception as exc:
            recovery_errors = []
            # Remove only this transaction's published files, by returning them to
            # their owned stage names. Never restore old evidence beside new counts.
            for destination in reversed(published):
                try:
                    info = destination.stat(follow_symlinks=False)
                    if (info.st_dev, info.st_ino) != staged_identity[destination]:
                        raise OSError(f"Export destination changed during rollback: {destination}")
                    destination.replace(stages[destination])
                except OSError as rollback_error:
                    recovery_errors.append(str(rollback_error))
            if not recovery_errors:
                for destination, backup in list(backups.items()):
                    try:
                        if destination.exists() or destination.is_symlink():
                            raise FileExistsError(f"Cannot restore over changed output: {destination}")
                        backup.replace(destination)
                        backups.pop(destination)
                    except OSError as rollback_error:
                        recovery_errors.append(str(rollback_error))
                        break
            # Recovery reporting must still work if filesystem metadata queries
            # are failing. These paths are known backups not yet restored.
            retained = [str(backup) for backup in backups.values()]
            details = str(exc)
            if recovery_errors:
                details += "; " + "; ".join(recovery_errors)
            if retained:
                details += "\n" + self._tr("Recovery files retained: {paths}").format(
                    paths="; ".join(retained)
                )
            message = f"{self._tr('Export failed')}: {details}"
            self._properties_panel.log(message)
            self._status_bar.showMessage(message)
            self._publish_operation(
                OperationRecord.create(
                    operation_key="export_spectrum", title="Export Spectrum", status="error",
                    summary="Spectrum export failed; no successful output was recorded.",
                    **source_context,
                    parameters={"Requested file": str(target)},
                    results={"Error": str(exc), "Recovery files": retained,
                             "Recovery errors": recovery_errors, "Publication": "Not committed"},
                    duration_ms=(time.monotonic() - started) * 1000.0,
                ),
                source_context=source_context,
            )
            return
        finally:
            for staged in created_stages:
                try:
                    staged.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    logging.getLogger(__name__).warning(
                        "Spectrum export stage retained at %s: %s", staged, cleanup_error,
                    )
            if committed:
                for backup in backups.values():
                    try:
                        backup.unlink(missing_ok=True)
                    except OSError as cleanup_error:
                        logging.getLogger(__name__).warning(
                            "Previous spectrum export backup retained at %s: %s", backup, cleanup_error,
                        )
        self._publish_operation(record, source_context=source_context)
        message = f"{self._tr('Exported spectrum')}: {target}"
        self._properties_panel.log(message)
        self._status_bar.showMessage(message)

    def _export_spectrum_image(self) -> None:
        """Export the current spectrum plot (with peak annotations) as a PNG."""
        if self._spec_mass_axis is None or self._spec_intensity is None:
            self._status_bar.showMessage(self._tr("No spectrum is available to export."))
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            self._tr("Export Spectrum Image"),
            "",
            self._tr("PNG (*.png);;SVG (*.svg);;PDF (*.pdf);;All Files (*)"),
        )
        if not path:
            return
        target = Path(path)
        try:
            self._spectrum_panel.figure.savefig(
                str(target), dpi=300, bbox_inches="tight",
                facecolor=self._spectrum_panel.figure.get_facecolor(),
            )
        except Exception as exc:
            self._status_bar.showMessage(f"{self._tr('Export failed')}: {exc}")
            return
        self._status_bar.showMessage(
            self._tr("Exported image") + f": {target.name}"
        )
        self._publish_ui_record(
            operation_key="export_spectrum_image",
            title="Export Spectrum Image",
            status="success",
            summary=f"Saved the spectrum plot with annotations as {target.name}.",
            parameters={"Output file": str(target), "DPI": 300},
            results={
                "File size (bytes)": target.stat().st_size if target.exists() else 0,
            },
            provenance={"Source view": "Current displayed spectrum with annotations"},
        )
