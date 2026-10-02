"""Reference agreement requires a shared physical sampling domain."""
import csv

import numpy as np
import pytest
from PIL import Image

from tof_sims_studio.validation import compare_result_package_to_reference


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _spectrum_pair(tmp_path, result, reference):
    package, exports = tmp_path / "package", tmp_path / "exports"
    _write(package / "tables/total_spectrum.csv", result)
    _write(exports / "total_spectrum/reference.csv", reference)
    return compare_result_package_to_reference(package, exports)


@pytest.mark.parametrize("reference", [
    "mass,intensity\n101,0\n102,10\n103,0\n",  # Disjoint domain.
    "mass,intensity\n1,0\n2.5,10\n3,0\n",  # Same size/range, different interior.
    "mass,intensity\n1,0\n1.5,5\n2,10\n2.5,5\n3,0\n",  # Different grid.
])
def test_spectrum_coordinate_mismatch_cannot_pass(tmp_path, reference):
    result = _spectrum_pair(tmp_path, "mass,intensity\n1,0\n2,10\n3,0\n", reference)
    assert result.status == "incompatible"
    metric = result.metrics[0]
    assert metric.status == "incompatible"
    assert metric.value is None
    assert metric.details["resampled"] is False
    assert metric.details["result_coordinate_range"] == [1.0, 3.0]
    assert "coordinate axes differ" in metric.details["reason"]


@pytest.mark.parametrize("reference", [
    "intensity\n0\n10\n0\n",  # No coordinate column.
    "mass,intensity\n1,0\n2,NaN\n3,0\n",
    "mass,intensity\n1,0\n2,10\n2,0\n",  # Duplicate coordinate.
    "mass,intensity\n3,0\n2,10\n1,0\n",  # Descending coordinate.
    "mass,intensity\n1,0\n2,10,999\n3,0\n",  # Ragged data.
    "mass,intensity\n1,0\ncorrupted,row\n2,10\n3,0\n",
    "cycle,total_ion_count\n1,0\n2,10\n3,0\n",  # Wrong physical coordinate.
    "mass,intensity\n1,10\n",  # No meaningful correlation.
])
def test_unsupported_numeric_evidence_is_incompatible(tmp_path, reference):
    result = _spectrum_pair(tmp_path, "mass,intensity\n1,0\n2,10\n3,0\n", reference)
    assert result.status == "incompatible"
    assert result.metrics[0].value is None
    assert result.metrics[0].details["reason"]


def test_headerless_coordinates_and_bom_header_remain_supported(tmp_path):
    result = _spectrum_pair(tmp_path, "\ufeffmass,intensity\n1,0\n2,10\n3,0\n",
                            "1,0\n2,10\n3,0\n")
    assert result.status == "passed"
    assert result.metrics[0].value == pytest.approx(1.0)
    assert result.metrics[0].details["alignment"] == "exact_coordinates"


def test_depth_cycle_shift_cannot_pass(tmp_path):
    package, exports = tmp_path / "package", tmp_path / "exports"
    _write(package / "tables/depth_tic_by_cycle.csv",
           "cycle,total_ion_count\n0,1\n1,20\n2,3\n")
    _write(exports / "depth_profiles/tic.csv",
           "cycle,total_ion_count\n1,1\n2,20\n3,3\n")
    result = compare_result_package_to_reference(package, exports)
    assert result.status == "incompatible"
    assert result.metrics[0].details["coordinate"] == "cycle"


@pytest.mark.parametrize("axis", [(-1, 0, 1), (0, 0.5, 1), (0, 1, float("inf"))])
def test_invalid_cycle_coordinates_are_incompatible(tmp_path, axis):
    package, exports = tmp_path / "package", tmp_path / "exports"
    _write(package / "tables/depth_tic_by_cycle.csv", "cycle,counts\n0,1\n1,20\n2,3\n")
    _write(exports / "depth_profiles/tic.csv", "cycle,counts\n"
           + "".join(f"{cycle},{value}\n" for cycle, value in zip(axis, (1, 20, 3))))
    result = compare_result_package_to_reference(package, exports)
    assert result.status == "incompatible"
    assert result.metrics[0].value is None


def test_compatible_spectrum_uses_configured_correlation_threshold(tmp_path):
    _spectrum_pair(tmp_path, "mass,intensity\n1,0\n2,10\n3,0\n",
                   "mass,intensity\n1,0\n2,10\n3,5\n")
    package, exports = tmp_path / "package", tmp_path / "exports"
    passed = compare_result_package_to_reference(
        package, exports, spectrum_correlation_threshold=0.8,
    )
    failed = compare_result_package_to_reference(
        package, exports, spectrum_correlation_threshold=0.9,
    )
    assert passed.status == "passed"
    assert failed.status == "failed"
    assert passed.metrics[0].value == failed.metrics[0].value == pytest.approx(np.sqrt(3) / 2)
    assert passed.metrics[0].threshold == 0.8
    assert failed.metrics[0].threshold == 0.9


