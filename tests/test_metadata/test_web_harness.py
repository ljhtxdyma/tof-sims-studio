"""Verify that generated browser fixtures exercise the real scientific readers.

This is synthetic integration evidence; it does not replace vendor comparisons.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import numpy as np
import pytest


def test_session_integrity_browser_case_is_selectable():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required to validate Web harness configuration")
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [node, "--input-type=module", "-e", (
            "import { parseConfig } from './scripts/web_e2e/config.mjs';"
            "import { session_integrity } from './scripts/web_e2e/session_integrity.mjs';"
            "if (typeof session_integrity !== 'function') throw new Error('Missing case');"
            "console.log(JSON.stringify(parseConfig(['--cases', 'session_integrity'], {}).cases));"
        )], cwd=root, check=True, capture_output=True, text=True, timeout=30,
    )
    assert json.loads(result.stdout) == ["session_integrity"]


@pytest.fixture(scope="module")
def web_fixtures(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required to generate Web fixtures")
    root = Path(__file__).resolve().parents[2]
    directory = tmp_path_factory.mktemp("web-fixtures")
    subprocess.run(
        [node, str(root / "scripts/web_e2e/fixtures.mjs"), str(directory)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    return json.loads((directory / "manifest.json").read_text())["fixtures"]


def test_surface_fixture_is_dense_and_calibrates_with_multiple_anchors(web_fixtures):
    from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
    from tof_sims_studio.pipeline.peak_annotation import annotate_total_spectrum

    fixture = web_fixtures["surface"]
    dataset = PhiRawReader().read(fixture["path"], n_mass_bins=500)
    assert dataset.metadata.image_shape == (fixture["size"], fixture["size"])
    assert dataset.get_tic_image().sum() == sum(fixture["countsPerCycle"])
    annotation = annotate_total_spectrum(fixture["path"])
    assert len(annotation.peaks) >= 5
    assert annotation.calibration["status"] == "applied"
    assert len(annotation.calibration["matched_locks"]) >= 3


def test_depth_fixture_recovers_exact_cycle_counts(web_fixtures):
    from tof_sims_studio.pipeline.depth_profile import summarize_depth_profile

    fixture = web_fixtures["depth"]
    summary = summarize_depth_profile(fixture["path"])
    np.testing.assert_array_equal(summary.tic_by_cycle, fixture["countsPerCycle"])
    assert len(summary.tic_by_cycle) == fixture["cycles"]
