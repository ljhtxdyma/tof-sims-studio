import pytest

from tof_sims_studio.validation import (
    CandidateModule,
    ModuleStatus,
    candidate_modules_by_name,
    default_candidate_modules,
    require_modules_approved_for_new_pipeline,
)


def test_candidate_module_requires_verified_before_adoption():
    module = CandidateModule(
        name="event_parser",
        path="tof_sims_studio/core/event_parser.py",
        status=ModuleStatus.CANDIDATE,
    )

    assert module.can_be_used_by_new_pipeline is False

    verified = module.with_status(ModuleStatus.VERIFIED)
    assert verified.can_be_used_by_new_pipeline is True


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (ModuleStatus.CANDIDATE, False),
        (ModuleStatus.TESTED, False),
        (ModuleStatus.VERIFIED, True),
        (ModuleStatus.ADOPTED, True),
        (ModuleStatus.FAILED, False),
        (ModuleStatus.UNCERTAIN, False),
        (ModuleStatus.DISABLED_BY_DEFAULT, False),
    ],
)
def test_candidate_module_allows_only_verified_or_adopted(status, expected):
    module = CandidateModule(
        name="event_parser",
        path="tof_sims_studio/core/event_parser.py",
        status=status,
    )

    assert module.can_be_used_by_new_pipeline is expected


def test_candidate_module_with_status_returns_new_object_and_preserves_original():
    module = CandidateModule(
        name="event_parser",
        path="tof_sims_studio/core/event_parser.py",
        status=ModuleStatus.CANDIDATE,
        notes="needs validation",
    )

    tested = module.with_status(ModuleStatus.TESTED)
    verified = module.with_status(ModuleStatus.VERIFIED, notes="comparison tests passed")

    assert tested is not module
    assert tested.status is ModuleStatus.TESTED
    assert tested.notes == "needs validation"
    assert verified is not module
    assert verified.status is ModuleStatus.VERIFIED
    assert verified.notes == "comparison tests passed"
    assert module.status is ModuleStatus.CANDIDATE
    assert module.notes == "needs validation"


def test_default_candidate_modules_include_existing_ai_modules():
    modules = default_candidate_modules()
    names = {module.name for module in modules}

    assert "event_parser" in names
    assert "spectrum_builder" in names
    assert "raw_writer" in names


def test_candidate_modules_by_name_and_approval_state():
    modules = candidate_modules_by_name()

    assert modules["event_parser"].status is ModuleStatus.VERIFIED
    assert modules["spectrum_builder"].status is ModuleStatus.VERIFIED
    assert modules["raw_writer"].status is ModuleStatus.CANDIDATE


def test_default_candidate_modules_returns_fresh_instances():
    first = default_candidate_modules()
    second = default_candidate_modules()

    assert first is not second
    assert len(first) == len(second)
    assert all(left is not right for left, right in zip(first, second, strict=True))


def test_candidate_module_rejects_bare_string_status():
    with pytest.raises(TypeError, match="status must be a ModuleStatus"):
        CandidateModule(
            name="event_parser",
            path="tof_sims_studio/core/event_parser.py",
            status="verified",
        )


def test_candidate_module_with_status_rejects_bare_string_status():
    module = CandidateModule(
        name="event_parser",
        path="tof_sims_studio/core/event_parser.py",
        status=ModuleStatus.CANDIDATE,
    )

    with pytest.raises(TypeError, match="status must be a ModuleStatus"):
        module.with_status("adopted")


def test_require_modules_approved_for_new_pipeline_accepts_verified():
    modules = default_candidate_modules()
    approved = require_modules_approved_for_new_pipeline(
        ("event_parser", "spectrum_builder"), modules=modules
    )

    assert [module.name for module in approved] == [
        "event_parser",
        "spectrum_builder",
    ]


def test_require_modules_approved_for_new_pipeline_rejects_candidate_module():
    with pytest.raises(ValueError, match="raw_writer") as exc_info:
        require_modules_approved_for_new_pipeline(("raw_writer",))

    message = str(exc_info.value)
    assert "raw_writer" in message
    assert "status" in message.lower()


def test_require_modules_approved_for_new_pipeline_rejects_missing_module():
    with pytest.raises(ValueError, match="not_registered") as exc_info:
        require_modules_approved_for_new_pipeline(("not_registered",))

    assert "not_registered" in str(exc_info.value)
