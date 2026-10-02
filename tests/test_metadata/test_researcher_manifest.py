"""Preflight contract for explicit real-RAW browser acceptance manifests.

The tiny files below validate paths only: no server/browser/RAW analysis starts.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts/web_e2e/researcher_samples.mjs"


@pytest.fixture
def manifest_case(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for browser harness preflight")
    for name in ("sample # one.raw", "two.raw"):
        (tmp_path / name).write_bytes(b"path-validation-only")
    samples = [
        {"id": "sample_one", "path": "sample # one.raw", "depth": True,
         "targetMass": 26.9815},
        {"id": "sample_two", "path": "two.raw", "depth": False},
    ]
    output = tmp_path / "output"

    def run(*arguments, payload=None):
        manifest = tmp_path / "selected.json"
        manifest.write_text(json.dumps(payload or {"schema": 1, "samples": samples}),
                            encoding="utf-8")
        result = subprocess.run(
            [node, str(RUNNER), "--manifest", str(manifest),
             "--output-dir", str(output), "--validate-only", *arguments],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        return result

    return run, samples, output, tmp_path


def test_manifest_resolves_relative_files_and_subset_without_launching(manifest_case):
    run, _samples, output, directory = manifest_case
    result = run("--samples", "sample_two")
    assert result.returncode == 0, result.stderr
    config = json.loads(result.stdout)
    assert [sample["id"] for sample in config["samples"]] == ["sample_two"]
    assert Path(config["samples"][0]["path"]) == directory / "two.raw"
    assert config["samples"][0]["unsupported"] is False
    assert not output.exists(), "Preflight must not create evidence or start services"
    assert (directory / "two.raw").read_bytes() == b"path-validation-only"


def test_manifest_accepts_absolute_explicit_path_and_supported_fields(manifest_case):
    run, samples, _output, directory = manifest_case
    samples[0]["path"] = str(directory / "sample # one.raw")
    samples[1]["unsupported"] = True
    result = run()
    assert result.returncode == 0, result.stderr
    config = json.loads(result.stdout)
    assert config["samples"][0]["targetMass"] == 26.9815
    assert config["samples"][1]["unsupported"] is True


@pytest.mark.parametrize(("field", "value", "message"), [
    ("id", "../escape", "safe 1"),
    ("id", "", "safe 1"),
    ("depth", "true", "boolean depth"),
    ("unsupported", 1, "unsupported must be boolean"),
    ("targetMass", 0, "positive and finite"),
    ("targetMass", -1, "positive and finite"),
    ("targetMass", "27", "positive and finite"),
    ("targetMass", None, "positive and finite"),
    ("extra", "unexpected", "Unknown sample field"),
    ("path", "missing.raw", "RAW file does not exist"),
    ("path", "sample.txt", "must name a .raw file"),
])
def test_manifest_rejects_invalid_sample_fields(manifest_case, field, value, message):
    run, samples, output, _directory = manifest_case
    samples[0][field] = value
    result = run()
    assert result.returncode != 0
    assert message in result.stderr
    assert not output.exists()


def test_manifest_rejects_duplicate_ids_and_real_paths(manifest_case):
    run, samples, _output, _directory = manifest_case
    samples[1]["id"] = samples[0]["id"]
    assert "Duplicate sample id" in run().stderr
    samples[1]["id"] = samples[0]["id"].upper()
    assert "Duplicate sample id" in run().stderr
    samples[1]["id"] = "different_id"
    samples[1]["path"] = "./sample # one.raw"
    assert "Duplicate RAW file" in run().stderr


@pytest.mark.parametrize("arguments, message", [
    (("--samples", "missing"), "Unknown or empty sample ID"),
    (("--samples", "sample_one,"), "Unknown or empty sample ID"),
    (("--samples", "sample_one,sample_one"), "Duplicate requested sample ID"),
    (("--samples",), "Missing value"),
    (("--unknown", "x"), "Unknown option"),
    (("--validate-only",), "Duplicate option"),
])
def test_manifest_rejects_ambiguous_subset_or_cli_options(manifest_case, arguments, message):
    run, _samples, output, _directory = manifest_case
    result = run(*arguments)
    assert result.returncode != 0
    assert message in result.stderr
    assert not output.exists()


@pytest.mark.parametrize("payload, message", [
    ({"schema": 2, "samples": []}, "schema must be 1"),
    ({"schema": 1, "samples": [], "extra": True}, "Unknown manifest field"),
    ({"schema": 1, "samples": []}, "1–100 explicit entries"),
    ({"schema": 1, "samples": "*.raw"}, "1–100 explicit entries"),
])
def test_manifest_rejects_unknown_schema_and_implicit_globs(manifest_case, payload, message):
    run, _samples, output, _directory = manifest_case
    result = run(payload=payload)
    assert result.returncode != 0
    assert message in result.stderr
    assert not output.exists()


def test_manifest_refuses_existing_evidence_without_overwrite(manifest_case):
    run, _samples, output, _directory = manifest_case
    output.mkdir()
    result_file = output / "results.json"
    result_file.write_text("preserve previous attempt", encoding="utf-8")
    result = run()
    assert result.returncode != 0
    assert "Refusing to overwrite prior evidence" in result.stderr
    assert result_file.read_text(encoding="utf-8") == "preserve previous attempt"
