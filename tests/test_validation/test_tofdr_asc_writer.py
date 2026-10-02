"""Tests for the TOF-DR ASC round-trip writer."""
import os
from pathlib import Path

import pytest

from tof_sims_studio.validation.tofdr_asc_writer import TofDrAscExport


def _asc_for_raw(raw_path: Path) -> Path:
    return raw_path.with_name(f"{raw_path.stem}~pb1.asc")


@pytest.mark.parametrize("alias", ["same", "relative", "parent", "hardlink", "case"])
def test_asc_writer_rejects_source_alias_before_reading(monkeypatch, tmp_path, alias):
    from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
    from tof_sims_studio.validation.tofdr_asc_writer import write_tofdr_asc

    raw_path = tmp_path / "input.raw"
    source_bytes = b"synthetic RAW header".ljust(20000, b"\0") + bytes(range(8))
    raw_path.write_bytes(source_bytes)
    if alias == "same":
        output_path = raw_path
    elif alias == "relative":
        monkeypatch.chdir(tmp_path)
        output_path = Path("input.raw")
    elif alias == "parent":
        (tmp_path / "nested").mkdir()
        output_path = tmp_path / "nested" / ".." / "input.raw"
    elif alias == "hardlink":
        output_path = tmp_path / "alias.asc"
        os.link(raw_path, output_path)
    else:
        if os.name != "nt":
            pytest.skip("Windows path comparisons are case-insensitive")
        output_path = raw_path.with_name("INPUT.RAW")

    def unexpected_read(*args, **kwargs):
        pytest.fail("Source content must not be read before alias rejection")

    monkeypatch.setattr(PhiRawReader, "read_header", unexpected_read)
    with pytest.raises(ValueError, match="must not refer to the same file"):
        write_tofdr_asc(raw_path, output_path)
    assert raw_path.read_bytes() == source_bytes
    assert output_path.read_bytes() == source_bytes


# --- Unit tests (no RAW dependency; monkeypatch the channel binner) ---


def test_write_asc_format_lines(monkeypatch, tmp_path):
    """Emitted lines are comma-delimited, CRLF, fixed-width, ascending, no header."""
    fake_counts = {100: 5, 50: 3, 200: 0}  # 200 is zero -> must be skipped

    monkeypatch.setattr(
        "tof_sims_studio.validation.tofdr_asc_writer._bin_raw_into_channels",
        lambda raw_path, **kw: (fake_counts, 999, 8),
    )

    class _FakeCalibration:
        def time_to_mass(self, tick_ps):
            return float(tick_ps) * 1e-6  # mass = tick * 1e-6

    class _FakeMetadata:
        calibration = _FakeCalibration()

    monkeypatch.setattr(
        "tof_sims_studio.core.io.phi_raw_reader.PhiRawReader",
        lambda: type(
            "FR",
            (),
            {"read_header": lambda self, p: {"Time Per Channel (pSec)": "100"}},
        )(),
    )
    monkeypatch.setattr(
        "tof_sims_studio.validation.tofdr_asc_writer.DatasetMetadata",
        type("DM", (), {"from_phi_raw": staticmethod(lambda fields: _FakeMetadata())}),
    )
    monkeypatch.setattr(
        "tof_sims_studio.validation.tofdr_asc_writer.find_phi_frame_trailer_windows",
        lambda raw_path: (),
    )

    # write_tofdr_asc is imported lazily so monkeypatch takes effect.
    from tof_sims_studio.validation.tofdr_asc_writer import write_tofdr_asc

    out = tmp_path / "out.asc"
    export = write_tofdr_asc(Path("fake.raw"), out)

    text = out.read_bytes().decode("utf-8")
    lines = text.split("\r\n")
    # Trailing \r\n produces one empty string at the end; drop empties.
    data_lines = [ln for ln in lines if ln]
    # Zero-count channel 200 skipped; ascending order 50, 100.
    assert len(data_lines) == 2
    assert data_lines[0].startswith("        50,")
    assert data_lines[1].startswith("       100,")
    # CRLF line endings.
    assert b"\r\n" in out.read_bytes()
    # No header line.
    assert not data_lines[0].lower().startswith("channel")
    # mass for channel 50 at tpc=100: tick=5000, mass=5000*1e-6=0.005.
    fields = [f.strip() for f in data_lines[0].split(",")]
    assert fields[0] == "50"
    assert abs(float(fields[1]) - 0.005) < 1e-12
    assert fields[2] == "3"
    assert isinstance(export, TofDrAscExport)


