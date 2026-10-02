import json
from pathlib import Path

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.io.raw_test_info import (
    read_phi_raw_test_info,
    write_raw_test_info_artifacts,
)


def _write_raw_with_header(path: Path, header_text: str) -> Path:
    header = header_text.encode("ascii")
    path.write_bytes(header + b"\x00" * (HEADER_SIZE - len(header)))
    return path


def test_raw_test_info_preserves_sections_and_duplicate_keys(tmp_path):
    raw_path = _write_raw_with_header(
        tmp_path / "sectioned.raw",
        "\n".join(
            [
                "AcquisitionType: Phased Profile",
                "AcqFilename: D:\\data\\sample.raw",
                "[Acq Base]",
                "Acquire Type=Phased Profile",
                "Cycles=60",
                "[GCIB]",
                "Beam Energy (V)=10000.0",
                "Cluster Size (atom)=2000",
                "[Gas Gun]",
                "Beam Energy (V)=3000.0",
                "Target Pressure (mPa)=15.00",
            ]
        ),
    )

    info = read_phi_raw_test_info(raw_path)
    section_map = {
        section["name"]: {field["key"]: field["value"] for field in section["fields"]}
        for section in info["sections"]
    }

    assert info["format"] == "phi_raw_test_info_v1"
    assert section_map["__preamble__"]["AcquisitionType"] == "Phased Profile"
    assert section_map["GCIB"]["Beam Energy (V)"] == "10000.0"
    assert section_map["Gas Gun"]["Beam Energy (V)"] == "3000.0"
    assert info["fields_by_key"]["Beam Energy (V)"] == [
        {"section": "GCIB", "value": "10000.0", "line_number": 7},
        {"section": "Gas Gun", "value": "3000.0", "line_number": 10},
    ]
    assert info["summary"]["acquisition_type"] == "Phased Profile"
    assert info["summary"]["cycle_setting"] == "60"


def test_write_raw_test_info_artifacts_creates_json_and_text(tmp_path):
    raw_path = _write_raw_with_header(
        tmp_path / "gcib.raw",
        "\n".join(
            [
                "AcquisitionType: Phased Profile",
                "NoSputCycles: 53",
                "[GCIB]",
                "Beam Energy (V)=10000.0",
                "Cluster Size (atom)=2000",
            ]
        ),
    )

    artifacts = write_raw_test_info_artifacts(tmp_path / "package", raw_path)

    assert artifacts == {
        "raw_test_info_json": "metadata/raw_test_info.json",
        "raw_test_info_txt": "metadata/raw_test_info.txt",
    }
    info = json.loads((tmp_path / "package/metadata/raw_test_info.json").read_text())
    text = (tmp_path / "package/metadata/raw_test_info.txt").read_text()
    assert info["sections"][1]["name"] == "GCIB"
    assert "Beam Energy (V)=10000.0" in text
    assert "NoSputCycles: 53" in text


def test_raw_test_info_summary_prefers_non_empty_values(tmp_path):
    raw_path = _write_raw_with_header(
        tmp_path / "empty_then_value.raw",
        "\n".join(
            [
                "Acquisition Filename=",
                "AcqFilename: D:\\data\\real.raw",
                "SystemEx=",
                "InstrumentModel: nanoTOF3+",
            ]
        ),
    )

    info = read_phi_raw_test_info(raw_path)

    assert info["summary"]["acquisition_filename"] == "D:\\data\\real.raw"
    assert info["summary"]["instrument"] == "nanoTOF3+"
