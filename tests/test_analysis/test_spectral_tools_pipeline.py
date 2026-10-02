"""Deterministic formula evidence, bounded resources and real CAS matching."""
from functools import partial
import json

import numpy as np
import pytest

from tof_sims_studio.core.annotation.formula import formula_mass
from tof_sims_studio.core.annotation import tofdr_reference
from tof_sims_studio.core.annotation.tools import compound_id_matches
from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.pipeline import spectral_tools as module


@pytest.fixture
def reference_library(tmp_path, monkeypatch):
    spectra, structures = tmp_path / "CdbSpectra", tmp_path / "Structures"
    spectra.mkdir()
    structures.mkdir()
    for name, polarity, signal in (("POS", "+", "6 -2 100 80 -2"),
                                   ("NEG", "-", "6 -2 100 80 -2")):
        (spectra / f"{name}.cas").write_text("\n".join([
            "SOFH", f"Technique: {polarity}ToFSIMS", "FileType: SPECTRUM",
            f"AcqFilename: {name}", f"Comment: {name} synthetic reference", "Calibrated: yes",
            "DataType: ASCII", "StartFlightTime: 0.000000000", "StopFlightTime: 0.005000000",
            "Mass/Time: 1.0", "MassOffset: 0.0", "SpectralRegDef: 0 Total 6 0.0 5.0 0.0 25.0",
            "HeaderSize: 128", "EOFH", signal,
        ]), encoding="utf-8")
    index = partial(tofdr_reference.load_reference_library_index, spectra_dir=spectra, structures_dir=structures)
    monkeypatch.setattr(tofdr_reference, "load_reference_library_index", index)
    monkeypatch.setattr(module, "load_reference_library_index", index)
    monkeypatch.setattr(module, "compound_id_matches", partial(
        compound_id_matches, spectra_dir=spectra, structures_dir=structures,
    ))
    return spectra, structures


def test_formula_matches_shared_neutral_mass_and_publishes_bounded_evidence():
    result = module.calculate_formula(" Ga ")
    assert result["formula"] == "Ga" and result["composition"] == {"Ga": 1}
    assert result["exact_mass"] == formula_mass("Ga")
    assert result["markers"][0]["mass"] == formula_mass("Ga")
    assert result["markers"][-1]["mass"] == pytest.approx(70.9246, abs=0.002)
    assert result["mass_convention"] == "neutral_monoisotopic"
    assert result["provenance"]["electron_mass_correction"] is False
    assert result["warnings"][0]["code"] == "isotope_truncated"
    assert result["isotope_limits"] == {"max_delta_da": 2.2, "max_satellites": 8, "delta_bin_da": .0005}
    assert len(result["operation_record"]["evidence_rows"]) == len(result["markers"])
    json.dumps(result, allow_nan=False)


def test_absent_isotope_elements_are_named_and_not_claimed_as_complete(monkeypatch):
    monkeypatch.setattr(module, "load_isotope_table", lambda: {"C": ()})
    result = module.calculate_formula("C2H5O")
    warning = next(w for w in result["warnings"] if w["code"] == "isotope_elements_missing")
    assert warning["details"]["elements"] == ["H", "O"]


@pytest.mark.parametrize("formula,code", [
    ("", "formula_required"), ("   ", "formula_required"), ("C" * 161, "formula_too_long"),
    ("C0C", "formula_atom_count"), ("C0", "formula_atom_count"), ("C513", "formula_atom_count"),
    ("C256H257", "formula_atom_count"), ("C9999999999999999999999999999", "formula_atom_count"),
    ("Ga+", "formula_invalid"), ("13C", "formula_invalid"), ("(CH2)2", "formula_invalid"),
    ("Zz", "formula_invalid"), ("<img>", "formula_invalid"),
])
def test_formula_invalid_or_excessive_rejected_before_kernel(monkeypatch, formula, code):
    monkeypatch.setattr(module, "mass_calculator", lambda *_: pytest.fail("must validate before kernel"))
    with pytest.raises(module.SpectralToolError) as caught:
        module.calculate_formula(formula)
    assert caught.value.code == code


@pytest.mark.parametrize("threshold", [True, 0, -1, .0001, 1.1, np.nan, np.inf, "0.1"])
def test_threshold_validation(threshold):
    with pytest.raises(module.SpectralToolError, match="isotope_threshold"):
        module.calculate_formula("Ga", threshold)


def test_threshold_filter_retains_theoretical_base():
    assert len(module.calculate_formula("Ga", 1)["markers"]) == 1