def test_export_summary_fields(monkeypatch, tmp_path):
    fake_counts = {10: 4, 20: 6}

    monkeypatch.setattr(
        "tof_sims_studio.validation.tofdr_asc_writer._bin_raw_into_channels",
        lambda raw_path, **kw: (fake_counts, 100, 10),
    )
    monkeypatch.setattr(
        "tof_sims_studio.core.io.phi_raw_reader.PhiRawReader",
        lambda: type("FR", (), {"read_header": lambda self, p: {"Time Per Channel (pSec)": "50"}})(),
    )

    class _C:
        def time_to_mass(self, t):
            return float(t) * 1e-6

    monkeypatch.setattr(
        "tof_sims_studio.validation.tofdr_asc_writer.DatasetMetadata",
        type("DM", (), {"from_phi_raw": staticmethod(lambda f: type("M", (), {"calibration": _C()})())}),
    )
    monkeypatch.setattr(
        "tof_sims_studio.validation.tofdr_asc_writer.find_phi_frame_trailer_windows",
        lambda raw_path: (),
    )

    from tof_sims_studio.validation.tofdr_asc_writer import write_tofdr_asc

    out = tmp_path / "out.asc"
    export = write_tofdr_asc(Path("fake.raw"), out)
    assert isinstance(export, TofDrAscExport)
    assert export.channel_rows == 2
    assert export.total_counts == 10
    assert export.time_per_channel_psec == 50
    # mass range: ch10*50=500 -> 5e-4 ; ch20*50=1000 -> 1e-3
    assert abs(export.mass_range_da[0] - 5e-4) < 1e-12
    assert abs(export.mass_range_da[1] - 1e-3) < 1e-12


def test_missing_calibration_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "tof_sims_studio.core.io.phi_raw_reader.PhiRawReader",
        lambda: type("FR", (), {"read_header": lambda self, p: {"Time Per Channel (pSec)": "100"}})(),
    )
    monkeypatch.setattr(
        "tof_sims_studio.validation.tofdr_asc_writer.DatasetMetadata",
        type("DM", (), {"from_phi_raw": staticmethod(lambda f: type("M", (), {"calibration": None})())}),
    )
    from tof_sims_studio.validation.tofdr_asc_writer import write_tofdr_asc

    with pytest.raises(ValueError, match="calibration"):
        write_tofdr_asc(Path("fake.raw"), tmp_path / "out.asc")


# --- Self round-trip: write from RAW, read back via compare_raw_to_tofdr_asc ---


@pytest.mark.slow
def test_write_then_compare_round_trips_009(sample_raw_small, tmp_path):
    """Studio-written ASC read back by the independent comparison: exact match."""
    from tof_sims_studio.validation import compare_raw_to_tofdr_asc, write_tofdr_asc

    asc_out = tmp_path / f"{sample_raw_small.stem}~pb1.asc"
    export = write_tofdr_asc(sample_raw_small, asc_out)
    assert export.channel_rows > 0
    assert export.total_counts > 0
    result = compare_raw_to_tofdr_asc(sample_raw_small, asc_out)
    assert result.counts_match_exactly
    assert result.mass_error_max_abs_da < 1e-6


@pytest.mark.slow
def test_write_then_compare_round_trips_003(project_root, tmp_path):
    from tof_sims_studio.validation import compare_raw_to_tofdr_asc, write_tofdr_asc

    raw_path = project_root / "Examples" / "003_Pos_1_#20260609.raw"
    if not raw_path.exists():
        pytest.skip("003 RAW not found")
    asc_out = tmp_path / f"{raw_path.stem}~pb1.asc"
    export = write_tofdr_asc(raw_path, asc_out)
    assert export.channel_rows > 0
    result = compare_raw_to_tofdr_asc(raw_path, asc_out)
    assert result.counts_match_exactly
    assert result.mass_error_max_abs_da < 1e-6


@pytest.mark.slow
def test_write_then_compare_round_trips_008(sample_raw_large, tmp_path):
    from tof_sims_studio.validation import compare_raw_to_tofdr_asc, write_tofdr_asc

    asc_out = tmp_path / f"{sample_raw_large.stem}~pb1.asc"
    export = write_tofdr_asc(sample_raw_large, asc_out)
    assert export.channel_rows > 0
    result = compare_raw_to_tofdr_asc(sample_raw_large, asc_out)
    assert result.counts_match_exactly
    assert result.mass_error_max_abs_da < 1e-6


# --- Vendor parity: studio-written ASC vs. real TOF-DR export ---
#
# The vendor export is windowed to its acquisition mass range (e.g. 2-150 Da);
# studio emits every non-zero channel (0-208 Da). So studio is a SUPERSET of
# the vendor export, never a subset. The correctness contract is:
#   (1) every vendor channel is present in the studio export, and
#   (2) counts AND masses match exactly on every vendor channel.
# Studio's extra channels (outside the vendor window) are not a defect.


@pytest.mark.slow
def test_studio_asc_matches_vendor_export_009(sample_raw_small, tmp_path):
    from tof_sims_studio.validation import write_tofdr_asc
    from tof_sims_studio.validation.tofdr_asc_compare import _read_asc_counts

    vendor_asc = _asc_for_raw(sample_raw_small)
    if not vendor_asc.exists():
        pytest.skip("Vendor ASC export not found")
    studio_asc = tmp_path / "studio.asc"
    write_tofdr_asc(sample_raw_small, studio_asc)

    vendor_counts, vendor_masses = _read_asc_counts(vendor_asc)
    studio_counts, studio_masses = _read_asc_counts(studio_asc)

    # Studio must be a superset of the vendor export.
    assert set(vendor_counts) <= set(studio_counts)
    # On every vendor channel, counts match exactly.
    for ch in vendor_counts:
        assert studio_counts[ch] == vendor_counts[ch]
        assert abs(vendor_masses[ch] - studio_masses[ch]) < 1e-6


