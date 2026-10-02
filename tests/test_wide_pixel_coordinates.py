"""Spatial regression contracts; fixtures encode fields independently of the parser."""
from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import numpy as np
import pytest

from tof_sims_studio.core.data_model import MassCalibration
from tof_sims_studio.core.event_parser import (
    decode_record_words,
    parse_events_chunk,
    parse_events_numpy,
)
from tof_sims_studio.core.io.phi_raw_forensics import (
    find_phi_frame_trailer_windows,
    read_phi_raw_record_window,
    summarize_phi_raw_records,
)
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
from tof_sims_studio.core.preprocessing.raw_writer import write_cropped_raw
from tof_sims_studio.core.spectrum_builder import SpectrumBuilder


def _record(x: int, y: int, *, tick: int = 10_000_000, status: int = 32) -> bytes:
    # Addition and multiplication intentionally avoid importing decoder masks.
    return struct.pack("<II", status * 2**26 + tick, y * 2**11 + x)


def _raw(path: Path, records: bytes) -> Path:
    path.write_bytes(bytes(20_000) + records)
    return path


@pytest.mark.parametrize("coordinate", [0, 255, 256, 511, 512, 1023, 1024, 2047])
@pytest.mark.parametrize("repeat", [1, 11])
def test_scalar_numpy_and_unfiltered_decoders_preserve_full_fields(coordinate, repeat):
    # >512 is a synthetic field-boundary contract, not vendor validation.
    x, y = coordinate, 2047 - coordinate
    data = _record(x, y, status=33) * repeat
    events = parse_events_chunk(data)
    ticks, xs, ys = parse_events_numpy(data)
    assert [(event.x, event.y) for event in events] == [(x, y)] * repeat
    assert [event.time_tick for event in events] == [2**26 + 10_000_000] * repeat
    assert ticks.tolist() == [2**26 + 10_000_000] * repeat
    assert xs.dtype == ys.dtype == np.dtype("uint16")
    assert xs.tolist() == [x] * repeat
    assert ys.tolist() == [y] * repeat
    words = np.frombuffer(data, dtype="<u4").reshape(-1, 2)
    statuses, raw_ticks, raw_xs, raw_ys, pix_ok, ions = decode_record_words(
        words[:, 0], words[:, 1],
    )
    assert statuses.tolist() == [33] * repeat
    assert raw_ticks.tolist() == [10_000_000] * repeat
    assert raw_xs.tolist() == [x] * repeat
    assert raw_ys.tolist() == [y] * repeat
    assert pix_ok.all() and ions.all()


def test_coordinates_keep_dtype_when_empty_or_all_records_rejected():
    for data in [b"", _record(511, 511, status=1)]:
        ticks, xs, ys = parse_events_numpy(data)
        assert not len(ticks) and not len(xs) and not len(ys)
        assert xs.dtype == ys.dtype == np.dtype("uint16")


@pytest.mark.parametrize("repeat", [1, 11])
def test_pixel_word_limit_stays_exclusive_and_upper_noncoordinate_bits_stay_ignored(repeat):
    at_limit = struct.pack("<II", 32 * 2**26 + 3, 2**25)
    flagged = struct.pack("<II", 32 * 2**26 + 2, 2**24 + 511 * 2**11 + 256)
    data = (at_limit + flagged) * repeat
    events = parse_events_chunk(data)
    assert [(e.time_tick, e.x, e.y) for e in events] == [(2, 256, 511)] * repeat
    ticks, xs, ys = parse_events_numpy(data)
    assert ticks.tolist() == [2] * repeat
    assert xs.tolist() == [256] * repeat and ys.tolist() == [511] * repeat


def test_wide_coordinate_exclusion_preserves_record_positions():
    data = b"".join(_record(x, 511, tick=x) for x in [255, 256, 511])
    ticks, xs, ys = parse_events_numpy(
        data, record_start=10, excluded_record_windows=((11, 12),),
    )
    assert ticks.tolist() == [255, 511]
    assert xs.tolist() == [255, 511] and ys.tolist() == [511, 511]


@pytest.mark.parametrize("size", [256, 512])
def test_spectrum_builder_rejects_outside_coordinates_without_folding(size):
    valid_xy = [(0, 0), (size - 1, size - 1)]
    rejected_xy = [(size, 0), (0, size), (2047, 2047)]
    data = b"".join(_record(x, y) for x, y in valid_xy + rejected_xy)
    builder = SpectrumBuilder(
        MassCalibration.from_phi(1.0, 0.0, 1.0), (size, size), (1.0, 200.0), 2,
    )
    _, cube = builder.build(*parse_events_numpy(data))
    image = cube.sum(axis=(0, 3))
    assert image.sum() == 2
    assert image[0, 0] == image[size - 1, size - 1] == 1


