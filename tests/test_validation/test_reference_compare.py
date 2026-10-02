import csv

from tof_sims_studio.validation import compare_result_package_to_reference


def _write_csv(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["mass", "intensity"])
        for index, value in enumerate(values):
            writer.writerow([float(index), float(value)])


def test_compare_result_package_reports_missing_reference(tmp_path):
    result = compare_result_package_to_reference(
        tmp_path / "package",
        tmp_path / "missing_reference",
    )

    assert result.status == "missing_reference"
    assert result.metrics == []
    assert result.warnings


def test_compare_result_package_passes_matching_total_spectrum(tmp_path):
    package = tmp_path / "package"
    reference = tmp_path / "reference"
    _write_csv(package / "tables/total_spectrum.csv", [1, 3, 5, 7])
    _write_csv(reference / "total_spectrum/total_spectrum.csv", [1, 3, 5, 7])

    result = compare_result_package_to_reference(package, reference)

    assert result.status == "passed"
    assert result.metrics[0].name == "total_spectrum"
    assert result.metrics[0].status == "passed"
    assert result.metrics[0].value == 1.0


def test_compare_result_package_fails_low_correlation(tmp_path):
    package = tmp_path / "package"
    reference = tmp_path / "reference"
    _write_csv(package / "tables/total_spectrum.csv", [1, 2, 3, 4])
    _write_csv(reference / "total_spectrum/total_spectrum.csv", [4, 3, 2, 1])

    result = compare_result_package_to_reference(package, reference)

    assert result.status == "failed"
    assert result.metrics[0].status == "failed"
    assert result.metrics[0].value < 0.98
