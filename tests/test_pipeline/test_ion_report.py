"""Targeted-ion report bundle: exact TXT counts, PPTX, zip and audit."""
from __future__ import annotations

import json
import struct
import zipfile
from pathlib import Path

import pytest

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.data_model import MassCalibration
from tof_sims_studio.pipeline.ion_report import build_ion_report, validate_ions


@pytest.fixture
def ions_raw(tmp_path):
    header = "\n".join([
        "AcquisitionType: Phased Profile", "NoFrames: 2", "NoSputCycles: 2",
        "FramesPerCycle: 1", "Acquire Type=Phased Profile", "Polarity=Positive",
        "Cycles=2", "Raster Resolution=4", "SystemEx=nanoTOF3+",
        "Start Mass (amu)=0.0", "End Mass (amu)=2000.0",
        "MassCalSlopeInUSecPerSqrtAMU=1.0", "MassCalInterceptInUSec=0.0",
        "Ion Species=Bi", "SputterInterval: 15",
    ]).encode("ascii")
    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    ticks = [int(calibration.mass_to_time_ticks(m)) for m in [51., 54.]]
    marker = b"Length_(s):15"
    marker += b" " * ((8 - len(marker) % 8) % 8)
    records = bytearray()
    for a, b in [(2, 3), (4, 6)]:
        for tick in [ticks[0]] * a + [ticks[1]] * b:
            records.extend(struct.pack("<II", (0x20 << 26) | tick, 0))
        records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
        records.extend(marker)
    path = tmp_path / "depth.raw"
    path.write_bytes(header.ljust(HEADER_SIZE, b"\x00") + records)
    return path


def _data_rows(txt_path: Path):
    lines = txt_path.read_text(encoding="utf-8-sig").splitlines()
    header = next(line for line in lines if not line.startswith("#"))
    rows = [line.split("\t") for line in lines[lines.index(header) + 1:]]
    return header.split("\t"), [[int(cell) for cell in row] for row in rows]


def test_bundle_contains_exact_counts_pptx_zip_and_audit(ions_raw, tmp_path):
    specs = [("signal", 50.75, 51.25), ("neighbor", 53.75, 54.25), ("empty", 60.0, 61.0)]
    result = build_ion_report(
        ions_raw, ions=specs, calibration=None, polarity="Positive",
        output_root=tmp_path / "reports")
    root = Path(result["package_root"])

    header, rows = _data_rows(root / "深度曲线数据.txt")
    assert header == ["cycle", "TIC", "signal", "neighbor", "empty"]
    assert rows == [[0, 5, 2, 3, 0], [1, 10, 4, 6, 0]]

    from pptx import Presentation

    prs = Presentation(result["pptx_path"])
    assert len(prs.slides) == 1 + 2          # depth page + two 3D pages (3 ions)

    zip_path = Path(result["zip_path"])
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
    assert "深度曲线数据.txt" in names
    assert "深度曲线.png" in names
    assert "3D图/3D_signal.png" in names
    assert "审计_summary.json" in names
    assert Path(result["pptx_path"]).name in names
    assert "manifest.json" in names

    audit = json.loads((root / "审计_summary.json").read_text(encoding="utf-8"))
    assert audit["curves_total_counts"] == {"signal": 6, "neighbor": 9, "empty": 0}
    modes = {record["label"]: record["mode"] for record in audit["ions"]}
    assert modes["empty"] == "empty"
    assert modes["signal"] in {"volume", "points"}
    assert any("empty" in w["message"] for w in result["warnings"])

    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["pipeline_version"] == "targeted_ion_report_v1"
    assert manifest["report"] == Path(result["pptx_path"]).name


def test_validate_ions_rejects_bad_input():
    with pytest.raises(ValueError, match="1..32"):
        validate_ions([])
    with pytest.raises(ValueError, match="duplicate"):
        validate_ions([("A", 1.0, 2.0), ("A", 3.0, 4.0)])
    with pytest.raises(ValueError, match="lo < hi"):
        validate_ions([("A", 2.0, 1.0)])
    with pytest.raises(ValueError, match="finite"):
        validate_ions([("A", float("nan"), 2.0)])


def test_cancellation_propagates(ions_raw, tmp_path):
    with pytest.raises(AnalysisCancelled):
        build_ion_report(
            ions_raw, ions=[("A", 50.0, 52.0)], output_root=tmp_path / "reports",
            should_cancel=lambda: True)


def test_render_params_recorded_in_audit(ions_raw, tmp_path):
    result = build_ion_report(
        ions_raw, ions=[("signal", 50.75, 51.25)], calibration=None,
        polarity="Positive", output_root=tmp_path / "reports",
        render_params={"gamma": 1.2, "elevation": 40.0})
    root = Path(result["package_root"])

    audit = json.loads((root / "审计_summary.json").read_text(encoding="utf-8"))
    render = audit["ions"][0]["render"]
    assert render["gamma"] == pytest.approx(1.2)
    assert render["params"]["gamma"] == pytest.approx(1.2)
    assert render["params"]["elevation"] == pytest.approx(40.0)
    assert render["params"]["tau_target"] == pytest.approx(8.0)   # defaults kept

    parameters = json.loads((root / "parameters.json").read_text(encoding="utf-8"))
    assert parameters["render_params"]["gamma"] == pytest.approx(1.2)
    assert parameters["render_params"]["azimuth"] == pytest.approx(45.0)


def test_render_params_rejected_when_invalid(ions_raw, tmp_path):
    with pytest.raises(ValueError, match="gamma"):
        build_ion_report(
            ions_raw, ions=[("A", 50.0, 52.0)], output_root=tmp_path / "reports",
            render_params={"gamma": 99.0})
    with pytest.raises(ValueError, match="unknown"):
        build_ion_report(
            ions_raw, ions=[("A", 50.0, 52.0)], output_root=tmp_path / "reports",
            render_params={"brightness": 1.0})
