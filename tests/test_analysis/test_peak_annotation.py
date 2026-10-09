import csv
import json

import numpy as np
import pytest

from tof_sims_studio.core.annotation.formula import (
    annotate_peaks,
    estimate_mass_tolerance_da,
    formula_mass,
)
from tof_sims_studio.core.annotation.isotopes import (
    isotope_markers,
    isotope_table_source,
    load_isotope_table,
)
from tof_sims_studio.core.annotation.tofdr_learning import (
    learning_asset_summary,
    load_mass_feature_windows,
    load_model_inventory,
)
from tof_sims_studio.core.annotation.tofdr_fragments import (
    load_tofdr_fragment_table,
    query_tofdr_fragments,
)
from tof_sims_studio.core.annotation.tofdr_reference import (
    decode_cas_ascii_spectrum,
    load_reference_library_index,
    match_reference_spectra,
)
from tof_sims_studio.pipeline.peak_annotation import (
    _apply_lock_mass_calibration,
    _parabolic_apex_mass,
    write_peak_annotation_artifacts,
)


def test_ransac_sqrt_calibration_rejects_mismatched_anchors():
    """Robust consensus must keep the lock masses that agree on one calibration
    line and reject anchors mismatched to nearby peaks (e.g. inorganic locks
    grabbing organic peaks ~50-90 mDa away in an organic sample)."""
    from tof_sims_studio.pipeline.peak_annotation import _ransac_sqrt_calibration

    exact = np.array([12.0, 16.0, 27.0, 41.0, 55.0, 39.0, 71.0])
    observed = exact.copy()
    observed[5] += 0.05  # a mismatched anchor (39.00 -> 39.05)
    observed[6] += 0.09  # another mismatched anchor (71.00 -> 71.09)

    result = _ransac_sqrt_calibration(observed, exact, ppm_tol=40.0)
    assert result is not None
    slope, intercept, mask = result
    assert int(mask.sum()) == 5
    assert not bool(mask[5]) and not bool(mask[6])
    assert 0.95 <= slope <= 1.05


def test_choose_annotation_mass_bins_keeps_target_resolution_for_wide_range():
    """A wide mass range must still reach the ~5 mDa target bin width.

    Regression: a 75k bin cap forced ~25 mDa bins on the organic [0, 1850] range,
    making peak centroids too imprecise for lock-mass calibration (RMS ~400 ppm).
    """
    from tof_sims_studio.pipeline.peak_annotation import choose_annotation_mass_bins

    low, high = 0.0, 1850.0
    bins = choose_annotation_mass_bins((low, high))
    bin_width_mda = (high - low) / bins * 1000.0
    assert bin_width_mda <= 6.0


def test_choose_annotation_mass_bins_matches_target_for_narrow_range():
    from tof_sims_studio.pipeline.peak_annotation import choose_annotation_mass_bins

    bins = choose_annotation_mass_bins((2.0, 150.0))
    assert abs(bins - round(148.0 / 0.005)) <= 5


def test_annotate_peaks_prefers_curated_aluminum_ion():
    peak = {"mass": formula_mass("Al"), "intensity": 1000.0, "index": 10}

    annotated = annotate_peaks([peak], polarity="Positive")

    assert annotated[0].best_candidate is not None
    assert annotated[0].best_candidate.formula == "Al"
    assert annotated[0].best_candidate.ion_label == "Al+"
    assert annotated[0].best_candidate.confidence in {"A", "B"}


def test_annotate_peaks_reports_ranked_hcno_candidates():
    measured = formula_mass("C2H5")

    annotated = annotate_peaks(
        [{"mass": measured, "intensity": 500.0, "index": 20}],
        polarity="Positive",
    )

    formulas = [candidate.formula for candidate in annotated[0].candidates]
    assert "C2H5" in formulas
    assert annotated[0].best_candidate is not None
    assert annotated[0].best_candidate.score > 0.7


def test_tofdr_fragment_table_queries_mass_window():
    fragments = load_tofdr_fragment_table()

    assert len(fragments) >= 4000
    matches = query_tofdr_fragments(207.03279, 0.005)
    assert any(fragment.formula == "C5H15O3Si3" for fragment in matches)