@pytest.mark.parametrize("polarity,expected", [("Positive", "POS"), ("Negative", "NEG")])
def test_real_cas_match_polarity_audit_and_preservation(reference_library, polarity, expected):
    axis, counts = np.array([0., 1, 4, 9, 16, 25]), np.array([0., 0, 90, 70, 0, 0])
    originals = axis.copy(), counts.copy()
    payload = module.run_compound_matching(axis, counts, polarity=polarity,
                                           source_path="synthetic.raw", source_kind="annotation", calibrated=True)
    assert payload["status"] == "matched"
    assert [item["identifier"] for item in payload["matches"]] == [expected]
    assert payload["matches"][0]["matched_peak_count"] == 2
    assert payload["matches"][0]["score"] > .99
    assert payload["source"]["total_counts"] == 160
    assert len(payload["source"]["mass_axis_sha256"]) == 64
    assert len(payload["source"]["intensity_sha256"]) == 64
    assert payload["parameters"]["effective_tolerance_da"] == 0.25
    assert payload["provenance"]["resampled"] is False
    assert payload["operation_record"]["results"]["source"] == payload["source"]
    np.testing.assert_array_equal(axis, originals[0])
    np.testing.assert_array_equal(counts, originals[1])
    assert axis.flags.writeable and counts.flags.writeable
    json.dumps(payload, allow_nan=False)


def test_no_matches_and_missing_library_are_distinct(reference_library, monkeypatch):
    axis, counts = np.array([0., 1]), np.zeros(2)
    assert module.run_compound_matching(axis, counts, polarity="Positive")["status"] == "no_matches"
    monkeypatch.setattr(module, "reference_library_summary", lambda: {"available": False, "status": "missing"})
    monkeypatch.setattr(module, "compound_id_matches", lambda *_a, **_k: pytest.fail("missing library must not match"))
    result = module.run_compound_matching(axis, counts, polarity="Positive")
    assert result["status"] == "library_unavailable" and result["matches"] == []
    assert result["warnings"][0]["code"] == "reference_library_unavailable"


def _broken_reference(spectra, name="BROKEN", polarity="+"):
    path = spectra / f"{name}.cas"
    path.write_text(f"SOFH\nTechnique: {polarity}ToFSIMS\nAcqFilename: {name}\nDataType: ASCII\nEOFH\n", encoding="utf-8")
    return path


def test_real_empty_body_library_is_unavailable_instead_of_a_scientific_no_match(reference_library):
    spectra, _ = reference_library
    (spectra / "POS.cas").unlink()
    broken = _broken_reference(spectra)
    result = module.run_compound_matching([1., 2., 3.], [10., 20., 30.], polarity="Positive")
    assert result["status"] == "library_unavailable"
    assert result["matches"] == [] and not result["library"]["available"]
    assert result["library"]["status"] == "no_searchable_spectra"
    inspection = result["library"]["inspection"]
    assert inspection["indexed_count"] == 2 and inspection["eligible_count"] == 1
    assert inspection["decoded_count"] == inspection["searchable_count"] == 0
    assert inspection["failed_count"] == 1
    assert inspection["failures"][0]["path"] == str(broken)
    assert "reference_library_unusable" in [w["code"] for w in result["warnings"]]
    assert "reference_no_matches" not in [w["code"] for w in result["warnings"]]


def test_partial_decode_failure_retains_valid_match_with_incomplete_library_evidence(reference_library):
    spectra, _ = reference_library
    broken = _broken_reference(spectra)
    _broken_reference(spectra, "OTHER_POLARITY", polarity="-")
    result = module.run_compound_matching([0., 1., 4., 9., 16., 25.], [0., 0., 90., 70., 0., 0.], polarity="Positive")
    assert result["status"] == "matched" and result["matches"][0]["identifier"] == "POS"
    assert result["library"]["status"] == "spectra_partially_decodable"
    inspection = result["library"]["inspection"]
    assert inspection["indexed_count"] == 4 and inspection["eligible_count"] == 2
    assert inspection["searchable_count"] == inspection["decoded_count"] == inspection["failed_count"] == 1
    assert len(inspection["failures"]) == 1 and inspection["failures"][0]["path"] == str(broken)
    assert 0 < len(inspection["failures"][0]["reason"]) <= 500
    assert inspection["source_directories"] == [str(spectra)]
    assert inspection["searchable_peak_mass_range_da"] == [4., 9.]
    assert "reference_library_incomplete" in [w["code"] for w in result["warnings"]]
    assert result["operation_record"]["results"]["library"] == result["library"]
    json.dumps(result, allow_nan=False)


