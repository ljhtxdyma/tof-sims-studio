from dataclasses import dataclass, replace

from tof_sims_studio._compat import StrEnum


class ModuleStatus(StrEnum):
    CANDIDATE = "candidate"
    TESTED = "tested"
    VERIFIED = "verified"
    ADOPTED = "adopted"
    FAILED = "failed"
    UNCERTAIN = "uncertain"
    DISABLED_BY_DEFAULT = "disabled_by_default"


@dataclass(frozen=True)
class CandidateModule:
    name: str
    path: str
    status: ModuleStatus
    notes: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.status, ModuleStatus):
            raise TypeError("status must be a ModuleStatus")

    @property
    def can_be_used_by_new_pipeline(self) -> bool:
        return self.status in {ModuleStatus.VERIFIED, ModuleStatus.ADOPTED}

    def with_status(self, status: ModuleStatus, *, notes: str | None = None) -> "CandidateModule":
        return replace(self, status=status, notes=self.notes if notes is None else notes)


def default_candidate_modules() -> list[CandidateModule]:
    return [
        CandidateModule(
            name="event_parser",
            path="tof_sims_studio/core/event_parser.py",
            status=ModuleStatus.VERIFIED,
            notes=(
                "Verified by event-parser, PHI RAW reader, QC, forensic, and "
                "auto-analysis regression tests."
            ),
        ),
        CandidateModule(
            name="spectrum_builder",
            path="tof_sims_studio/core/spectrum_builder.py",
            status=ModuleStatus.VERIFIED,
            notes=(
                "Verified by count-conservation, reader, auto-analysis, and "
                "TOF-DR ASC comparison tests."
            ),
        ),
        CandidateModule(
            name="raw_writer",
            path="tof_sims_studio/core/preprocessing/raw_writer.py",
            status=ModuleStatus.CANDIDATE,
            notes=(
                "Experimental crop-writer API; exposed only as an explicit GUI "
                "ROI Crop / RAW Cropper export with audit warnings until broader "
                "TOF-DR compatibility evidence is available."
            ),
        ),
    ]


def candidate_modules_by_name(
    modules: list[CandidateModule] | None = None,
) -> dict[str, CandidateModule]:
    resolved = default_candidate_modules() if modules is None else modules
    return {module.name: module for module in resolved}


def require_modules_approved_for_new_pipeline(
    module_names: list[str] | tuple[str, ...],
    *,
    modules: list[CandidateModule] | None = None,
) -> list[CandidateModule]:
    available = candidate_modules_by_name(modules=modules)
    selected = []
    for name in module_names:
        if name not in available:
            raise ValueError(f"Module {name!r} is missing from candidate registry.")
        module = available[name]
        if not module.can_be_used_by_new_pipeline:
            raise ValueError(
                f"Module {module.name!r} has status {module.status!r} and cannot be "
                "used by the new pipeline."
            )
        selected.append(module)

    return selected
