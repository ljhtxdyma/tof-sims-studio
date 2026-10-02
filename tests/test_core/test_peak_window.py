"""TOF-DR-style peak integration windows, RSF and output flags (P0 model)."""
from __future__ import annotations

import json
import math

import pytest

from tof_sims_studio.core.peaklist import (
    PEAKLIST_SCHEMA_VERSION,
    Peak,
    PeakList,
    peak_window_from_mapping,
)


def _peak(**overrides) -> Peak:
    base = dict(
        peak_id=1,
        mass=118.055,
        apex_mass=118.055,
        intensity=32010.0,
        area=32010.0,
        fwhm_da=0.050,
        resolution=2343.0,
        snr=40.0,
    )
    base.update(overrides)
    return Peak(**base)


def test_explicit_window_wins_over_derived():
    # The vendor m/z 118 window from the TOF-DR peak panel screenshot.
    peak = _peak(lo_mass=117.997, hi_mass=118.133)

    lo, hi = peak.integration_window()
    assert lo == pytest.approx(117.997)
    assert hi == pytest.approx(118.133)
    center, half = peak.window_as_mass_tolerance()
    assert center == pytest.approx(118.065)
    assert half == pytest.approx(0.068)


def test_derived_window_uses_apex_plus_minus_one_and_half_fwhm():
    peak = _peak()

    lo, hi = peak.integration_window()
    assert lo == pytest.approx(118.055 - 0.075)
    assert hi == pytest.approx(118.055 + 0.075)
    # Derived windows never pretend to be analyst decisions.
    assert peak.lo_mass is None and peak.hi_mass is None


def test_derived_window_has_five_mda_floor():
    peak = _peak(fwhm_da=0.001)

    lo, hi = peak.integration_window()
    assert (hi - lo) / 2 == pytest.approx(0.005)


def test_one_sided_or_inverted_window_falls_back_to_derived():
    for peak in (_peak(lo_mass=118.0), _peak(lo_mass=119.0, hi_mass=118.0)):
        lo, hi = peak.integration_window()
        assert lo == pytest.approx(117.98)
        assert hi == pytest.approx(118.13)


def test_v1_peaklist_json_loads_with_defaults(tmp_path):
    v1 = {
        "peaks": [
            {
                "peak_id": 1,
                "mass": 24.0,
                "apex_mass": 24.0,
                "intensity": 12590.0,
                "area": 12590.0,
                "fwhm_da": 0.03,
                "resolution": 800.0,
                "snr": 25.0,
                "formula": "C2",
                "ion_label": "C2-",
                "confidence": "A",
                "mass_error_ppm": 5.0,
                "candidates": [["C2-", "A", 5.0]],
                "provenance": "auto",
                "status": "assigned",
                "locked": False,
            }
        ]
    }
    path = tmp_path / "peaks.json"
    path.write_text(json.dumps(v1), encoding="utf-8")

    loaded = PeakList.load(path)

    peak = loaded.peaks[0]
    assert peak.lo_mass is None and peak.hi_mass is None
    assert peak.rsf == 1.0
    assert peak.use_imaging and peak.use_profiling and peak.use_volume
    assert peak.species_color == ""
    lo, hi = peak.integration_window()
    assert lo == pytest.approx(24.0 - 0.045)
    assert hi == pytest.approx(24.0 + 0.045)


def test_saved_peaklist_declares_schema_version(tmp_path):
    path = tmp_path / "peaks.json"
    PeakList([_peak(lo_mass=117.997, hi_mass=118.133, rsf=0.5)]).save(path)

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema_version"] == PEAKLIST_SCHEMA_VERSION
    reloaded = PeakList.load(path).peaks[0]
    lo, hi = reloaded.integration_window()
    assert lo == pytest.approx(117.997) and hi == pytest.approx(118.133)
    assert reloaded.rsf == 0.5


def test_peaklist_csv_exports_window_and_rsf(tmp_path):
    path = tmp_path / "peaks.csv"
    PeakList([_peak(lo_mass=117.997, hi_mass=118.133)]).to_csv(path)

    header = path.read_text(encoding="utf-8").splitlines()[0]
    assert "lo_mass" in header and "hi_mass" in header and "rsf" in header


def test_peak_window_from_mapping_policies():
    # Explicit window.
    lo, hi = peak_window_from_mapping({"lo_mass": 117.997, "hi_mass": 118.133})
    assert lo == pytest.approx(117.997) and hi == pytest.approx(118.133)
    # FWHM-derived.
    lo, hi = peak_window_from_mapping({"mass": 63.023, "fwhm_da": 0.04})
    assert (hi - lo) / 2 == pytest.approx(0.06)
    # peak_search-style payloads use the "fwhm" key.
    lo, hi = peak_window_from_mapping({"mass": 63.023, "fwhm": 0.04})
    assert (hi - lo) / 2 == pytest.approx(0.06)
    # No window information -> None (caller keeps its legacy tolerance).
    assert peak_window_from_mapping({"mass": 63.023}) is None
    assert peak_window_from_mapping({"mass": 63.023, "fwhm_da": 0.0}) is None


def test_manual_peak_defaults_and_flags_roundtrip():
    pl = PeakList()
    peak = pl.add_manual_peak(49.0078, intensity=11227.0)
    peak.rsf = 2.5
    peak.use_volume = False
    peak.species_color = "Green"

    restored = PeakList.from_dict(pl.to_dict()).peaks[0]
    assert restored.rsf == 2.5
    assert restored.use_volume is False
    assert restored.species_color == "Green"
    assert math.isfinite(restored.integration_window()[0])
