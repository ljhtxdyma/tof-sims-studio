from __future__ import annotations

from pathlib import Path
import struct

import pytest

from tof_sims_studio.validation import read_tofdr_depth_profile_dat


def test_parse_real_tofdr_depth_profile_dat_matches_txt_export(project_root):
    dat_path = project_root / "Examples" / "008_TOF_Pos_Sample_led-Sapphire~pb1.dat"
    txt_path = project_root / "Examples" / "008_TOF_Pos_Sample_led-Sapphire~pb1.txt"
    if not dat_path.exists() or not txt_path.exists():
        pytest.skip("TOF-DR depth-profile DAT/TXT export pair not found")

    profile = read_tofdr_depth_profile_dat(dat_path)
    txt_rows = _read_depth_profile_txt(txt_path)

    assert profile.sample_name == "008_TOF_Pos_Sample_"
    assert profile.signature == "3fDP1.06"
    assert profile.point_count == 410
    assert profile.curve_count == 3
    assert profile.header_point_count == 410
    assert profile.table_flags == 1
    assert profile.labels == ("Total_Ion", "69", "27")
    assert profile.curves[1].mass_hint == pytest.approx(68.93436563436563)
    assert profile.curves[2].mass_hint == pytest.approx(26.989009392206196)
    assert profile.x_values[0] == 18
    assert profile.x_values[-1] == 111675
    assert all(value == 18 + 273 * index for index, value in enumerate(profile.x_values))

    values = profile.curve_values()
    for label in profile.labels:
        assert values[label] == tuple(row[label] for row in txt_rows)


def test_parse_synthetic_tofdr_depth_profile_dat(tmp_path):
    dat_path = tmp_path / "synthetic.dat"
    dat_path.write_bytes(_build_synthetic_dat())

    profile = read_tofdr_depth_profile_dat(dat_path)

    assert profile.sample_name == "SYNTH"
    assert profile.point_count == 2
    assert profile.curve_count == 2
    assert profile.labels == ("A", "B")
    assert profile.curves[0].mass_hint == pytest.approx(12.25)
    assert profile.curves[1].mass_hint == pytest.approx(34.5)
    assert profile.curve_values() == {"A": (10, 11), "B": (20, 21)}
    assert profile.x_values == (100, 200)
    assert profile.footer_words == (1, 2)


def test_parse_tofdr_depth_profile_dat_rejects_unknown_signature(tmp_path):
    dat_path = tmp_path / "not_depth_profile.dat"
    dat_path.write_bytes(b"not a TOF-DR depth profile")

    with pytest.raises(ValueError, match="Not a TOF-DR DP1.06"):
        read_tofdr_depth_profile_dat(dat_path)


def _read_depth_profile_txt(path: Path) -> list[dict[str, int]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split()
    rows: list[dict[str, int]] = []
    for line in lines[1:]:
        parts = line.split()
        if not parts:
            continue
        row = {header[index]: int(float(value)) for index, value in enumerate(parts)}
        rows.append(row)
    return rows


def _build_synthetic_dat() -> bytes:
    point_count = 2
    curve_count = 2
    data_offset = 0x214 + curve_count * 60
    row_size = (curve_count + 1) * 4
    total_size = data_offset + point_count * row_size + 8
    data = bytearray(total_size)
    data[0:20] = b"SYNTH" + b"\0" * 15
    data[20:28] = b"3fDP1.06"
    struct.pack_into("<I", data, 0x48, point_count)
    struct.pack_into("<HHH", data, 0x200, point_count, curve_count, 1)
    _pack_curve_record(data, 0x214, "A", 12.25)
    _pack_curve_record(data, 0x214 + 60, "B", 34.5)
    struct.pack_into("<III", data, data_offset, 10, 20, 100)
    struct.pack_into("<III", data, data_offset + row_size, 11, 21, 200)
    struct.pack_into("<II", data, data_offset + point_count * row_size, 1, 2)
    return bytes(data)


def _pack_curve_record(data: bytearray, offset: int, label: str, mass_hint: float) -> None:
    data[offset : offset + 16] = label.encode("ascii") + b"\0" * (16 - len(label))
    struct.pack_into("<d", data, offset + 16, mass_hint)