@pytest.mark.parametrize("reference_image", [
    [[0, 255]],  # np.resize formerly repeated this row into a perfect match.
    [[0], [255], [0], [255]],  # Same pixel count, different geometry.
])
def test_image_shape_mismatch_cannot_pass(tmp_path, reference_image):
    package, exports = tmp_path / "package", tmp_path / "exports"
    result_path = package / "figures/overview/tic.png"
    reference_path = exports / "tic/tic.png"
    result_path.parent.mkdir(parents=True)
    reference_path.parent.mkdir(parents=True)
    Image.fromarray(np.array([[0, 255], [0, 255]], dtype=np.uint8)).save(result_path)
    Image.fromarray(np.array(reference_image, dtype=np.uint8)).save(reference_path)
    result = compare_result_package_to_reference(package, exports)
    assert result.status == "incompatible"
    assert result.metrics[0].value is None
    assert result.metrics[0].details["result_shape"] == [2, 2]
    assert result.metrics[0].details["reference_shape"] == list(np.shape(reference_image))


def test_matching_image_shapes_still_use_correlation_threshold(tmp_path):
    package, exports = tmp_path / "package", tmp_path / "exports"
    result_path = package / "figures/overview/tic.png"
    reference_path = exports / "tic/tic.png"
    result_path.parent.mkdir(parents=True)
    reference_path.parent.mkdir(parents=True)
    pixels = np.array([[0, 255], [0, 255]], dtype=np.uint8)
    Image.fromarray(pixels).save(result_path)
    Image.fromarray(pixels).save(reference_path)
    assert compare_result_package_to_reference(package, exports).status == "passed"
    Image.fromarray(255 - pixels).save(reference_path)
    assert compare_result_package_to_reference(package, exports).status == "failed"


def test_incompatible_evidence_prevents_overall_pass(tmp_path):
    package, exports = tmp_path / "package", tmp_path / "exports"
    _spectrum_pair(tmp_path, "mass,intensity\n1,0\n2,10\n3,0\n",
                   "mass,intensity\n1,0\n2,10\n3,0\n")
    _write(package / "tables/depth_tic_by_cycle.csv", "cycle,counts\n0,1\n1,2\n")
    _write(exports / "depth_profiles/tic.csv", "cycle,counts\n1,1\n2,2\n")
    result = compare_result_package_to_reference(package, exports)
    assert [metric.status for metric in result.metrics] == ["passed", "incompatible"]
    assert result.status == "incompatible"


def test_missing_exports_are_distinct_from_incompatible_evidence(tmp_path):
    exports = tmp_path / "exports"
    exports.mkdir()
    result = compare_result_package_to_reference(tmp_path / "package", exports)
    assert result.status == "no_comparable_exports"
    assert result.metrics == []


@pytest.mark.slow
def test_real_008_cycle_tic_comparison_retains_vendor_agreement(tmp_path, sample_raw_large):
    from tof_sims_studio.pipeline.depth_profile import summarize_depth_profile
    from tof_sims_studio.validation import read_tofdr_depth_profile_dat

    reference_path = sample_raw_large.with_name(f"{sample_raw_large.stem}~pb1.dat")
    if not reference_path.exists():
        pytest.skip("008 vendor depth-profile DAT export not found")
    summary = summarize_depth_profile(sample_raw_large, n_mass_bins=500, top_n_peaks=10,
                                      representative_cycles=[])
    profile = read_tofdr_depth_profile_dat(reference_path)
    reference_counts = profile.curve_values()["Total_Ion"]
    assert tuple(int(value) for value in summary.tic_by_cycle) == reference_counts
    # Both sources describe the same ordered 410 acquisitions. Convert the
    # vendor's time samples explicitly to cycle ordinals, as the result table
    # does; never feed time values to a function expecting cycle coordinates.
    assert profile.x_values == tuple(18 + 273 * i for i in range(profile.point_count))
    package, exports = tmp_path / "package", tmp_path / "exports"
    for path, counts in (
        (package / "tables/depth_tic_by_cycle.csv", summary.tic_by_cycle),
        (exports / "depth_profiles/tic.csv", reference_counts),
    ):
        path.parent.mkdir(parents=True)
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["cycle", "total_ion_count"])
            writer.writerows(enumerate(counts))
    result = compare_result_package_to_reference(package, exports)
    assert result.status == "passed"
    assert result.metrics[0].value == pytest.approx(1.0)
    assert result.metrics[0].details["points"] == profile.point_count
