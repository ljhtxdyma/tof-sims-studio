import pytest

from tof_sims_studio.core.operation_record import OperationRecord


def test_operation_record_normalizes_and_serializes_evidence():
    record = OperationRecord.create(
        operation_key="mass_calibration",
        title="Mass Calibration",
        status="SUCCESS",
        summary="Calibration applied",
        parameters={"Model": "linear_sqrt_mass"},
        results={"RMS residual (ppm)": 4.2},
        evidence_columns=("Formula", "Observed m/z"),
        evidence_rows=(("Si", 27.98),),
    )

    assert record.status == "success"
    assert record.to_dict()["evidence_rows"] == [["Si", 27.98]]


def test_operation_record_rejects_malformed_evidence():
    with pytest.raises(ValueError, match="evidence row"):
        OperationRecord.create(
            operation_key="bad",
            title="Bad",
            status="error",
            summary="Bad",
            evidence_columns=("A", "B"),
            evidence_rows=((1,),),
        )
