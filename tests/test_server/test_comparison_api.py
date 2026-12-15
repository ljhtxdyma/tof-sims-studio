"""Cross-sample comparison HTTP routes: jobs, result identity and CSV export."""
from __future__ import annotations

import csv
import io
import struct
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from tof_sims_studio.config import HEADER_SIZE, TIME_TICK_WRAP
from tof_sims_studio.pipeline.cross_section import (
    _NEGATIVE_CAL_PEAKS,
    TRACKED_ION_BY_LABEL,
)
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState

A_TRUE = 3.7716e-7
B_TRUE = -1.117


def _tick(mass: float) -> int:
    return int((np.sqrt(mass) - B_TRUE) / A_TRUE)


def _time_word(status: int, tick: int) -> int:
    return ((status & 0x3F) << 26) | (tick & 0x03FFFFFF)


def _write_raw(path: Path, cycles: list[list[tuple[int, int]]]) -> Path:
    """cycles: per cycle list of (ion label, event count)."""
    header = "\n".join([
        "Acquire Type=Phased Profile",
        "Polarity=Negative (-) Ions",
        "SecIonPolarity=-",
        f"NoSputCycles={len(cycles)}",
        "ScanWidthX=50",
        "ImagePixels=4",
        "SputterInterval=10",
        "Calibrated=no",
        "Mass/Time=0.37716",
        "MassOffset=-1.117",
        "Start Mass (amu)=2.0",
        "End Mass (amu)=700.0",
    ]).encode("ascii").ljust(HEADER_SIZE, b"\x00")
    records = bytearray()
    for mass in _NEGATIVE_CAL_PEAKS:
        tick = _tick(mass)
        for index in range(30):
            records.extend(struct.pack(
                "<II", _time_word(32, tick), ((1 & 0x7FF) << 11) | (index % 4),
            ))
    for events in cycles:
        for label, count in events:
            ion = TRACKED_ION_BY_LABEL[label]
            tick = _tick(ion.mass)
            if ion.source_status == 33:
                word = _time_word(33, tick - TIME_TICK_WRAP)
            else:
                word = _time_word(32, tick)
            for index in range(count):
                records.extend(struct.pack("<II", word, (index % 4) | ((index // 4) << 11)))
        records.extend(struct.pack("<II", 2, 0xADAD0000))
    path.write_bytes(header + bytes(records))
    return path


def _wait(client, job_id, timeout=30):
    jobs = client.app.state.bundle.jobs
    jobs.wait(job_id, timeout=timeout)
    return jobs.get(job_id)


def test_context_lists_tracked_ions_and_defaults():
    with TestClient(create_app(state=ServerState())) as client:
        response = client.get("/api/comparison/context")
        assert response.status_code == 200
        payload = response.json()
        assert [ion["label"] for ion in payload["ions"]] == [
            "I", "Br", "Ag", "InO", "PO2", "C2N", "C2NH", "BO2", "PbI2", "PbI3",
        ]
        assert payload["default_ions"] == ["PO2", "I", "InO"]
        assert payload["max_samples"] == 16 and payload["max_ions"] == 10
        assert any("Negative-ion" in note for note in payload["notes"])
        assert client.get("/api/comparison/latest").status_code == 404


def test_comparison_job_publishes_result_and_csv(tmp_path):
    raw_a = _write_raw(tmp_path / "a.raw", [[("PO2", 3)], [("PO2", 1)]])
    raw_b = _write_raw(tmp_path / "b.raw", [[("PO2", 1)], [("PO2", 1)]])
    with TestClient(create_app(state=ServerState())) as client:
        response = client.post("/api/comparison", json={
            "paths": [str(raw_a), str(raw_b)], "ions": ["PO2"],
        })
        assert response.status_code == 200, response.text
        submitted = response.json()
        job = _wait(client, submitted["job_id"])
        assert job["status"] == "succeeded", job
        assert job["result"] == {"result_id": submitted["result_id"]}

        latest = client.get(
            "/api/comparison/latest", params={"result_id": submitted["result_id"]},
        )
        assert latest.status_code == 200
        payload = latest.json()
        assert payload["result_id"] == submitted["result_id"]
        assert [sample["name"] for sample in payload["samples"]] == ["a.raw", "b.raw"]
        assert payload["samples"][0]["series"]["PO2"] == [3, 1]
        assert payload["samples"][1]["series"]["PO2"] == [1, 1]
        assert payload["samples"][0]["fractions"]["PO2"] == [0.75, 0.25]
        assert payload["method"]["alignment"].startswith("raw cycle index")
        assert latest.headers["cache-control"] == "no-store"

        stale = client.get("/api/comparison/latest", params={"result_id": "other"})
        assert stale.status_code == 404
        csv_response = client.get(
            "/api/comparison/export.csv", params={"result_id": submitted["result_id"]},
        )
        assert csv_response.status_code == 200
        assert csv_response.headers["content-type"].startswith("text/csv")
        rows = list(csv.DictReader(io.StringIO(csv_response.text)))
        assert len(rows) == 2 * 2
        assert rows[0]["sample"] == "a.raw" and rows[0]["cycle"] == "0"
        assert rows[0]["counts"] == "3"
        assert rows[-1]["sample"] == "b.raw" and rows[-1]["counts"] == "1"
        bad_export = client.get(
            "/api/comparison/export.csv", params={"result_id": "other"},
        )
        assert bad_export.status_code == 404


def test_comparison_submission_validates_paths_and_ions(tmp_path):
    raw = _write_raw(tmp_path / "a.raw", [[("PO2", 1)]])
    with TestClient(create_app(state=ServerState())) as client:
        assert client.post("/api/comparison", json={
            "paths": [str(raw)], "ions": ["PO2"],
        }).status_code == 422
        missing = client.post("/api/comparison", json={
            "paths": [str(raw), str(tmp_path / "missing.raw")], "ions": ["PO2"],
        })
        assert missing.status_code == 400 and "not found" in missing.json()["detail"].lower()
        duplicate = client.post("/api/comparison", json={
            "paths": [str(raw), str(raw)], "ions": ["PO2"],
        })
        assert duplicate.status_code == 400 and "duplicate" in duplicate.json()["detail"].lower()
        wrong_suffix = tmp_path / "notes.txt"
        wrong_suffix.write_text("x", encoding="utf-8")
        assert client.post("/api/comparison", json={
            "paths": [str(raw), str(wrong_suffix)], "ions": ["PO2"],
        }).status_code == 400
        unknown_ion = client.post("/api/comparison", json={
            "paths": [str(raw), str(raw)], "ions": ["NOPE"],
        })
        # Duplicate path is rejected first; use two distinct files for ion validation.
        assert unknown_ion.status_code == 400
        raw_b = _write_raw(tmp_path / "b.raw", [[("PO2", 1)]])
        unknown_ion = client.post("/api/comparison", json={
            "paths": [str(raw), str(raw_b)], "ions": ["NOPE"],
        })
        assert unknown_ion.status_code == 400 and "unknown tracked ion" in unknown_ion.json()["detail"]
        assert client.get("/api/comparison/latest").status_code == 404
