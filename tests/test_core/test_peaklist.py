"""Tests for the authoritative, human-editable PeakList model."""
import pytest

from tof_sims_studio.core.analysis.peak_detection import DetectedPeak
from tof_sims_studio.core.peaklist import Peak, PeakList, build_peak_list


def _dp(mass, intensity=100.0):
    return DetectedPeak(
        mass=mass, apex_mass=mass, intensity=intensity, area=intensity,
        fwhm_da=0.01, resolution=mass / 0.01, snr=9.0, index=0, left_idx=0, right_idx=1,
    )


class _FakeCandidate:
    def __init__(self, formula, ion_label, confidence, ppm):
        self.formula = formula
        self.ion_label = ion_label
        self.confidence = confidence
        self.mass_error_ppm = ppm


class _FakeAnnotated:
    def __init__(self, candidates):
        self.candidates = tuple(candidates)

    @property
    def best_candidate(self):
        return self.candidates[0] if self.candidates else None


def test_build_unassigned_without_candidates():
    pl = build_peak_list([_dp(50.0)], [_FakeAnnotated([])])
    assert pl.peaks[0].status == "unassigned"
    assert pl.peaks[0].provenance == "auto"


def test_build_assigned_with_best_candidate():
    cand = _FakeCandidate("Ga", "Ga+", "A", 5.0)
    pl = build_peak_list([_dp(68.9256)], [_FakeAnnotated([cand])])
    p = pl.peaks[0]
    assert p.formula == "Ga" and p.ion_label == "Ga+" and p.confidence == "A"
    assert p.status == "assigned"


def test_build_ambiguous_when_two_close_candidates():
    cands = [_FakeCandidate("CO", "CO-", "B", 3.0), _FakeCandidate("N2", "N2-", "B", 4.0)]
    pl = build_peak_list([_dp(28.0)], [_FakeAnnotated(cands)])
    assert pl.peaks[0].status == "ambiguous"


def test_manual_assign_sets_provenance_locked_and_ppm():
    pl = PeakList([Peak(1, 26.982, 26.982, 50, 50, 0.01, 2698, 8)])
    pl.assign(1, "Al")
    p = pl.peaks[0]
    assert p.formula == "Al" and p.provenance == "manual" and p.locked is True
    assert p.status == "assigned" and abs(p.mass_error_ppm) < 500


def test_assign_rejects_unparseable_formula():
    pl = PeakList([Peak(1, 26.982, 26.982, 50, 50, 0.01, 2698, 8)])
    with pytest.raises(ValueError):
        pl.assign(1, "not a formula!!")


def test_add_and_remove_manual_peak():
    pl = PeakList([])
    p = pl.add_manual_peak(115.0, 10.0)
    assert p.provenance == "manual" and len(pl.peaks) == 1
    pl.remove(p.peak_id)
    assert pl.peaks == []


def test_flag_and_unflag():
    pl = PeakList([Peak(1, 50.0, 50.0, 5, 5, 0.02, 2500, 4)])
    pl.flag(1)
    assert pl.peaks[0].status == "flagged"
    pl.unflag(1)
    assert pl.peaks[0].status == "unassigned"


def test_roundtrip_persistence(tmp_path):
    pl = PeakList([Peak(1, 69.0, 69.0, 9, 9, 0.02, 3450, 12)])
    pl.assign(1, "Ga")
    f = tmp_path / "peaklist.json"
    pl.save(f)
    pl2 = PeakList.load(f)
    assert pl2.peaks[0].formula == "Ga"
    assert pl2.peaks[0].locked is True
    assert pl2.peaks[0].provenance == "manual"


def test_merge_detected_preserves_locked_and_adds_new():
    pl = PeakList([Peak(1, 69.0, 69.0, 9, 9, 0.02, 3450, 12)])
    pl.assign(1, "Ga")
    merged = pl.merge_detected([_dp(69.0), _dp(115.0)])
    assert any(p.formula == "Ga" and p.locked for p in merged.peaks)
    assert any(abs(p.mass - 115.0) < 1e-6 for p in merged.peaks)


def test_unassigned_and_ambiguous_filters():
    pl = PeakList([
        Peak(1, 10, 10, 1, 1, 0.01, 1000, 3, status="assigned"),
        Peak(2, 20, 20, 1, 1, 0.01, 2000, 3, status="unassigned"),
        Peak(3, 30, 30, 1, 1, 0.01, 3000, 3, status="ambiguous"),
    ])
    assert [p.peak_id for p in pl.unassigned()] == [2]
    assert [p.peak_id for p in pl.ambiguous()] == [3]


def test_to_csv(tmp_path):
    pl = PeakList([Peak(1, 69.0, 69.0, 9, 9, 0.02, 3450, 12, formula="Ga", status="assigned")])
    f = tmp_path / "peaks.csv"
    pl.to_csv(f)
    text = f.read_text(encoding="utf-8")
    assert "Ga" in text and "69" in text