def test_tofdr_isotope_table_supports_gallium_pattern():
    table = load_isotope_table()

    assert "Ga" in table
    markers = isotope_markers({"Ga": 1}, min_relative_intensity=0.05)

    assert isotope_table_source() in {
        "local_tofdr_trace_metals_sqlite",
        "packaged_tofdr_trace_metals_sqlite",
        "built_in_common_isotopes",
    }
    assert any(1.99 < marker.delta_mass < 2.01 for marker in markers)


def test_tofdr_learning_assets_are_parsed_as_metadata_not_inference():
    if learning_asset_summary()["status"] == "missing":
        pytest.skip(
            "TOF-DR Learning assets are optional vendor data with no packaged "
            "fallback; this evidence requires the vendor database"
        )
    windows = load_mass_feature_windows()
    models = load_model_inventory()
    summary = learning_asset_summary()

    assert len(windows) >= 700
    assert len(models) == 10
    assert {model.feature_count for model in models} == {46}
    assert all(model.tree_count == 100 for model in models)
    assert summary["status"] == "metadata_verified_feature_mapping_pending"


def test_tofdr_reference_library_indexes_cas_headers_and_structures(tmp_path):
    spectra_dir = tmp_path / "CdbSpectra"
    structures_dir = tmp_path / "Structures"
    spectra_dir.mkdir()
    structures_dir.mkdir()
    (spectra_dir / "ABC123.cas").write_text(
        "\n".join(
            [
                "SOFH",
                "Technique: +ToFSIMS",
                "FileType: SPECTRUM",
                "AcqFilename: ABC123",
                "Comment: Succinic acid on Si wafer",
                "Calibrated: yes",
                "DataType: ASCII",
                "SpectralRegDef: 0 Total 10 0.0 10.0 0.0 10.0",
                "HeaderSize: 128",
                "EOFH",
                "10 1 2 3",
            ]
        ),
        encoding="utf-8",
    )
    (structures_dir / "ABC123.wmf").write_bytes(b"wmf")

    entries = load_reference_library_index(spectra_dir=spectra_dir, structures_dir=structures_dir)

    assert len(entries) == 1
    assert entries[0].identifier == "ABC123"
    assert entries[0].technique == "+ToFSIMS"
    assert entries[0].comment == "Succinic acid on Si wafer"
    assert entries[0].point_count == 10
    assert entries[0].has_structure is True


def test_decode_cas_ascii_spectrum_expands_zero_runs(tmp_path):
    path = tmp_path / "ABC123.cas"
    path.write_text(
        "\n".join(
            [
                "SOFH",
                "Technique: +ToFSIMS",
                "FileType: SPECTRUM",
                "AcqFilename: ABC123",
                "Comment: Demo",
                "Calibrated: yes",
                "DataType: ASCII",
                "StartFlightTime: 0.000000000",
                "StopFlightTime: 0.005000000",
                "Mass/Time: 1.0",
                "MassOffset: 0.0",
                "SpectralRegDef: 0 Total 6 0.0 5.0 0.0 25.0",
                "HeaderSize: 128",
                "EOFH",
                "6 -2 3 4 -1 5",
            ]
        ),
        encoding="utf-8",
    )

    spectrum = decode_cas_ascii_spectrum(path)

    assert spectrum.entry.identifier == "ABC123"
    assert spectrum.intensity.tolist() == [0, 0, 3, 4, 0, 5]
    assert spectrum.mass_axis.tolist() == [0, 1, 4, 9, 16, 25]


def test_match_reference_spectra_ranks_matching_cas_library(tmp_path):
    spectra_dir = tmp_path / "CdbSpectra"
    structures_dir = tmp_path / "Structures"
    spectra_dir.mkdir()
    structures_dir.mkdir()
    for name, comment, intensities in (
        ("MATCH", "matching reference", "6 -2 100 80 -2"),
        ("MISS", "nonmatching reference", "6 80 -5"),
    ):
        (spectra_dir / f"{name}.cas").write_text(
            "\n".join(
                [
                    "SOFH",
                    "Technique: +ToFSIMS",
                    "FileType: SPECTRUM",
                    f"AcqFilename: {name}",
                    f"Comment: {comment}",
                    "Calibrated: yes",
                    "DataType: ASCII",
                    "StartFlightTime: 0.000000000",
                    "StopFlightTime: 0.005000000",
                    "Mass/Time: 1.0",
                    "MassOffset: 0.0",
                    "SpectralRegDef: 0 Total 6 0.0 5.0 0.0 25.0",
                    "HeaderSize: 128",
                    "EOFH",
                    intensities,
                ]
            ),
            encoding="utf-8",
        )

    matches = match_reference_spectra(
        np.array([0, 1, 4, 9, 16, 25], dtype=np.float64),
        np.array([0, 0, 90, 70, 0, 0], dtype=np.float64),
        polarity="Positive",
        spectra_dir=spectra_dir,
        structures_dir=structures_dir,
        top_n_matches=2,
    )

    assert matches
    assert matches[0].identifier == "MATCH"
    assert matches[0].matched_peak_count >= 2
    assert matches[0].score > 0.7