@pytest.mark.slow
def test_studio_asc_matches_vendor_export_003(project_root, tmp_path):
    from tof_sims_studio.validation import write_tofdr_asc
    from tof_sims_studio.validation.tofdr_asc_compare import _read_asc_counts

    raw_path = project_root / "Examples" / "003_Pos_1_#20260609.raw"
    vendor_asc = _asc_for_raw(raw_path)
    if not raw_path.exists() or not vendor_asc.exists():
        pytest.skip("003 RAW/ASC pair not found")
    studio_asc = tmp_path / "studio.asc"
    write_tofdr_asc(raw_path, studio_asc)

    vendor_counts, vendor_masses = _read_asc_counts(vendor_asc)
    studio_counts, studio_masses = _read_asc_counts(studio_asc)

    assert set(vendor_counts) <= set(studio_counts)
    for ch in vendor_counts:
        assert studio_counts[ch] == vendor_counts[ch]
        assert abs(vendor_masses[ch] - studio_masses[ch]) < 1e-6


@pytest.mark.slow
def test_studio_asc_matches_vendor_export_008(sample_raw_large, tmp_path):
    from tof_sims_studio.validation import write_tofdr_asc
    from tof_sims_studio.validation.tofdr_asc_compare import _read_asc_counts

    vendor_asc = _asc_for_raw(sample_raw_large)
    if not vendor_asc.exists():
        pytest.skip("Vendor ASC export not found")
    studio_asc = tmp_path / "studio.asc"
    write_tofdr_asc(sample_raw_large, studio_asc)

    vendor_counts, vendor_masses = _read_asc_counts(vendor_asc)
    studio_counts, studio_masses = _read_asc_counts(studio_asc)

    assert set(vendor_counts) <= set(studio_counts)
    for ch in vendor_counts:
        assert studio_counts[ch] == vendor_counts[ch]
        assert abs(vendor_masses[ch] - studio_masses[ch]) < 1e-6


# --- Additional edge-case unit tests (no RAW dependency) ---


def test_empty_channel_set_writes_empty_file(monkeypatch, tmp_path):
    """A RAW with no valid ion events yields an empty ASC file."""
    monkeypatch.setattr(
        "tof_sims_studio.validation.tofdr_asc_writer._bin_raw_into_channels",
        lambda raw_path, **kw: ({}, 0, 0),
    )

    class _C:
        def time_to_mass(self, t):
            return float(t) * 1e-6

    monkeypatch.setattr(
        "tof_sims_studio.core.io.phi_raw_reader.PhiRawReader",
        lambda: type("FR", (), {"read_header": lambda self, p: {"Time Per Channel (pSec)": "100"}})(),
    )
    monkeypatch.setattr(
        "tof_sims_studio.validation.tofdr_asc_writer.DatasetMetadata",
        type("DM", (), {"from_phi_raw": staticmethod(lambda f: type("M", (), {"calibration": _C()})())}),
    )
    monkeypatch.setattr(
        "tof_sims_studio.validation.tofdr_asc_writer.find_phi_frame_trailer_windows",
        lambda raw_path: (),
    )

    from tof_sims_studio.validation.tofdr_asc_writer import write_tofdr_asc

    out = tmp_path / "empty.asc"
    export = write_tofdr_asc(Path("fake.raw"), out)
    assert export.channel_rows == 0
    assert export.total_counts == 0
    assert export.mass_range_da == (0.0, 0.0)
    assert out.read_text(encoding="utf-8") == ""


def test_write_creates_nested_output_directory(monkeypatch, tmp_path):
    """Writing into a not-yet-existing nested path creates the directories."""
    monkeypatch.setattr(
        "tof_sims_studio.validation.tofdr_asc_writer._bin_raw_into_channels",
        lambda raw_path, **kw: ({5: 2}, 10, 2),
    )

    class _C:
        def time_to_mass(self, t):
            return float(t) * 1e-6

    monkeypatch.setattr(
        "tof_sims_studio.core.io.phi_raw_reader.PhiRawReader",
        lambda: type("FR", (), {"read_header": lambda self, p: {"Time Per Channel (pSec)": "100"}})(),
    )
    monkeypatch.setattr(
        "tof_sims_studio.validation.tofdr_asc_writer.DatasetMetadata",
        type("DM", (), {"from_phi_raw": staticmethod(lambda f: type("M", (), {"calibration": _C()})())}),
    )
    monkeypatch.setattr(
        "tof_sims_studio.validation.tofdr_asc_writer.find_phi_frame_trailer_windows",
        lambda raw_path: (),
    )

    from tof_sims_studio.validation.tofdr_asc_writer import write_tofdr_asc

    nested = tmp_path / "a" / "b" / "c" / "out.asc"
    export = write_tofdr_asc(Path("fake.raw"), nested)
    assert nested.exists()
    assert export.channel_rows == 1
