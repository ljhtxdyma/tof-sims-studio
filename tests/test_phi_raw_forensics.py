import struct
from pathlib import Path

import tof_sims_studio.core.io.phi_raw_forensics as forensics
from tof_sims_studio.config import HEADER_SIZE, PIXEL_WORD_LIMIT, TIME_TICK_WRAP
from tof_sims_studio.core.io.phi_raw_forensics import (
    find_phi_frame_guard_records,
    find_phi_frame_trailer_windows,
    inspect_phi_raw_cycle_layout,
    read_phi_raw_record_window,
    summarize_phi_raw_records,
    trace_phi_raw_channels,
)


def _write_raw(path: Path, records: bytes) -> Path:
    header = "\n".join(
        [
            "SystemEx=nanoTOF3+",
            "Time Per Channel (pSec)=128",
            "MassCalSlopeInUSecPerSqrtAMU=1.0",
            "MassCalInterceptInUSec=0.0",
        ]
    ).encode("ascii")
    path.write_bytes(header + b"\x00" * (HEADER_SIZE - len(header)) + records)
    return path


def _ion_record(time_tick: int, x: int = 1, y: int = 2) -> bytes:
    status = 0x20 + (time_tick // TIME_TICK_WRAP)
    time_word = (status << 26) | (time_tick & 0x03FF_FFFF)
    pixel_word = (y << 11) | x
    return struct.pack("<II", time_word, pixel_word)


def _system_record(status: int = 1) -> bytes:
    return struct.pack("<II", (status << 26) | 123, 0)


def test_summarize_phi_raw_records_classifies_status_and_markers(tmp_path):
    marker = b"Length_(s):15"
    marker += b" " * ((8 - len(marker) % 8) % 8)
    raw_path = _write_raw(
        tmp_path / "sample.raw",
        b"".join(
            [
                _ion_record(128 * 42),
                _ion_record(TIME_TICK_WRAP + 128 * 7),
                struct.pack("<II", (0x20 << 26) | 123, PIXEL_WORD_LIMIT),
                _system_record(),
                marker,
            ]
        ),
    )

    summary = summarize_phi_raw_records(raw_path)

    assert summary.total_records == 6
    assert summary.trailing_bytes == 0
    assert summary.time_per_channel_psec == 128
    assert summary.valid_ion_records == 2
    assert summary.invalid_pixel_records >= 1
    assert summary.system_or_marker_records >= 1
    assert any(entry.status == 0x20 for entry in summary.status_stats)
    assert any(entry.status == 0x21 for entry in summary.status_stats)
    assert summary.marker_hits
    assert summary.marker_hits[0].record_aligned is True
    assert summary.marker_hits[0].record_index == 4


def test_trace_phi_raw_channels_reports_overflow_channel_and_offsets(tmp_path):
    raw_path = _write_raw(
        tmp_path / "sample.raw",
        _ion_record(128 * 42) + _ion_record(TIME_TICK_WRAP + 128 * 7),
    )
    overflow_channel = (TIME_TICK_WRAP + 128 * 7) // 128

    traces = trace_phi_raw_channels(raw_path, [42, overflow_channel])

    assert [trace.channel for trace in traces[42]] == [42]
    assert traces[42][0].record_index == 0
    assert traces[42][0].byte_offset == HEADER_SIZE
    assert traces[42][0].valid_ion is True
    assert [trace.channel for trace in traces[overflow_channel]] == [overflow_channel]
    assert traces[overflow_channel][0].status == 0x21
    assert traces[overflow_channel][0].overflow_ticks == TIME_TICK_WRAP


def test_read_phi_raw_record_window_decodes_neighbor_context(tmp_path):
    raw_path = _write_raw(
        tmp_path / "sample.raw",
        _system_record() + _ion_record(128 * 42),
    )

    traces = read_phi_raw_record_window(raw_path, 0, 2)

    assert len(traces) == 2
    assert traces[0].valid_ion is False
    assert traces[1].valid_ion is True
    assert traces[1].channel == 42


def test_find_phi_frame_trailer_windows_starts_after_barrier_guard_records(tmp_path):
    marker = b"Length_(s):15"
    marker += b" " * ((8 - len(marker) % 8) % 8)
    raw_path = _write_raw(
        tmp_path / "sample.raw",
        b"".join(
            [
                _ion_record(128),
                struct.pack("<II", (0x20 << 26) | 200, 0x40000000),
                _ion_record(256),
                _ion_record(384),
                marker,
            ]
        ),
    )

    assert find_phi_frame_trailer_windows(raw_path) == ((3, 4),)
    assert find_phi_frame_guard_records(raw_path) == (2,)


def test_inspect_phi_raw_cycle_layout_reports_marker_and_trailer_evidence(tmp_path):
    marker = b"Length_(s):15"
    marker += b" " * ((8 - len(marker) % 8) % 8)
    raw_path = _write_raw(
        tmp_path / "sample.raw",
        b"".join(
            [
                _ion_record(128),
                struct.pack("<II", (0x20 << 26) | 200, 0x40000000),
                _ion_record(256),
                _ion_record(384),
                marker,
            ]
        ),
    )

    layout = inspect_phi_raw_cycle_layout(raw_path, declared_cycles=1)

    assert layout.status == "measured"
    assert layout.strategy == "phi_length_marker_frame_boundaries_v1"
    assert layout.marker_count == 1
    assert layout.trailer_window_count == 1
    assert len(layout.cycles) == 1
    cycle = layout.cycles[0]
    assert cycle.start_record == 0
    assert cycle.end_record == 4
    assert cycle.marker_record == 4
    assert cycle.trailer_start_record == 3
    assert cycle.trailer_end_record == 4
    assert cycle.excluded_valid_like_records == 1


def test_frame_marker_scan_is_cached_by_file_signature(monkeypatch, tmp_path):
    raw_path = _write_raw(tmp_path / "cached.raw", _ion_record(128))
    calls = []
    forensics._cached_frame_marker_records.cache_clear()
    monkeypatch.setattr(
        forensics,
        "_find_marker_hits",
        lambda *_args, **_kwargs: calls.append(True) or [],
    )

    assert forensics.find_phi_frame_marker_records(raw_path) == ()
    assert forensics.find_phi_frame_marker_records(raw_path) == ()

    assert calls == [True]