def test_annotate_peaks_uses_tofdr_fragment_library():
    annotated = annotate_peaks(
        [{"mass": 207.03279, "intensity": 800.0, "index": 30}],
        polarity="Positive",
        tolerance_da=0.005,
    )

    candidates = {candidate.formula: candidate for candidate in annotated[0].candidates}
    assert "C5H15O3Si3" in candidates
    assert candidates["C5H15O3Si3"].source == "tofdr_fragment_library"
    assert candidates["C5H15O3Si3"].confidence in {"A", "B"}


def test_annotate_peaks_generates_inorganic_oxide_cluster_candidates():
    measured = formula_mass("Al3O5")

    annotated = annotate_peaks(
        [{"mass": measured, "intensity": 700.0, "index": 40}],
        polarity="Positive",
        tolerance_da=0.005,
        max_candidates_per_peak=10,
    )

    candidates = {candidate.formula: candidate for candidate in annotated[0].candidates}
    assert "Al3O5" in candidates
    assert candidates["Al3O5"].source == "generated_inorganic_cluster"
    assert candidates["Al3O5"].plausibility == "plausible"
    assert candidates["Al3O5"].confidence in {"A", "B", "C"}


def test_annotate_peaks_scores_isotope_evidence_from_tofdr_table():
    measured = formula_mass("Ga")
    mass_axis = np.linspace(68.5, 71.5, 3001)
    spectrum = np.zeros_like(mass_axis)
    apex_index = int(np.argmin(np.abs(mass_axis - measured)))
    isotope_index = int(np.argmin(np.abs(mass_axis - (measured + 1.999))))
    spectrum[apex_index] = 1000.0
    spectrum[isotope_index] = 660.0

    annotated = annotate_peaks(
        [{"mass": measured, "intensity": 1000.0, "index": apex_index}],
        polarity="Positive",
        mass_axis=mass_axis,
        spectrum=spectrum,
        tolerance_da=0.01,
    )

    best = annotated[0].best_candidate
    assert best is not None
    assert best.formula == "Ga"
    assert best.isotope_score is not None
    assert best.isotope_score > 0.75
    assert "tofdr_isotope_table" in best.evidence_tags
    assert any("TOF-DR isotope table expected markers" in note for note in best.notes)


def test_annotate_peaks_penalizes_missing_strong_isotope_marker():
    measured = formula_mass("Ga")
    mass_axis = np.linspace(68.5, 71.5, 3001)
    spectrum = np.zeros_like(mass_axis)
    apex_index = int(np.argmin(np.abs(mass_axis - measured)))
    spectrum[apex_index] = 1000.0

    annotated = annotate_peaks(
        [{"mass": measured, "intensity": 1000.0, "index": apex_index}],
        polarity="Positive",
        mass_axis=mass_axis,
        spectrum=spectrum,
        tolerance_da=0.01,
    )

    best = annotated[0].best_candidate
    assert best is not None
    assert best.formula == "Ga"
    assert best.isotope_score is not None
    assert best.isotope_score < 0.35
    assert best.confidence != "A"
    assert "isotope_pattern_weak" in best.evidence_tags


