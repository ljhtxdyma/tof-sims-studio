"""Shared application identity helpers for Qt entry points."""
from __future__ import annotations

from pathlib import Path


def application_icon_path() -> Path:
    """Return the packaged TOF-SIMS Studio application icon path."""
    return Path(__file__).resolve().parents[1] / "resources" / "icons" / "tof_sims_studio.ico"


def application_icon():
    """Build the Qt application/window icon without importing heavy UI modules."""
    from qtpy.QtGui import QIcon

    path = application_icon_path()
    return QIcon(str(path)) if path.exists() else QIcon()
