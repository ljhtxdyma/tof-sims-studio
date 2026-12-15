"""Cross-sample depth comparison: calibration, windows, normalization, CSV."""
from __future__ import annotations

import csv
import importlib.util
import io
import struct
from pathlib import Path

import pytest
import numpy as np

from tof_sims_studio.config import HEADER_SIZE, TIME_TICK_WRAP
from tof_sims_studio.pipeline.cross_section import (
    CROSS_SECTION_TRACKED_IONS,
    _NEGATIVE_CAL_PEAKS,
    TRACKED_ION_BY_LABEL,
)
from tof_sims_studio.pipeline.sample_comparison import (
    compare_depth_samples,
    comparison_csv,
    resolve_tracked_ions,
)

A_TRUE = 3.7716e-7
B_TRUE = -1.117


def test_tracked_ions_mirror_the_method_reference():
    reference_path = (
        Path(__file__).resolve().parents[2]
        / "cross-section"
        / "phi_cross_section_reference.py"
    )
    spec = importlib.util.spec_from_file_location("phi_cross_section_reference", reference_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    product = {ion.label: ion for ion in CROSS_SECTION_TRACKED_IONS}
    assert set(product) == set(module.IONS)
    for label, (mass, (dlo, dhi), status) in module.IONS.items():
        ion = product[label]
        assert ion.mass == pytest.approx(mass)
        assert (ion.dlo, ion.dhi) == pytest.approx((dlo, dhi))
        assert ion.source_status == status


def _tick(mass: float) -> int:
    return int((np.sqrt(mass) - B_TRUE) / A_TRUE)


def _time_word(status: int, tick: int) -> int:
    return ((status & 0x3F) << 26) | (tick & 0x03FFFFFF)


def _pixel_word(x: int, y: int) -> int:
    return ((y & 0x7FF) << 11) | (x & 0x7FF)


def _write_raw(
    path: Path,
    cycles: list[list[tuple[int, int, int, int]]],
    *,
    polarity: str = "Negative (-) Ions",
) -> Path:
    negative = polarity.startswith("Negative")
    header_lines = [
        "Acquire Type=Phased Profile",
        f"Polarity={polarity}",
        f"SecIonPolarity={'-' if negative else '+'}",
        f"NoSputCycles={len(cycles)}",
        "ScanWidthX=50",
        "ImagePixels=4",
        "SputterInterval=10",
        "Calibrated=no",
        "Mass/Time=0.37716",
        "MassOffset=-1.117",
        "Start Mass (amu)=2.0",
        "End Mass (amu)=700.0",
    ]
    header = ("\n".join(header_lines) + "\n").encode("ascii").ljust(HEADER_SIZE, b"\x00")
    records = bytearray()
    if negative:
        # Plant every validated negative reference peak so self-calibration fits.
        for mass in _NEGATIVE_CAL_PEAKS:
            tick = _tick(mass)
            for index in range(30):
                records.extend(struct.pack(
                    "<II", _time_word(32, tick), _pixel_word(index % 4, 1),
                ))
    for events in cycles:
        for status, tick, x, y in events:
            records.extend(struct.pack("<II", _time_word(status, tick), _pixel_word(x, y)))
        records.extend(struct.pack("<II", 2, 0xADAD0000))  # frame-advance marker
    path.write_bytes(header + bytes(records))
    return path


def _event(mass: float, *, x: int = 0, y: int = 0, overflow: bool = False) -> tuple[int, int, int, int]:
    tick = _tick(mass)
    if overflow:
        return 33, tick - TIME_TICK_WRAP, x, y
    return 32, tick, x, y


def _sample(path: Path, cycles: list[list[tuple[int, int, int, int]]]) -> Path:
    return _write_raw(path, cycles)


def test_compare_depth_samples_counts_windows_and_normalizes(tmp_path):
    po2, ino, c2nh, pbi3 = (
        TRACKED_ION_BY_LABEL["PO2"].mass,
        TRACKED_ION_BY_LABEL["InO"].mass,
        TRACKED_ION_BY_LABEL["C2NH"].mass,
        TRACKED_ION_BY_LABEL["PbI3"].mass,
    )
    sample_a = _sample(tmp_path / "sample_a.raw", [
        [_event(po2, x=1), _event(po2, x=2), _event(po2, x=3), _event(ino, x=0)],
        [_event(po2, x=1), _event(pbi3, x=2, overflow=True)],
        [_event(ino, x=1), _event(ino, x=2)],
    ])
    sample_b = _sample(tmp_path / "sample_b.raw", [
        [_event(c2nh, x=1)],
        [_event(c2nh, x=2), _event(c2nh, x=3), _event(po2, x=0)],
        [_event(pbi3, x=1, overflow=True), _event(pbi3, x=2, overflow=True)],
    ])
    progress: list[float] = []
    payload = compare_depth_samples(
        [sample_a, sample_b], ["PO2", "InO", "C2NH", "PbI3"],
        progress_cb=progress.append,
    )
    assert payload["status"] == "completed"
    assert payload["method"]["polarity"] == "negative only"
    assert [ion["label"] for ion in payload["ions"]] == ["PO2", "InO", "C2NH", "PbI3"]
    assert progress and progress[-1] == pytest.approx(1.0)
    first, second = payload["samples"]
    assert first["name"] == "sample_a.raw" and second["name"] == "sample_b.raw"
    assert first["n_cycles"] == second["n_cycles"] == 3
    assert first["polarity"] == "Negative"
    assert first["calibration"]["n_fit_peaks"] >= 5
    assert first["calibration"]["rms_residual_ppm"] < 200
    assert first["series"]["PO2"] == [3, 1, 0]
    assert first["series"]["InO"] == [1, 0, 2]
    assert first["series"]["C2NH"] == [0, 0, 0]
    assert first["series"]["PbI3"] == [0, 1, 0]
    assert first["totals"] == {"PO2": 4, "InO": 3, "C2NH": 0, "PbI3": 1}
    assert first["fractions"]["PO2"] == [0.75, 0.25, 0.0]
    assert first["fractions"]["C2NH"] == [0.0, 0.0, 0.0]
    assert second["series"]["PO2"] == [0, 1, 0]
    assert second["series"]["C2NH"] == [1, 2, 0]
    assert second["series"]["PbI3"] == [0, 0, 2]
    assert payload["warnings"] == [
        "sample_a.raw: tracked ion C2NH has zero counts in its window",
        "sample_b.raw: tracked ion InO has zero counts in its window",
    ]

    table = list(csv.DictReader(io.StringIO(comparison_csv(payload))))
    assert len(table) == 2 * 4 * 3
    assert table[0]["sample"] == "sample_a.raw"
    assert table[0]["ion"] == "PO2" and table[0]["cycle"] == "0"
    assert table[0]["counts"] == "3" and float(table[0]["fraction"]) == pytest.approx(0.75)
    assert table[-1]["ion"] == "PbI3" and table[-1]["counts"] == "2"


def test_compare_depth_samples_rejects_invalid_selection(tmp_path):
    raw = _sample(tmp_path / "a.raw", [[_event(TRACKED_ION_BY_LABEL["PO2"].mass)]])
    other = _sample(tmp_path / "b.raw", [[_event(TRACKED_ION_BY_LABEL["PO2"].mass)]])
    with pytest.raises(ValueError, match="between 2 and"):
        compare_depth_samples([raw], ["PO2"])
    with pytest.raises(ValueError, match="duplicate sample path"):
        compare_depth_samples([raw, raw], ["PO2"])
    with pytest.raises(ValueError, match="unknown tracked ion"):
        compare_depth_samples([raw, other], ["NOPE"])
    with pytest.raises(ValueError, match="must be unique"):
        resolve_tracked_ions(["PO2", "PO2"])
    with pytest.raises(ValueError, match="not a .raw file"):
        compare_depth_samples([raw, tmp_path / "notes.txt"], ["PO2"])
    with pytest.raises(ValueError, match="file not found"):
        compare_depth_samples([raw, tmp_path / "missing.raw"], ["PO2"])


def test_compare_depth_samples_rejects_positive_polarity(tmp_path):
    positive = _write_raw(
        tmp_path / "positive.raw",
        [[_event(TRACKED_ION_BY_LABEL["PO2"].mass)]],
        polarity="Positive (+) Ions",
    )
    negative = _sample(tmp_path / "negative.raw", [[_event(TRACKED_ION_BY_LABEL["PO2"].mass)]])
    with pytest.raises(ValueError, match="negative-ion"):
        compare_depth_samples([positive, negative], ["PO2"])


def test_compare_depth_samples_warns_on_different_cycle_counts(tmp_path):
    po2 = TRACKED_ION_BY_LABEL["PO2"].mass
    short = _sample(tmp_path / "short.raw", [[_event(po2)], [_event(po2)]])
    long = _sample(tmp_path / "long.raw", [[_event(po2)], [_event(po2)], [_event(po2)]])
    payload = compare_depth_samples([short, long], ["PO2"])
    assert any("different cycle counts" in warning for warning in payload["warnings"])