def test_annotate_peaks_reports_observed_isotope_pattern_note():
    measured = formula_mass("Ga")
    mass_axis = np.linspace(68.5, 71.5, 3001)
    spectrum = np.zeros_like(mass_axis)
    apex_index = int(np.argmin(np.abs(mass_axis - measured)))
    isotope_index = int(np.argmin(np.abs(mass_axis - (measured + 1.999))))
    spectrum[apex_index] = 1000.0
    spectrum[isotope_index] = 660.0

    annotated = annotate_peaks(
        [{"mass": measured, "intensity": 1000.0, "index": apex_index}],
        polarity="Positive",
        mass_axis=mass_axis,
        spectrum=spectrum,
        tolerance_da=0.01,
    )

    best = annotated[0].best_candidate
    assert best is not None
    assert best.formula == "Ga"
    assert best.isotope_score is not None
    assert best.isotope_score > 0.85
    assert any("Observed isotope pattern" in note for note in best.notes)


def test_annotate_peaks_tolerates_realistic_isotope_ratio_variation():
    measured = formula_mass("Ga")
    mass_axis = np.linspace(68.5, 71.5, 3001)
    spectrum = np.zeros_like(mass_axis)
    apex_index = int(np.argmin(np.abs(mass_axis - measured)))
    isotope_index = int(np.argmin(np.abs(mass_axis - (measured + 1.999))))
    spectrum[apex_index] = 1000.0
    spectrum[isotope_index] = 770.0

    annotated = annotate_peaks(
        [{"mass": measured, "intensity": 1000.0, "index": apex_index}],
        polarity="Positive",
        mass_axis=mass_axis,
        spectrum=spectrum,
        tolerance_da=0.01,
    )

    best = annotated[0].best_candidate
    assert best is not None
    assert best.formula == "Ga"
    assert best.isotope_score is not None
    assert best.isotope_score > 0.7
    assert "isotope_pattern_weak" not in best.evidence_tags


def test_annotate_peaks_treats_strong_isotope_overlap_as_partial_support():
    measured = formula_mass("Ga")
    mass_axis = np.linspace(68.5, 71.5, 3001)
    spectrum = np.zeros_like(mass_axis)
    apex_index = int(np.argmin(np.abs(mass_axis - measured)))
    isotope_index = int(np.argmin(np.abs(mass_axis - (measured + 1.999))))
    spectrum[apex_index] = 1000.0
    spectrum[isotope_index] = 900.0

    annotated = annotate_peaks(
        [{"mass": measured, "intensity": 1000.0, "index": apex_index}],
        polarity="Positive",
        mass_axis=mass_axis,
        spectrum=spectrum,
        tolerance_da=0.01,
    )

    best = annotated[0].best_candidate
    assert best is not None
    assert best.formula == "Ga"
    assert best.isotope_score is not None
    assert best.isotope_score > 0.55
    assert any("1/1 markers matched" in note for note in best.notes)


def test_score_isotope_pattern_extends_envelope_to_m_plus_4():
    from tof_sims_studio.core.annotation.isotope_pattern import score_isotope_pattern

    base = 137.851  # Ga2 monoisotopic (69Ga2)
    mass_axis = np.linspace(135.0, 145.0, 5001)
    spectrum = np.zeros_like(mass_axis)
    # 69Ga2 (M), 69Ga71Ga (M+2), 71Ga2 (M+4) — a dimer envelope reaching M+4
    for mass, height in [(base, 1000.0), (base + 1.999, 1327.0), (base + 3.998, 441.0)]:
        spectrum[int(np.argmin(np.abs(mass_axis - mass)))] = height

    evidence = score_isotope_pattern(
        {"Ga": 2}, base, mass_axis=mass_axis, spectrum=spectrum, tolerance_da=0.02
    )

    assert evidence is not None
    nominal_peaks = {round(point.delta_mass) for point in evidence.points}
    assert 2 in nominal_peaks
    assert 4 in nominal_peaks  # envelope extends past M+2
    assert evidence.score > 0.7


def test_estimate_mass_tolerance_uses_coarse_grid_width():
    axis = np.array([1.0, 1.5, 2.0, 2.5], dtype=np.float64)

    assert estimate_mass_tolerance_da(axis) == 0.5