def test_forensic_trace_and_status_extents_preserve_wide_coordinates(tmp_path):
    path = _raw(tmp_path / "wide.raw", _record(256, 511) + _record(2047, 1024))
    traces = read_phi_raw_record_window(path, 0, 2)
    assert [(trace.x, trace.y) for trace in traces] == [(256, 511), (2047, 1024)]
    summary = summarize_phi_raw_records(path)
    stats = next(entry for entry in summary.status_stats if entry.status == 32)
    assert (stats.x_min, stats.x_max, stats.y_min, stats.y_max) == (256, 2047, 511, 1024)


@pytest.mark.parametrize("repeat", [1, 11])
def test_cropped_raw_retains_wide_roi_and_removes_low_alias_and_outside_image(tmp_path, repeat):
    original = (_record(511, 256) + _record(255, 0) + _record(512, 256)) * repeat
    path = _raw(tmp_path / "wide.raw", original)
    mask = np.zeros((512, 512), dtype=bool)
    mask[256, 511] = True
    output = tmp_path / "cropped.raw"
    write_cropped_raw(path, output, mask=mask)
    output_records = output.read_bytes()[20_000:]
    assert output_records == (_record(511, 256) + bytes(16)) * repeat
    assert path.read_bytes()[20_000:] == original


def test_cropped_raw_small_mask_does_not_keep_wrapped_high_coordinate(tmp_path):
    path = _raw(tmp_path / "wide.raw", _record(256, 256) + _record(0, 0))
    output = tmp_path / "small_roi.raw"
    write_cropped_raw(path, output, mask=np.ones((256, 256), dtype=bool))
    assert output.read_bytes()[20_000:] == bytes(8) + _record(0, 0)


@pytest.mark.slow
def test_real_pet512_matches_independent_raw_spatial_oracle(project_root):
    path = project_root / "Examples/data/20240814/TEST_008_Pos_#PET.raw"
    if not path.exists():
        pytest.skip("512-pixel PET RAW is unavailable")
    before = path.read_bytes()
    assert hashlib.sha256(before).hexdigest() == (
        "bfa6865ff622d935b3ff7e64bd033c57dafdf63039dc0821a0d22826c3bc8222"
    )
    assert find_phi_frame_trailer_windows(path) == ()
    data = before[20_000:]
    ticks, xs, ys = parse_events_numpy(data)
    # Independent arithmetic field interpretation of original words, no parser helpers.
    words = np.frombuffer(data, dtype="<u4").reshape(-1, 2)
    statuses = words[:, 0] // 2**26
    valid = ((statuses == 32) | (statuses == 33)) & (words[:, 1] < 2**25)
    oracle_pixels = words[valid, 1].astype(np.uint64)
    oracle_x = oracle_pixels % 2**11
    oracle_y = (oracle_pixels // 2**11) % 2**11
    np.testing.assert_array_equal(xs, oracle_x)
    np.testing.assert_array_equal(ys, oracle_y)
    assert ticks.size == 608_041
    assert xs.max() == ys.max() == 511
    quadrants = [int(np.count_nonzero(((xs >= 256) == xh) & ((ys >= 256) == yh)))
                 for yh in (False, True) for xh in (False, True)]
    assert quadrants == [157400, 152801, 149363, 148477]
    dataset = PhiRawReader().read(path, n_mass_bins=2)
    image = dataset.get_tic_image()
    assert image.shape == (512, 512)
    assert int(image.sum()) == 607_848
    assert [int(image[y:y+256, x:x+256].sum())
            for y in (0, 256) for x in (0, 256)] == [157357, 152739, 149313, 148439]
    assert hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(before).digest()


@pytest.mark.slow
def test_real_256_sapphire_coordinates_and_ticks_remain_compatible(sample_raw_small):
    data = sample_raw_small.read_bytes()[20_000:]
    ticks, xs, ys = parse_events_numpy(
        data, excluded_record_windows=find_phi_frame_trailer_windows(sample_raw_small),
    )
    # The original 256-coordinate encoding is byte-compatible with the wider decoder.
    assert int(xs.max()) <= 255 and int(ys.max()) <= 255
    words = np.frombuffer(data, dtype="<u4").reshape(-1, 2)
    statuses = words[:, 0] // 2**26
    valid = ((statuses == 32) | (statuses == 33)) & (words[:, 1] < 2**25)
    for start, end in find_phi_frame_trailer_windows(sample_raw_small):
        valid[start:end] = False
    oracle_pw = words[valid, 1]
    np.testing.assert_array_equal(xs, oracle_pw % 256)
    np.testing.assert_array_equal(ys, (oracle_pw // 2**11) % 256)
    np.testing.assert_array_equal(
        ticks, words[valid, 0] % 2**26 + (statuses[valid] - 32) * 2**26,
    )
