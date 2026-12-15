"""Platform dashboard and plugin-health handlers (moved out of MainWindow).

Pure presentation and delegation: switches to the platform view, runs the
``PluginHealthWorker``, forwards its report to the dashboard and publishes an
auditable ``OperationRecord``. No analysis logic lives here.
"""
from __future__ import annotations

from tof_sims_studio.workers.auto_analysis_worker import PluginHealthWorker


class PlatformHandlersMixin:
    """Handlers for the Platform dashboard view and plugin-health probing.

    Mixed into ``MainWindow``; relies on ``self._show_main_view``,
    ``self._platform_dashboard``, ``self._plugin_health_worker``,
    ``self._status_bar``, ``self._tr``, ``self._publish_ui_record``,
    ``self._publish_failure``, ``self._properties_panel`` and
    ``self._on_window_worker_finished``.
    """

    def _plugin_health_dialog(self) -> None:
        """Open the Platform dashboard view (repurposed from the old modal dialog).

        Switches to the ``platform`` view and probes plugin runtimes if the
        dashboard's plugin table is still in its placeholder state. Re-probing
        on every menu open is avoided so an already-loaded report is preserved.
        """
        self._show_main_view("platform")
        if self._platform_dashboard.plugin_table_is_empty():
            self._run_plugin_health_probe()

    def _run_plugin_health_probe(self) -> None:
        """Spin up ``PluginHealthWorker`` and route the result into the dashboard.

        Reuses the worker unchanged. Bound to the dashboard's
        ``refresh_requested`` signal and to the Tools menu action.
        """
        if self._plugin_health_worker and self._plugin_health_worker.isRunning():
            self._status_bar.showMessage(self._tr("Checking..."))
            self._platform_dashboard.set_status_message(self._tr("Checking..."))
            return
        self._status_bar.showMessage(self._tr("Checking..."))
        self._platform_dashboard.set_status_message(self._tr("Checking..."))
        self._plugin_health_worker = PluginHealthWorker(self)
        self._plugin_health_worker.result_ready.connect(self._show_plugin_health_report)
        self._plugin_health_worker.error_occurred.connect(self._on_plugin_health_error)
        self._plugin_health_worker.finished.connect(self._on_window_worker_finished)
        self._plugin_health_worker.start()

    def _show_plugin_health_report(self, report) -> None:
        self._platform_dashboard.set_plugin_report(report)
        self._platform_dashboard.set_status_message(self._tr("Plugin health check complete"))
        self._status_bar.showMessage(self._tr("Plugin health check complete"))
        available, total = self._platform_dashboard.plugin_summary()
        missing = max(total - available, 0)
        evidence_rows = tuple(
            (
                str(entry.get("plugin_id", "")),
                str(entry.get("package_name", "") or ""),
                "yes" if entry.get("available") else "no",
                str(entry.get("version", "") or ""),
                str(entry.get("adapter", "") or ""),
                ", ".join(str(item) for item in entry.get("capabilities", []) or ()),
                str(entry.get("message", "") or ""),
            )
            for entry in list(report)
        )
        self._publish_ui_record(
            operation_key="plugin_health_check",
            title="Plugin Health Check",
            status="info" if missing else "success",
            summary=f"Checked {total} optional plugin runtime(s); {available} available.",
            parameters={"Refresh mode": "live environment probe"},
            results={
                "Available plugins": available,
                "Missing plugins": missing,
                "Total plugins": total,
                "Enabled by default": 0,
            },
            evidence_columns=(
                "Plugin",
                "Package",
                "Available",
                "Version",
                "Adapter",
                "Capabilities",
                "Message",
            ),
            evidence_rows=evidence_rows,
            notes=(
                "Optional plugins remain disabled by default until representative data validation.",
            ),
            provenance={"Source": "PluginHealthWorker", "Cache": "bypassed"},
        )

    def _on_plugin_health_error(self, message: str) -> None:
        self._properties_panel.log(f"{self._tr('Plugin health check failed')}: {message}")
        self._status_bar.showMessage(self._tr("Plugin health check failed"))
        self._platform_dashboard.set_status_message(self._tr("Plugin health check failed"))
        self._publish_failure(
            operation_key="plugin_health_check",
            title="Plugin Health Check",
            message=message,
            parameters={"Refresh mode": "live environment probe"},
        )
