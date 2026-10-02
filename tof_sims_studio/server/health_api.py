"""Small, Qt-free identity endpoint used by the local desktop launcher."""
from __future__ import annotations

import os
from pathlib import Path

import tof_sims_studio
from tof_sims_studio import __version__


def health_identity() -> dict:
    return {
        "application": "tof-sims-studio",
        "health_schema": 1,
        "version": __version__,
        "process_id": os.getpid(),
        "source_root": str(Path(tof_sims_studio.__file__).resolve().parent.parent),
    }


def install_health_route(app) -> None:
    @app.get("/api/health")
    def health() -> dict:
        return health_identity()
