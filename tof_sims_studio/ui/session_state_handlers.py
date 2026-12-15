"""Session-state and recent-files handlers (moved out of MainWindow).

Persistence is presentation/configuration only: window geometry, last file,
last view, sputter rate, dead time and the recent-files list. No scientific
state is stored or recomputed here.
"""
from __future__ import annotations

import os
from pathlib import Path

from qtpy.QtCore import QSettings
from qtpy.QtWidgets import QAction

from tof_sims_studio import APP_NAME


class SessionStateMixin:
    """Persist and restore lightweight session state.

    Mixed into ``MainWindow``; relies on ``self._persist_session_state``,
    ``self._settings``, ``self._controller``, ``self._view_stack``,
    ``self._depth_sputter_rate_nm_per_s``, ``self._dead_time_ns``,
    ``self._state_root_override``, ``self._recent_menu``,
    ``self._spectrum_view``, ``self._tr`` and ``self._open_data_path``.
    """

    def _save_session_state(self) -> None:
        """Persist lightweight session state for restore on next launch."""
        if not self._persist_session_state:
            return
        self._settings.setValue("geometry", self.saveGeometry())
        self._settings.setValue("window_state", self.saveState())
        dataset = self._controller.dataset
        if dataset is not None and dataset.metadata.source_path:
            current = dataset.metadata.source_path
            self._settings.setValue("last_file", current)
            self._record_recent_file(current)
        current_view = self._view_stack.currentIndex() if hasattr(self, "_view_stack") else 0
        self._settings.setValue("last_view", current_view)
        self._settings.setValue("sputter_rate_nm_per_s", self._depth_sputter_rate_nm_per_s)
        self._settings.setValue("dead_time_ns", self._dead_time_ns)
        self._refresh_recent_files()

    def _open_settings(self) -> QSettings:
        """Return the settings store, honouring a session-state override.

        ``state_root`` / ``TOF_SIMS_STUDIO_STATE_DIR`` previously redirected only
        the workspace directory while QSettings still wrote to the real user
        profile. Anything driving the window with an override -- tests, scripted
        captures -- therefore mutated the operator's own geometry, last file and
        recent list. Scoping the settings file to the override makes the switch
        isolate the whole session.
        """
        root = self._state_root_override
        if root is None:
            configured = os.environ.get("TOF_SIMS_STUDIO_STATE_DIR", "").strip()
            root = Path(configured).expanduser().resolve() if configured else None
        if root is None:
            return QSettings(APP_NAME, APP_NAME)
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError:
            return QSettings(APP_NAME, APP_NAME)
        return QSettings(str(root / "session.ini"), QSettings.IniFormat)

    def _record_recent_file(self, path_str: str) -> None:
        """Promote *path_str* to the head of the recent list (max 8, unique).

        Recording happened only on shutdown, so a file opened during a session
        never appeared in Recent Files until the application was closed -- and a
        crash lost it entirely. Recording at open time also keeps the no-data
        page's shortcuts consistent with what the operator just did.
        """
        if not self._persist_session_state or not path_str:
            return
        recent = self._settings.value("recent_files", []) or []
        recent = [str(path_str)] + [f for f in recent if f != path_str]
        self._settings.setValue("recent_files", recent[:8])
        self._refresh_recent_files()

    def _refresh_recent_files(self) -> None:
        """Rebuild the Recent Files submenu from QSettings."""
        if not hasattr(self, "_recent_menu"):
            return
        self._recent_menu.clear()
        recent = self._settings.value("recent_files", []) or []
        # The guided no-data page mirrors the same list as one-click shortcuts.
        # It is built after the menus, so tolerate an early refresh.
        spectrum_view = getattr(self, "_spectrum_view", None)
        if spectrum_view is not None:
            spectrum_view.set_recent_files(
                [str(entry) for entry in recent if Path(str(entry)).exists()]
            )
        if not recent:
            action = self._recent_menu.addAction(self._tr("No recent files"))
            action.setEnabled(False)
            return
        for path_str in recent:
            path = Path(path_str)
            label = path.name if path.exists() else f"{path.name} ({self._tr('missing')})"
            act = QAction(label, self)
            act.triggered.connect(lambda _checked=False, p=path_str: self._open_recent_file(p))
            self._recent_menu.addAction(act)

    def _open_recent_file(self, path_str: str) -> None:
        """Reopen a file from the Recent Files submenu."""
        self._open_data_path(Path(path_str))

    def _restore_session_state(self) -> None:
        """Restore window geometry and reopen the last file on launch."""
        if not self._persist_session_state:
            return
        geo = self._settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        ws = self._settings.value("window_state")
        if ws is not None:
            self.restoreState(ws)
        rate = self._settings.value("sputter_rate_nm_per_s", type=float)
        if rate is not None and rate > 0:
            self._depth_sputter_rate_nm_per_s = float(rate)
        dt = self._settings.value("dead_time_ns", type=float)
        if dt is not None and dt > 0:
            self._dead_time_ns = float(dt)
