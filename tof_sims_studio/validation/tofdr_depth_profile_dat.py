"""Parse TOF-DR binary depth-profile ``.dat`` exports.

The ``~pb1.dat`` files produced beside TOF-DR depth-profile ``.txt`` exports
are compact curve packages, not PHI RAW event streams.  The layout implemented
here is the DP1.06 table form verified against local TOF-DR exports.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import struct


_SIGNATURE = b"3fDP1.06"
_SIGNATURE_SCAN_BYTES = 64
_SAMPLE_NAME_BYTES = 20
_HEADER_POINT_COUNT_OFFSET = 0x48
_TABLE_HEADER_OFFSET = 0x200
_CURVE_RECORDS_OFFSET = 0x214
_CURVE_RECORD_SIZE = 60
_CURVE_LABEL_BYTES = 16


@dataclass(frozen=True)
class TofDrDepthProfileCurve:
    """One named depth-profile curve from a TOF-DR ``.dat`` export."""

    label: str
    mass_hint: float
    values: tuple[int, ...]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class TofDrDepthProfileDat:
    """Decoded TOF-DR binary depth-profile curve package."""

    path: str
    sample_name: str
    signature: str
    point_count: int
    curve_count: int
    header_point_count: int | None
    table_flags: int
    curves: tuple[TofDrDepthProfileCurve, ...]
    x_values: tuple[int, ...]
    footer_words: tuple[int, ...]
    footer_bytes_hex: str

    @property
    def labels(self) -> tuple[str, ...]:
        return tuple(curve.label for curve in self.curves)

    def curve_values(self) -> dict[str, tuple[int, ...]]:
        return {curve.label: curve.values for curve in self.curves}

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def read_tofdr_depth_profile_dat(path: str | Path) -> TofDrDepthProfileDat:
    """Read a TOF-DR DP1.06 depth-profile ``.dat`` companion file."""

    path = Path(path)
    data = path.read_bytes()
    signature_offset = data.find(_SIGNATURE, 0, _SIGNATURE_SCAN_BYTES)
    if signature_offset < 0:
        raise ValueError(f"Not a TOF-DR DP1.06 depth-profile DAT file: {path}")
    if len(data) < _CURVE_RECORDS_OFFSET:
        raise ValueError(f"TOF-DR DAT file is too small to contain a curve table: {path}")

    point_count, curve_count, table_flags = struct.unpack_from("<HHH", data, _TABLE_HEADER_OFFSET)
    if point_count <= 0:
        raise ValueError(f"TOF-DR DAT file has no depth-profile points: {path}")
    if curve_count <= 0 or curve_count > 64:
        raise ValueError(f"TOF-DR DAT file has an invalid curve count ({curve_count}): {path}")

    data_offset = _CURVE_RECORDS_OFFSET + curve_count * _CURVE_RECORD_SIZE
    row_size = (curve_count + 1) * 4
    data_end = data_offset + point_count * row_size
    if data_end > len(data):
        raise ValueError(
            "TOF-DR DAT curve table is truncated: "
            f"need {data_end} bytes, found {len(data)} bytes"
        )

    labels: list[str] = []
    mass_hints: list[float] = []
    for curve_index in range(curve_count):
        record_offset = _CURVE_RECORDS_OFFSET + curve_index * _CURVE_RECORD_SIZE
        labels.append(_decode_ascii(data[record_offset : record_offset + _CURVE_LABEL_BYTES]))
        mass_hints.append(struct.unpack_from("<d", data, record_offset + _CURVE_LABEL_BYTES)[0])

    columns = [[] for _ in range(curve_count)]
    x_values: list[int] = []
    row_format = "<" + "I" * (curve_count + 1)
    for row_index in range(point_count):
        row_offset = data_offset + row_index * row_size
        row = struct.unpack_from(row_format, data, row_offset)
        for curve_index, value in enumerate(row[:curve_count]):
            columns[curve_index].append(int(value))
        x_values.append(int(row[-1]))

    curves = tuple(
        TofDrDepthProfileCurve(
            label=label,
            mass_hint=float(mass_hint),
            values=tuple(values),
        )
        for label, mass_hint, values in zip(labels, mass_hints, columns)
    )

    footer = data[data_end:]
    footer_words = tuple(
        struct.unpack_from("<I", footer, offset)[0]
        for offset in range(0, len(footer) - len(footer) % 4, 4)
    )

    header_point_count = None
    if len(data) >= _HEADER_POINT_COUNT_OFFSET + 4:
        header_point_count = int(struct.unpack_from("<I", data, _HEADER_POINT_COUNT_OFFSET)[0])

    return TofDrDepthProfileDat(
        path=str(path),
        sample_name=_decode_ascii(data[:_SAMPLE_NAME_BYTES]),
        signature=_SIGNATURE.decode("ascii"),
        point_count=int(point_count),
        curve_count=int(curve_count),
        header_point_count=header_point_count,
        table_flags=int(table_flags),
        curves=curves,
        x_values=tuple(x_values),
        footer_words=footer_words,
        footer_bytes_hex=footer.hex(" "),
    )


def _decode_ascii(value: bytes) -> str:
    return value.split(b"\0", 1)[0].decode("ascii", errors="replace").strip()