def test_write_peak_annotation_artifacts_creates_csv_and_qc(tmp_path):
    mass_axis = np.linspace(20.0, 35.0, 3001)
    spectrum = np.zeros_like(mass_axis)
    al_index = int(np.argmin(np.abs(mass_axis - formula_mass("Al"))))
    spectrum[al_index] = 1000.0
    peak = {
        "mass": float(mass_axis[al_index]),
        "centroid_mass": float(mass_axis[al_index]),
        "intensity": 1000.0,
        "index": al_index,
        "snr": 100.0,
        "fwhm": 0.01,
        "area": 10.0,
    }

    artifacts = write_peak_annotation_artifacts(
        tmp_path,
        [peak],
        polarity="Positive",
        mass_axis=mass_axis,
        spectrum=spectrum,
        source="test_spectrum",
    )

    assert artifacts["annotated_peaks"] == "tables/annotated_peaks.csv"
    assert artifacts["tofdr_learning_assets"]["model_count"] >= 0
    assert artifacts["tofdr_reference_library"]["spectra_count"] >= 0
    assert artifacts["reference_spectrum_matches"] == "tables/reference_spectrum_matches.csv"
    assert artifacts["reference_match_count"] >= 0
    assert (tmp_path / "tables/annotated_peaks.csv").exists()
    assert (tmp_path / "tables/formula_candidates.csv").exists()
    assert (tmp_path / "tables/reference_spectrum_matches.csv").exists()
    assert (tmp_path / "qc/peak_annotation.json").exists()

    with (tmp_path / "tables/annotated_peaks.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["best_formula"] == "Al"
    assert "evidence_tags" in rows[0]
    assert "isotope_score" in rows[0]

    qc = json.loads((tmp_path / "qc/peak_annotation.json").read_text(encoding="utf-8"))
    assert qc["method"] == "tof_sims_studio_annotation_v2_tofdr_peak_id"
    assert qc["peak_count"] == 1
    assert qc["isotope_table_source"]
    assert qc["tofdr_learning_assets"]["model_count"] >= 0
    assert qc["tofdr_reference_library"]["spectra_count"] >= 0
    assert "reference_spectrum_matches" in qc

    with (tmp_path / "tables/formula_candidates.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        candidate_rows = list(csv.DictReader(handle))
    assert "evidence_tags" in candidate_rows[0]

    with (tmp_path / "tables/reference_spectrum_matches.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        reference_rows = list(csv.DictReader(handle))
    assert reference_rows == [] or "score" in reference_rows[0]


def test_write_peak_annotation_artifacts_scores_isotopes_on_calibrated_mass_axis(tmp_path):
    shift_da = 0.02
    ga_mass = formula_mass("Ga")
    mass_axis = np.linspace(68.5 + shift_da, 71.5 + shift_da, 3001)
    spectrum = np.zeros_like(mass_axis)
    apex_index = int(np.argmin(np.abs(mass_axis - (ga_mass + shift_da))))
    isotope_index = int(np.argmin(np.abs(mass_axis - (ga_mass + 1.999 + shift_da))))
    spectrum[apex_index] = 1000.0
    spectrum[isotope_index] = 770.0
    peaks = [
        {"mass": formula_mass("N") + shift_da, "intensity": 500.0, "index": 1},
        {"mass": formula_mass("Al") + shift_da, "intensity": 600.0, "index": 2},
        {"mass": ga_mass + shift_da, "intensity": 1000.0, "index": apex_index},
        {"mass": 70.9247 + shift_da, "intensity": 770.0, "index": isotope_index},
    ]

    write_peak_annotation_artifacts(
        tmp_path,
        peaks,
        polarity="Positive",
        mass_axis=mass_axis,
        spectrum=spectrum,
        source="shifted_test_spectrum",
    )

    with (tmp_path / "tables/annotated_peaks.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        rows = list(csv.DictReader(handle))
    ga_row = next(row for row in rows if row["best_formula"] == "Ga")
    assert float(ga_row["isotope_score"]) > 0.7


def test_annotate_total_spectrum_returns_labeled_peaks(sample_raw_small):
    from tof_sims_studio.pipeline.peak_annotation import (
        InteractiveAnnotation,
        annotate_total_spectrum,
    )

    result = annotate_total_spectrum(sample_raw_small, top_n_peaks=8)

    assert isinstance(result, InteractiveAnnotation)
    assert result.mass_axis.size > 100
    assert result.intensity.size == result.mass_axis.size
    assert isinstance(result.peaks, list)
    assert "status" in result.calibration
    if result.peaks:
        peak = result.peaks[0]
        for key in ("mass", "intensity", "ion_label", "confidence", "mass_error_ppm"):
            assert key in peak


def _distort_sqrt_domain(true_mass: float, p_true: float, q_true: float) -> float:
    """Inverse of sqrt(m_true) = p*sqrt(m_obs) + q (a TOF gain/offset miscalibration)."""
    return float(((np.sqrt(true_mass) - q_true) / p_true) ** 2)


def test_sqrt_lock_mass_calibration_corrects_tof_gain_error_to_low_ppm():
    true_masses = [formula_mass(e) for e in ("N", "Al", "Si", "K", "Ga", "In")]
    p_true, q_true = 1.0006, -0.0025
    peaks = [
        {
            "mass": _distort_sqrt_domain(mt, p_true, q_true),
            "centroid_mass": _distort_sqrt_domain(mt, p_true, q_true),
            "intensity": 1000.0 - index,
            "index": index,
        }
        for index, mt in enumerate(true_masses)
    ]

    calibrated, calibration = _apply_lock_mass_calibration(peaks, polarity="Positive")

    assert calibration["status"] == "applied"
    assert calibration["model"] == "linear_sqrt_mass"
    for peak, true_mass in zip(calibrated, true_masses):
        ppm = abs(peak["calibrated_mass"] - true_mass) / true_mass * 1_000_000
        assert ppm < 10.0


def test_lock_mass_calibration_excludes_saturation_outlier():
    named = {
        "N": formula_mass("N"),
        "Al": formula_mass("Al"),
        "Si": formula_mass("Si"),
        "K": formula_mass("K"),
        "Ga": formula_mass("Ga"),
        "In": formula_mass("In"),
    }
    p_true, q_true = 1.0004, -0.0015
    peaks = []
    for index, (name, true_mass) in enumerate(named.items()):
        observed = _distort_sqrt_domain(true_mass, p_true, q_true)
        if name == "Ga":
            observed += 0.030  # detector-saturation style bias on the dominant peak
            intensity = 100000.0
        else:
            intensity = 1000.0
        peaks.append(
            {
                "mass": observed,
                "centroid_mass": observed,
                "intensity": intensity,
                "index": index,
            }
        )

    calibrated, calibration = _apply_lock_mass_calibration(peaks, polarity="Positive")

    assert calibration["status"] == "applied"
    excluded_labels = {entry["label"] for entry in calibration["excluded_locks"]}
    assert any("Ga" in label for label in excluded_labels)
    # The clean anchors still calibrate tightly once the outlier is removed.
    assert calibration["rms_residual_ppm"] < 12.0
    # Every peak (including the excluded one) is still reported with a calibrated
    # mass, so the saturation bias stays visible rather than being hidden.
    ga_peak = calibrated[list(named).index("Ga")]
    assert "calibrated_mass" in ga_peak


def test_two_pass_matcher_rejects_organic_anchor_crossmatch():
    # An inorganic spectrum (Na/Al/Si/K/Ca plus the 41K isotope peak) must NOT let
    # the organic C3H5 lock (41.039) cross-match the nearby 41K peak (40.962). That
    # bias previously skewed the whole sqrt-fit to hundreds of ppm; the TOF-DR-style
    # two-pass matcher (robust coarse fit + tight fine window) must reject it.
    named = {
        "Na": formula_mass("Na"),
        "Al": formula_mass("Al"),
        "Si": formula_mass("Si"),
        "K": formula_mass("K"),
        "Ca": formula_mass("Ca"),
        "41K": 40.96182,
    }
    p_true, q_true = 1.0005, -0.0020
    peaks = [
        {
            "mass": _distort_sqrt_domain(true_mass, p_true, q_true),
            "centroid_mass": _distort_sqrt_domain(true_mass, p_true, q_true),
            "intensity": 1000.0,
            "index": index,
        }
        for index, (name, true_mass) in enumerate(named.items())
    ]

    _, calibration = _apply_lock_mass_calibration(peaks, polarity="Positive")

    assert calibration["status"] == "applied"
    matched_labels = {entry["label"] for entry in calibration["matched_locks"]}
    assert "C3H5" not in matched_labels
    # The clean inorganic anchors still calibrate tightly.
    assert calibration["rms_residual_ppm"] < 30.0


def test_parabolic_apex_refines_peak_centre_between_bins():
    mass_axis = np.linspace(60.0, 70.0, 1001)  # 0.01 Da bins
    true_centre = 65.003
    intensity = 1000.0 * np.exp(-((mass_axis - true_centre) ** 2) / (2 * 0.02 ** 2))
    apex_idx = int(np.argmax(intensity))

    refined = _parabolic_apex_mass(mass_axis, intensity, apex_idx)

    assert abs(refined - true_centre) < abs(mass_axis[apex_idx] - true_centre)
    assert abs(refined - true_centre) < 0.002


class TestAnnotatedPeaksCarryPeakWidth:
    """The width columns must carry real numbers, whichever detector produced them."""

    @staticmethod
    def _rows(tmp_path, peak, mass_axis, spectrum):
        write_peak_annotation_artifacts(
            tmp_path,
            [peak],
            polarity="Positive",
            mass_axis=mass_axis,
            spectrum=spectrum,
            source="test_spectrum",
        )
        with (tmp_path / "tables/annotated_peaks.csv").open(
            encoding="utf-8", newline=""
        ) as handle:
            return list(csv.DictReader(handle))

    @staticmethod
    def _synthetic():
        mass_axis = np.linspace(20.0, 35.0, 3001)
        spectrum = np.zeros_like(mass_axis)
        index = int(np.argmin(np.abs(mass_axis - formula_mass("Al"))))
        spectrum[index] = 1000.0
        return mass_axis, spectrum, index

    def test_detector_key_fwhm_da_reaches_the_csv(self, tmp_path):
        # detect_peaks emits "fwhm_da"; the column read "fwhm" and shipped blank.
        mass_axis, spectrum, index = self._synthetic()
        peak = {
            "mass": float(mass_axis[index]),
            "centroid_mass": float(mass_axis[index]),
            "intensity": 1000.0,
            "index": index,
            "snr": 100.0,
            "fwhm_da": 0.0125,
            "resolution": 2158.0,
            "area": 10.0,
        }

        rows = self._rows(tmp_path, peak, mass_axis, spectrum)

        # Exact values, not "non-empty": a writer that emitted a constant or the
        # wrong field would still pass a truthiness check.
        assert float(rows[0]["fwhm_da"]) == pytest.approx(0.0125)
        assert float(rows[0]["resolution"]) == pytest.approx(2158.0)

    def test_search_key_fwhm_also_reaches_the_csv(self, tmp_path):
        # peak_search emits "fwhm"; both producers feed this writer.
        mass_axis, spectrum, index = self._synthetic()
        peak = {
            "mass": float(mass_axis[index]),
            "centroid_mass": float(mass_axis[index]),
            "intensity": 1000.0,
            "index": index,
            "snr": 100.0,
            "fwhm": 0.02,
            "area": 10.0,
        }

        rows = self._rows(tmp_path, peak, mass_axis, spectrum)

        assert float(rows[0]["fwhm_da"]) == pytest.approx(0.02)

    def test_a_real_detection_round_trip_keeps_the_measured_width(self, tmp_path):
        # End-to-end through detect_peaks, so a key rename on either side fails here
        # rather than silently blanking a shipped column.
        from tof_sims_studio.core.analysis.peak_detection import detect_peaks

        mass_axis = np.linspace(20.0, 35.0, 15_001)
        centre = formula_mass("Al")
        spectrum = 1000.0 * np.exp(-0.5 * ((mass_axis - centre) / 0.004) ** 2)
        detected = detect_peaks(mass_axis, spectrum, snr=3.0)
        assert detected, "synthetic Gaussian must be detected"
        peak = {
            "mass": float(detected[0].mass),
            "centroid_mass": float(detected[0].mass),
            "intensity": float(detected[0].intensity),
            "index": int(detected[0].index),
            "snr": float(detected[0].snr),
            "fwhm_da": float(detected[0].fwhm_da),
            "resolution": float(detected[0].resolution),
            "area": float(detected[0].area),
        }

        rows = self._rows(tmp_path, peak, mass_axis, spectrum)

        theoretical_fwhm = 2.35482 * 0.004
        assert float(rows[0]["fwhm_da"]) == pytest.approx(theoretical_fwhm, rel=0.35)
        # resolution is m/FWHM by definition; a mismatched pair breaks the identity
        assert float(rows[0]["resolution"]) == pytest.approx(
            float(rows[0]["mass"]) / float(rows[0]["fwhm_da"]), rel=1e-6
        )
