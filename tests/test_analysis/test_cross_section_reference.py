"""Focused checks for the tracked cross-section method reference.

The reference file under ``cross-section/`` is documentation-level method code,
so it is loaded by path instead of imported as part of the product package.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
REFERENCE_PATH = REPO_ROOT / "cross-section" / "phi_cross_section_reference.py"


def _load_reference():
    spec = importlib.util.spec_from_file_location("phi_cross_section_reference", REFERENCE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_raw(path: Path, header_lines: list[str], records: list[tuple[int, int]]) -> None:
    header = ("\n".join(header_lines) + "\n").encode("ascii")
    assert len(header) <= 20000
    padded = header.ljust(20000, b"\x00")
    payload = np.asarray(records, dtype="<u4").reshape(-1, 2).tobytes()
    path.write_bytes(padded + payload)


def _time_word(status: int, tick: int) -> int:
    return ((status & 0x3F) << 26) | (tick & 0x03FFFFFF)


def _pixel_word(x: int, y: int) -> int:
    return (x & 0x7FF) | ((y & 0x7FF) << 11)


def test_stream_keeps_full_eleven_bit_coordinates(tmp_path):
    module = _load_reference()
    raw = tmp_path / "wide.raw"
    _write_raw(
        raw,
        ["Polarity: Negative (-) Ions", "SecIonPolarity: -", "ImagePixels: 512"],
        [(_time_word(32, 1000), _pixel_word(300, 400))],
    )
    frames = list(module._stream(str(raw)))
    assert len(frames) == 1
    _, status, tick, x, y, pix_ok = frames[0]
    # 8-bit masks would fold these to 44 / 144; the 11-bit fields must survive.
    assert int(x[0]) == 300
    assert int(y[0]) == 400
    assert int(status[0]) == 32
    assert int(tick[0]) == 1000
    assert bool(pix_ok[0]) is True


@pytest.mark.parametrize(
    "header",
    [
        ["Polarity: Positive (+) Ions", "SecIonPolarity: +"],
        ["SecIonPolarity: +"],
        ["ImagePixels: 256"],
    ],
)
def test_positive_or_unknown_polarity_is_rejected(tmp_path, header):
    module = _load_reference()
    raw = tmp_path / "polarity.raw"
    _write_raw(raw, header, [(_time_word(32, 1000), _pixel_word(10, 10))])
    with pytest.raises(ValueError, match="negative-ion"):
        module.global_spectrum(str(raw))
    with pytest.raises(ValueError, match="negative-ion"):
        module.cross_section(str(raw), "I", 3.7716e-7, -1.117, 1)


def test_header_parsing_prefers_equals_and_skips_section_lines(tmp_path):
    module = _load_reference()
    raw = tmp_path / "header.raw"
    _write_raw(
        raw,
        [
            "[Info]",
            "Polarity: Negative (-) Ions",
            "Key=Value:WithColon",
            "SecIonPolarity: -",
        ],
        [],
    )
    fields = module.read_header(str(raw))
    assert fields["Polarity"] == "Negative (-) Ions"
    assert fields["Key"] == "Value:WithColon"
    assert fields["SecIonPolarity"] == "-"
    assert "[Info]" not in fields
    assert module.header_polarity(fields) == "negative"


def test_negative_raw_counts_wide_coordinate_and_default_band(tmp_path):
    module = _load_reference()
    a, b = 3.7716e-7, -1.117
    tlo, thi = module.tick_window(126.90447, -0.15, 0.19, a, b, 32)
    tick = (tlo + thi) // 2
    raw = tmp_path / "negative_wide.raw"
    _write_raw(
        raw,
        [
            "Polarity: Negative (-) Ions",
            "SecIonPolarity: -",
            "ImagePixels: 512",
        ],
        [
            (_time_word(32, tick), _pixel_word(511, 200)),  # central band, far-right pixel
            (_time_word(32, tick), _pixel_word(5, 5)),      # outside the central band
        ],
    )
    hist, _ = module.global_spectrum(str(raw))
    assert int(hist.sum()) == 2

    img = module.cross_section(str(raw), "I", a, b, 1)
    # 512x512 header -> width 512, central Y band 192..319.
    assert img.shape == (1, 512)
    assert int(img[0, 511]) == 1
    assert int(img.sum()) == 1