def test_valid_zero_signal_library_is_distinguished_from_failed_decode(reference_library):
    spectra, _ = reference_library
    path = spectra / "POS.cas"
    path.write_text(path.read_text(encoding="utf-8").replace("6 -2 100 80 -2", "6 -6"), encoding="utf-8")
    result = module.run_compound_matching([1., 2.], [5., 10.], polarity="Positive")
    assert result["status"] == "library_unavailable"
    inspection = result["library"]["inspection"]
    assert inspection["decoded_count"] == inspection["empty_count"] == 1
    assert inspection["failed_count"] == inspection["searchable_count"] == 0
    assert inspection["failures"] == []


def test_missing_requested_polarity_is_unavailable_and_unmarked_references_are_included(reference_library):
    spectra, _ = reference_library
    (spectra / "POS.cas").unlink()
    _broken_reference(spectra, "UNMARKED", polarity="")
    result = module.run_compound_matching([1., 2.], [5., 10.], polarity="Positive")
    inspection = result["library"]["inspection"]
    assert result["status"] == "library_unavailable"
    assert inspection["indexed_count"] == 2 and inspection["eligible_count"] == 1
    assert inspection["failed_count"] == 1 and inspection["unmarked_polarity_included"]


def test_library_failure_details_are_bounded_and_counts_remain_complete(reference_library):
    spectra, _ = reference_library
    for index in range(module.MAX_LIBRARY_FAILURE_DETAILS + 3):
        _broken_reference(spectra, f"BROKEN_{index:02}")
    inspection = module.inspect_reference_library("Positive")
    assert inspection["failed_count"] == module.MAX_LIBRARY_FAILURE_DETAILS + 3
    assert len(inspection["failures"]) == module.MAX_LIBRARY_FAILURE_DETAILS
    assert inspection["failures_omitted"] == 3
    assert inspection["searchable_count"] == 1


def test_library_inspection_checks_cancellation_between_files(reference_library):
    spectra, _ = reference_library
    _broken_reference(spectra)
    completed = []
    with pytest.raises(AnalysisCancelled):
        module.inspect_reference_library("Positive", should_cancel=lambda: bool(completed),
            progress_cb=lambda value, _message: completed.append(value))
    assert len(completed) == 1


def test_healthy_cached_references_are_not_decoded_again(reference_library, monkeypatch):
    # First inspection populates the shared matcher cache using actual CAS data.
    assert module.inspect_reference_library("Positive")["searchable_count"] == 1
    monkeypatch.setattr(module, "decode_cas_ascii_spectrum", lambda *_: pytest.fail("healthy cache must not decode twice"))
    assert module.inspect_reference_library("Positive")["searchable_count"] == 1


@pytest.mark.parametrize("axis,counts,code", [
    ([], [], "spectrum_invalid"), ([1, 2], [1], "spectrum_invalid"),
    ([[1]], [[1]], "spectrum_invalid"), ([1, 1], [1, 2], "spectrum_axis_invalid"),
    ([2, 1], [1, 2], "spectrum_axis_invalid"), ([1, np.nan], [1, 2], "spectrum_axis_invalid"),
    ([-1, 1], [1, 2], "spectrum_axis_invalid"), ([1, 2], [1, -2], "spectrum_counts_invalid"),
    ([1, 2], [1, np.inf], "spectrum_counts_invalid"),
])
def test_snapshot_rejects_invalid_spectrum(axis, counts, code):
    with pytest.raises(module.SpectralToolError) as caught:
        module.snapshot_spectrum(axis, counts)
    assert caught.value.code == code


def test_snapshot_is_detached_and_read_only_and_has_resource_bound(monkeypatch):
    source = np.array([1., 2.])
    axis, counts = module.snapshot_spectrum(source, source)
    source[0] = 99
    assert axis.tolist() == counts.tolist() == [1., 2.]
    assert not axis.flags.writeable and not counts.flags.writeable
    monkeypatch.setattr(module, "MAX_SPECTRUM_BINS", 1)
    with pytest.raises(module.SpectralToolError, match="spectrum_too_large"):
        module.snapshot_spectrum([1., 2.], [1., 2.])


@pytest.mark.parametrize("polarity", ["", "Unknown", None, "mixed", "pos accidentally"])
def test_unknown_polarity_cannot_default_to_positive(polarity):
    with pytest.raises(module.SpectralToolError, match="polarity_unknown"):
        module.run_compound_matching([1.], [1.], polarity=polarity)


@pytest.mark.parametrize("top_n,tolerance", [(0, None), (21, None), (True, None), (1, True), (1, -1), (1, np.inf)])
def test_match_parameter_bounds(top_n, tolerance):
    with pytest.raises(module.SpectralToolError):
        module.validate_matching_parameters(top_n, tolerance)
