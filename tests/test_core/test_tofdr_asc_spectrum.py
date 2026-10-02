"""Reading a TOF-DR per-channel ASC export into an analysable spectrum."""
from __future__ import annotations

import numpy as np
import pytest

from tof_sims_studio.core.io.tofdr_asc_spectrum import read_tofdr_asc_spectrum


def _write_asc(path, rows) -> None:
    path.write_text(
        "".join(f"{ch:8d},{mass:15.7f},{counts:7d}\n" for ch, mass, counts in rows),
        encoding="ascii",
    )


def _sparse_peak(channel0, centre, width, height, n=41):
    """A Gaussian sampled only where it has counts -- the ASC's sparse form."""
    offsets = np.linspace(-3.0, 3.0, n)
    masses = centre + offsets * width
    counts = np.rint(height * np.exp(-0.5 * (offsets / 1.0) ** 2)).astype(int)
    return [
        (channel0 + i, float(m), int(c))
        for i, (m, c) in enumerate(zip(masses, counts))
        if c > 0
    ]


class TestReadTofDrAscSpectrum:
    def test_preserves_total_counts_and_reports_geometry(self, tmp_path):
        rows = _sparse_peak(10_000, 27.0229, 0.004, 500)
        rows += _sparse_peak(20_000, 41.0386, 0.005, 900)
        path = tmp_path / "sample_Pos_1~pb1.asc"
        _write_asc(path, rows)

        spectrum = read_tofdr_asc_spectrum(path)

        assert spectrum.total_counts == sum(count for _ch, _m, count in rows)
        assert spectrum.n_channels == len(rows)
        assert spectrum.intensity.sum() == pytest.approx(spectrum.total_counts)
        assert spectrum.mass_axis.size == spectrum.intensity.size
        # The grid must be monotonic; peak detection assumes an ordered axis.
        assert np.all(np.diff(spectrum.mass_axis) > 0)

    def test_places_counts_at_the_right_masses(self, tmp_path):
        path = tmp_path / "sample_Neg_1~pb1.asc"
        _write_asc(path, _sparse_peak(10_000, 41.0386, 0.005, 900))

        spectrum = read_tofdr_asc_spectrum(path)

        apex = float(spectrum.mass_axis[int(np.argmax(spectrum.intensity))])
        assert apex == pytest.approx(41.0386, abs=0.002)

    def test_rejects_a_nominal_mass_export(self, tmp_path):
        # One integer row per m/z: already an integrated histogram, so re-binning
        # it would invent resolution the file does not have.
        rows = [(i, float(i), 10 * i) for i in range(1, 40)]
        path = tmp_path / "nominal_Pos_1~pb1.asc"
        _write_asc(path, rows)

        with pytest.raises(ValueError, match="nominal-mass"):
            read_tofdr_asc_spectrum(path)

    @pytest.mark.parametrize("n_columns", [2, 4, 5, 6, 7])
    @pytest.mark.parametrize("n_rows", [3, 4, 6])
    def test_rejects_every_wrong_column_count(self, tmp_path, n_columns, n_rows):
        # Checking only that the total token count divides by 3 is porous: a
        # 6-column file passes unconditionally, and 2/4/5/7-column files pass
        # whenever the row count divides by 3. The columns are then re-cut across
        # line boundaries and the masses and counts are fabricated outright.
        path = tmp_path / f"wrong{n_columns}c_Pos_1~pb1.asc"
        path.write_text(
            "".join(
                ",".join(f"{row * 10 + col + 1.5:10.4f}" for col in range(n_columns))
                + "\n"
                for row in range(n_rows)
            ),
            encoding="ascii",
        )

        with pytest.raises(ValueError, match=r"fields, expected 3"):
            read_tofdr_asc_spectrum(path)

    def test_rejects_a_non_numeric_row(self, tmp_path):
        path = tmp_path / "text_Pos_1~pb1.asc"
        path.write_text("10000, 41.0386, 900\nchannel, mass, counts\n", encoding="ascii")

        with pytest.raises(ValueError, match="not numeric"):
            read_tofdr_asc_spectrum(path)

    def test_rejects_a_truncated_final_line(self, tmp_path):
        rows = _sparse_peak(10_000, 41.0386, 0.005, 900)
        body = "".join(f"{ch:8d},{m:15.7f},{c:7d}\n" for ch, m, c in rows)
        path = tmp_path / "cut_Pos_1~pb1.asc"
        path.write_text(body + "  12345,   41.9", encoding="ascii")

        with pytest.raises(ValueError, match=r"fields, expected 3"):
            read_tofdr_asc_spectrum(path)

    def test_rejects_a_short_nominal_export(self, tmp_path):
        # The variant guard used to skip files with fewer than 16 rows.
        path = tmp_path / "shortnominal_Pos_1~pb1.asc"
        _write_asc(path, [(i, float(i), 10 * i) for i in range(1, 9)])

        with pytest.raises(ValueError, match="nominal-mass"):
            read_tofdr_asc_spectrum(path)

    def test_reads_a_file_that_carries_a_byte_order_mark(self, tmp_path):
        # Without utf-8-sig the BOM reaches the numeric parser and surfaces as an
        # opaque "unmatched data" error that names neither the file nor the cause.
        rows = _sparse_peak(10_000, 41.0386, 0.005, 900)
        body = "".join(f"{ch:8d},{m:15.7f},{c:7d}\n" for ch, m, c in rows)
        path = tmp_path / "bom_Pos_1~pb1.asc"
        path.write_bytes(b"\xef\xbb\xbf" + body.encode("ascii"))

        spectrum = read_tofdr_asc_spectrum(path)

        assert spectrum.total_counts == sum(c for _ch, _m, c in rows)

    def test_rejects_negative_counts(self, tmp_path):
        # A corrupt row would otherwise quietly subtract from a real peak.
        rows = _sparse_peak(10_000, 41.0386, 0.005, 900)
        rows.append((99_999, 60.0, -5))
        path = tmp_path / "negative_Pos_1~pb1.asc"
        _write_asc(path, rows)

        with pytest.raises(ValueError, match="negative count"):
            read_tofdr_asc_spectrum(path)

    def test_rejects_an_export_with_no_counts(self, tmp_path):
        path = tmp_path / "silent_Pos_1~pb1.asc"
        _write_asc(path, [(i, 40.0 + i * 0.001, 0) for i in range(50)])

        with pytest.raises(ValueError, match="no counts"):
            read_tofdr_asc_spectrum(path)

    def test_reports_the_achieved_bin_width_and_whether_it_was_capped(self, tmp_path):
        path = tmp_path / "narrow_Pos_1~pb1.asc"
        _write_asc(path, _sparse_peak(10_000, 41.0386, 0.005, 900))

        spectrum = read_tofdr_asc_spectrum(path)

        # A narrow range fits inside SqrtMassGrid's ceiling, so nothing is lost.
        assert spectrum.resolution_capped is False
        assert spectrum.bin_width_da > 0

    @pytest.mark.parametrize(
        "stem, expected",
        [
            ("001_Pos_5_Sample~pb1", "Positive"),
            ("002_Neg_5_Sample~pb1", "Negative"),
            ("003_Sample~pb1", None),
            ("004_Pos_Neg_Sample~pb1", None),   # ambiguous: refuse to guess
        ],
    )
    def test_polarity_hint_follows_the_vendor_filename(self, tmp_path, stem, expected):
        path = tmp_path / f"{stem}.asc"
        _write_asc(path, _sparse_peak(10_000, 41.0386, 0.005, 900))

        assert read_tofdr_asc_spectrum(path).polarity_hint == expected
