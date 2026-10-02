"""Result package data models."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tof_sims_studio import APP_AUTHOR, APP_COPYRIGHT, __version__
from tof_sims_studio._compat import StrEnum


class PackageStatus(StrEnum):
    COMPLETED = "completed"
    COMPLETED_WITH_WARNINGS = "completed_with_warnings"
    FAILED = "failed"


@dataclass(frozen=True)
class Provenance:
    parser: str
    input_file_hash: str | None = None
    kernels: dict[str, str] = field(default_factory=dict)
    plugins: list[dict[str, str]] = field(default_factory=list)
    runtime: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ResultPackage:
    root: Path
    project_name: str
    input_files: list[Path]
    data_type: str
    pipeline_version: str
    created_at: str
    software_version: str = __version__
    software_author: str = APP_AUTHOR
    copyright: str = APP_COPYRIGHT
    report: str = "report.html"

    @classmethod
    def create(
        cls,
        *,
        root: Path,
        project_name: str,
        input_files: list[Path],
        data_type: str,
        pipeline_version: str,
        software_version: str | None = None,
    ) -> "ResultPackage":
        return cls(
            root=Path(root),
            project_name=project_name,
            input_files=[Path(p) for p in input_files],
            data_type=data_type,
            pipeline_version=pipeline_version,
            software_version=__version__ if software_version is None else software_version,
            created_at=datetime.now(timezone.utc).isoformat(),
        )

    def manifest_dict(self, status: PackageStatus) -> dict[str, Any]:
        return {
            "project_name": self.project_name,
            "created_at": self.created_at,
            "input_files": [str(path) for path in self.input_files],
            "data_type": self.data_type,
            "software_version": self.software_version,
            "software_author": self.software_author,
            "copyright": self.copyright,
            "pipeline_version": self.pipeline_version,
            "status": status.value,
            "report": self.report,
        }
