"""Exercise current enums with and without the Python 3.11 enum API."""
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("without_stdlib_strenum", [False, True], ids=["native", "python310_api"])
def test_string_enum_contract_survives_missing_stdlib_strenum(without_stdlib_strenum):
    # Isolate the stdlib API removal from pytest and other concurrently collected
    # modules. This is an API-surface regression test, not a Python 3.10 runtime.
    program = r'''
import dataclasses, enum, json, pickle, sys
original = getattr(enum, "StrEnum", None)
if sys.argv[1] == "True" and original is not None:
    del enum.StrEnum
from tof_sims_studio._compat import StrEnum
from tof_sims_studio.validation.module_gate import ModuleStatus, CandidateModule
from tof_sims_studio.results.models import PackageStatus, ResultPackage
from pydantic import TypeAdapter
from pathlib import Path

if sys.argv[1] == "False" and original is not None:
    assert StrEnum is original
for cls in (ModuleStatus, PackageStatus):
    for member in cls:
        assert isinstance(member, str)
        assert str(member) == member.value
        assert f"{member}" == member.value
        assert format(member, ">25") == format(member.value, ">25")
        assert member == member.value and hash(member) == hash(member.value)
        assert {member: 1}[member.value] == 1
        assert json.loads(json.dumps({"status": member})) == {"status": member.value}
        assert pickle.loads(pickle.dumps(member)) is member
        assert cls(member.value) is member
    adapter = TypeAdapter(cls)
    assert adapter.json_schema()["type"] == "string"
    assert adapter.json_schema()["enum"] == [member.value for member in cls]
    assert adapter.validate_json(adapter.dump_json(next(iter(cls)))) is next(iter(cls))
candidate = CandidateModule("test", "test.py", ModuleStatus.VERIFIED)
assert candidate.can_be_used_by_new_pipeline
assert candidate.with_status(ModuleStatus.CANDIDATE).status is ModuleStatus.CANDIDATE
package = ResultPackage.create(root=Path("not-written"), project_name="example", input_files=[],
                               data_type="surface", pipeline_version="test")
assert package.manifest_dict(PackageStatus.COMPLETED)["status"] == "completed"
class Example(StrEnum):
    AUTOMATIC = enum.auto()
    ENCODED = (b"value", "utf-8")
assert Example.AUTOMATIC.value == "automatic"
assert str(Example.ENCODED) == "value"
for invalid in (1, (b"value", 12), (b"value", "utf-8", 12), ("a", "b", "c", "d")):
    try:
        StrEnum("Bad", {"VALUE": invalid})
    except TypeError:
        pass
    else:
        raise AssertionError(f"Non-string enum input was accepted: {invalid!r}")
print("String enums, JSON, Pydantic, pickle, format and package manifests passed")
'''
    result = subprocess.run(
        [sys.executable, "-c", program, str(without_stdlib_strenum)],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "package manifests passed" in result.stdout
