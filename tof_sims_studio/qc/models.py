"""Quick QC data models."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class QCSummary:
    """Summary payload for PHI RAW quick QC."""

    file_path: str
    file_size_bytes: int
    data_type: str
    header_ok: bool
    record_alignment_ok: bool
    sampled_records: int
    valid_event_fraction: float
    metadata: dict[str, Any]
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "file_size_bytes": self.file_size_bytes,
            "data_type": self.data_type,
            "checks": {
                "header_ok": self.header_ok,
                "record_alignment_ok": self.record_alignment_ok,
                "sampled_records": self.sampled_records,
                "valid_event_fraction": self.valid_event_fraction,
            },
            "metadata": copy.deepcopy(self.metadata),
            "warnings": list(self.warnings),
        }
