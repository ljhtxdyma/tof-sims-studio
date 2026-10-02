"""Generate tiny reader fixtures and verify the current Web format boundary.

These are deterministic synthetic inputs for the repository's formal readers,
not measured MSI data or independent imzML standards-conformance evidence.
Run from any directory; all generated files stay in the selected output folder.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

import h5py
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
NS = "http://psi.hupo.org/ms/mzml"
ET.register_namespace("", NS)


def _tag(parent, element_name, **attributes):
    return ET.SubElement(parent, f"{{{NS}}}{element_name}", attributes)


def _write_imzml(path: Path, mass: np.ndarray, cube: np.ndarray) -> None:
    """Use shared m/z and binary-text offsets, as ImzMLReader currently reads."""
    binary = bytearray(bytes.fromhex("00112233445566778899aabbccddeeff"))
    mass_offset = len(binary)
    binary.extend(mass.astype("<f8").tobytes())
    root = ET.Element(f"{{{NS}}}mzML")
    run = _tag(root, "run", id="synthetic-format-audit")
    spectra = _tag(run, "spectrumList", count=str(cube.shape[0] * cube.shape[1]))
    for y in range(cube.shape[0]):
        for x in range(cube.shape[1]):
            intensity_offset = len(binary)
            binary.extend(cube[y, x].astype("<f4").tobytes())
            spectrum = _tag(spectra, "spectrum", id=f"pixel-{x}-{y}",
                            defaultArrayLength=str(mass.size))
            scan = _tag(_tag(spectrum, "scanList", count="1"), "scan")
            for axis, value in (("x", x), ("y", y)):
                _tag(scan, "cvParam", name=f"position {axis}", value=str(value))
            arrays = _tag(spectrum, "binaryDataArrayList", count="2")
            for name, bits, offset in (("m/z array", 64, mass_offset),
                                       ("intensity array", 32, intensity_offset)):
                array = _tag(arrays, "binaryDataArray")
                _tag(array, "cvParam", name=name)
                _tag(array, "cvParam", name=f"{bits}-bit float")
                _tag(array, "binary").text = str(offset)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    path.with_suffix(".ibd").write_bytes(binary)


def _standard_fixture_entries(output: Path) -> dict:
    """Load the standard fixture explicitly, avoiding unrelated tests packages."""
    helper_path = ROOT / "tests/test_imzml_standard.py"
    spec = importlib.util.spec_from_file_location("web_audit_standard_imzml_fixture", helper_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load standard imzML fixture helper: {helper_path}")
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    path, _ = helper.write_standard_imzml(output)
    return {
        "standard_imzml": {
            "path": str(path), "companion_path": str(path.with_suffix(".ibd")),
            "schema": "Continuous imzML CV external arrays, reference groups, one-based coordinates and IBD UUID",
            "fixture_source": str(helper_path),
            "expected_web_open": "succeeded", "expected_load_mode": "dense",
            "expected_image_shape": [2, 2], "expected_polarity": "Negative",
            "expected_mass_axis": [10.0, 20.0, 30.0],
            "expected_spectrum": [3.25, 5.5, 7.75],
            "expected_tic": [[4.5, 0.0], [0.0, 12.0]], "expected_total": 16.5,
            "expected_annotation": "absent; RAW auto-annotation is not applicable",
        },
        "standard_ibd": {
            "path": str(path.with_suffix(".ibd")),
            "schema": "Standard imzML companion with UUID prefix; not a standalone input",
            "expected_web_open": "failed", "expected_error_contains": "No reader for file:",
        },
    }


def write_fixtures(output: Path, *, include_standard: bool = False) -> tuple[dict, np.ndarray, np.ndarray, np.ndarray]:
    output.mkdir(parents=True, exist_ok=True)
    mass = np.array([12.0, 15.994915, 22.989770, 27.976927, 68.925574], dtype="<f8")
    cube = (np.arange(60, dtype=np.float32).reshape(3, 4, 5) + 1) / 4
    volume = (np.arange(24, dtype=np.float32).reshape(2, 3, 4) + 1) / 4
    imzml = output / "synthetic continuous #1.imzML"
    h5_path = output / "synthetic volume #1.h5"
    npz_path = output / "peak_synthetic_ga #1.npz"
    _write_imzml(imzml, mass, cube)
    np.savez(npz_path, data=volume, peak_index=np.array(1), peak_label=np.array("Ga+"),
             peak_mass=np.array(mass[-1]), ion_mode=np.array("Positive"),
             source_file=np.array("synthetic integration input"),
             extracted_shape=np.array(volume.shape))
    with h5py.File(h5_path, "w") as h5:
        group = h5.create_group("PeakData")
        group.create_dataset("PeakData", data=np.stack([volume * 4, volume], axis=-1))
        table = np.array([(b"All", 0.0), (b"Ga+", mass[-1])],
                         dtype=[("label", "S32"), ("mass", "<f8")])
        group.create_dataset("PeakTable", data=table)
        h5.attrs["IonMode"] = "Positive"
    fixtures = {
        "imzml": {
            "path": str(imzml), "companion_path": str(imzml.with_suffix(".ibd")),
            "schema": "ImzMLReader shared m/z, zero-based coordinates, binary-text offsets",
            "expected_web_open": "succeeded", "expected_load_mode": "dense",
            "expected_image_shape": [3, 4], "expected_mass_axis": mass.tolist(),
            "expected_spectrum": cube.sum(axis=(0, 1)).tolist(),
            "expected_tic": cube.sum(axis=2).tolist(), "expected_total": float(cube.sum()),
            "expected_annotation": "absent; RAW auto-annotation is not applicable",
        },
        "h5": {
            "path": str(h5_path), "schema": "PeakData/PeakData[z,y,x,peak] + PeakTable[label,mass]",
            "expected_web_open": "failed", "expected_error_contains": "No reader for file:",
            "expected_formal_reader": "H5VolumeDataSource", "expected_peak_labels": ["All", "Ga+"],
            "expected_volume_shape": list(volume.shape), "expected_ga_sum": float(volume.sum()),
            "expected_ga_depth_profile": volume.sum(axis=(1, 2)).tolist(),
        },
        "npz": {
            "path": str(npz_path), "schema": "data[z,y,x] + scalar peak metadata + extracted_shape",
            "expected_web_open": "failed", "expected_error_contains": "No reader for file:",
            "expected_formal_reader": "NPZVolumeDataSource", "expected_peak_labels": ["Ga+"],
            "expected_volume_shape": list(volume.shape), "expected_ga_sum": float(volume.sum()),
            "expected_ga_depth_profile": volume.sum(axis=(1, 2)).tolist(),
        },
        "ibd": {
            "path": str(imzml.with_suffix(".ibd")), "schema": "imzML companion binary; not a standalone input",
            "expected_web_open": "failed", "expected_error_contains": "No reader for file:",
        },
    }
    if include_standard:
        fixtures.update(_standard_fixture_entries(output))
    for fixture in fixtures.values():
        data = Path(fixture["path"]).read_bytes()
        fixture.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    return {"schema_version": 1, "provenance": "synthetic-format-integration-fixture",
            "evidence_scope": "Repository readers and real in-process Web API; no browser or vendor parity",
            "fixtures": fixtures}, mass, cube, volume


def validate(manifest: dict, mass: np.ndarray, cube: np.ndarray, volume: np.ndarray) -> dict:
    # The optional helper imports imzML first. The registry must still load both
    # builtin readers, even when an individual reader was imported earlier.
    from tof_sims_studio.core.io.registry import get_readers
    from tof_sims_studio.core.volume import open_volume_data_source

    readers = get_readers()
    assert {"PhiRawReader", "ImzMLReader"}.issubset({reader.__name__ for reader in readers})
    from tof_sims_studio.core.io.imzml_reader import ImzMLReader
    from tof_sims_studio.server.app import create_app
    from fastapi.testclient import TestClient

    fixtures = manifest["fixtures"]
    dataset = ImzMLReader().read(Path(fixtures["imzml"]["path"]))
    np.testing.assert_array_equal(dataset.mass_axis, mass)
    np.testing.assert_array_equal(dataset.spectra_cube, cube[None, ...])
    results = {"registered_readers": [reader.__name__ for reader in readers],
               "imzml_reader": "passed", "volume_readers": {}, "api": {}}
    if "standard_imzml" in fixtures:
        standard = ImzMLReader().read(Path(fixtures["standard_imzml"]["path"]))
        expected_cube = np.zeros((1, 2, 2, 3), dtype=np.float64)
        expected_cube[0, 0, 0] = [0.25, 1.5, 2.75]
        expected_cube[0, 1, 1] = [3.0, 4.0, 5.0]
        np.testing.assert_array_equal(standard.mass_axis, [10.0, 20.0, 30.0])
        np.testing.assert_array_equal(standard.spectra_cube, expected_cube)
        assert standard.spectra_cube.dtype == np.float64
        assert standard.metadata.image_shape == (2, 2)
        assert standard.metadata.polarity == "Negative"
        assert standard.metadata.raw_metadata["imzml_coordinate_origin"] == 1
        assert standard.spectra_cube.sum() == 16.5
        results["standard_imzml_reader"] = "passed"
    for name in ("h5", "npz"):
        source = open_volume_data_source(fixtures[name]["path"])
        try:
            assert [peak.label for peak in source.peaks] == fixtures[name]["expected_peak_labels"]
            np.testing.assert_array_equal(source.get_volume("Ga+"), volume)
            np.testing.assert_array_equal(source.depth_profile("Ga+"), volume.sum(axis=(1, 2)))
            results["volume_readers"][name] = {"reader": type(source).__name__, "status": "passed"}
        finally:
            source.close()
    with TestClient(create_app()) as client:
        for name, fixture in fixtures.items():
            before = client.get("/api/dataset").json()
            response = client.post("/api/open", json={"path": fixtures[name]["path"]})
            assert response.status_code == 200, response.text
            job_id = response.json()["job_id"]
            client.app.state.bundle.jobs.wait(job_id, timeout=30)
            job_response = client.get(f"/api/jobs/{job_id}")
            assert job_response.status_code == 200, job_response.text
            job = job_response.json()
            assert job["status"] == fixtures[name]["expected_web_open"], job
            after = client.get("/api/dataset").json()
            entry = {"job_status": job["status"], "error": job["error"]}
            if fixture["expected_web_open"] == "succeeded":
                assert after["load_mode"] == fixture["expected_load_mode"]
                assert after["image_shape"] == fixture["expected_image_shape"]
                if "expected_polarity" in fixture:
                    assert after["polarity"] == fixture["expected_polarity"]
                spectrum = client.get("/api/spectrum")
                assert spectrum.status_code == 200, spectrum.text
                np.testing.assert_array_equal(spectrum.json()["mass"], fixture["expected_mass_axis"])
                np.testing.assert_array_equal(spectrum.json()["intensity"], fixture["expected_spectrum"])
                assert spectrum.json()["total_counts"] == fixture["expected_total"]
                image = client.get("/api/ion-image", params={"mode": "tic"})
                assert image.status_code == 200, image.text
                np.testing.assert_array_equal(image.json()["counts"], np.asarray(fixture["expected_tic"]).ravel())
                assert image.json()["stats"]["sum"] == fixture["expected_total"]
                assert client.get("/api/peaks").status_code == 404
                entry.update(dataset=after, spectrum_total=spectrum.json()["total_counts"],
                             tic_sum=image.json()["stats"]["sum"], spectrum_and_tic_exact=True)
            else:
                assert fixtures[name]["expected_error_contains"] in job["error"]
                assert after == before, "Failed format open must preserve the previous dataset"
                entry["prior_dataset_preserved"] = True
            results["api"][name] = entry
        listing = client.get("/api/fs", params={"path": str(Path(fixtures["imzml"]["path"]).parent)})
        assert listing.status_code == 200, listing.text
        results["api_fs_supported_flags"] = {
            entry["name"]: entry["supported"] for entry in listing.json()["files"]
            if entry["path"] in {fixture["path"] for fixture in fixtures.values()}
        }
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path,
                        default=ROOT / ".validation/full_audit/web/format_inputs")
    parser.add_argument("--include-standard", action="store_true",
                        help="Also generate and validate the standard 2x2 negative imzML/IBD pair from the test fixture")
    args = parser.parse_args()
    output = args.output_dir.resolve()
    sys.path.insert(0, str(ROOT))
    manifest, mass, cube, volume = write_fixtures(output, include_standard=args.include_standard)
    try:
        manifest["validation"] = validate(manifest, mass, cube, volume)
        manifest["validation_status"] = "passed"
    except Exception as exc:
        manifest["validation_status"] = "failed"
        manifest["validation_error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"manifest": str(output / "manifest.json"),
                      "validation_status": manifest["validation_status"],
                      "fixtures": {name: item["path"] for name, item in manifest["fixtures"].items()}}, indent=2))


if __name__ == "__main__":
    main()
