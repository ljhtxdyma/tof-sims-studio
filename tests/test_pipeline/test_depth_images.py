"""Full-cycle XY projections must retain every exact RAW event and its provenance."""
import hashlib
import json
import struct

import numpy as np
import pytest

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.data_model import MassCalibration
from tof_sims_studio.pipeline.depth_images import integrate_depth_images
from tof_sims_studio.pipeline.depth_profile import summarize_depth_windows
from tof_sims_studio.pipeline.report_volume import compose_mass_calibration


def write_projection_raw(path, *, cycles=123, invalid=False, guard=False, residue=False):
    header = "\n".join([
        "AcquisitionType: Phased Profile", f"NoFrames: {cycles}", f"NoSputCycles: {cycles}",
        "FramesPerCycle: 1", "Acquire Type=Phased Profile", "Polarity=Positive",
        f"Cycles={cycles}", "Raster Resolution=4", "SystemEx=nanoTOF3+",
        "Start Mass (amu)=0.0", "End Mass (amu)=2000.0",
        "MassCalSlopeInUSecPerSqrtAMU=1.0", "MassCalInterceptInUSec=0.0",
        "Ion Species=Bi", "SputterInterval: 15", "Time Per Channel (pSec)=1",
    ]).encode("ascii")
    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    marker = b"Length_(s):15   "
    marker = marker.ljust(16, b" ")
    records = bytearray()

    def ion(mass, x, y):
        records.extend(struct.pack("<II", (0x20 << 26) | int(calibration.mass_to_time_ticks(mass)),
                                   (y << 11) | x))

    for cycle in range(cycles):
        ion(27., 0, cycle % 4)
        ion(27., 1, cycle % 4)
        ion(69., 2, cycle % 4)
        if cycle == cycles - 1:
            for _ in range(3):
                ion(27., 3, 3)
            if invalid:
                ion(27., 5, 2)
        records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
        if guard and cycle == 0:
            ion(27., 3, 2)
        records.extend(marker)
        if residue and cycle == 0:
            records.extend(struct.pack("<II", 0x20202020, 0x20202020))
            records.extend(struct.pack("<II", 0x866C0005, 0xADAD003C))
            records.extend(struct.pack("<II", 0xADADADAD, 0x00000008))
            ion(27., 255, 255)
            records.extend(struct.pack("<II", 0x8DE50001, 0xADAD003C))
            records.extend(struct.pack("<II", 0xADADADAD, 0x00008000))
    path.write_bytes(header.ljust(HEADER_SIZE, b"\x00") + records)
    return path


def test_all_123_cycles_rgb_batch_tic_match_independent_curve_pass(tmp_path):
    path = write_projection_raw(tmp_path / "projection.raw")
    windows = [("Al", 26.5, 27.5), ("Ga", 68.5, 69.5), ("empty", 99., 100.)]
    source_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    progress = []
    result = integrate_depth_images(path, windows, progress_cb=progress.append)
    reference = summarize_depth_windows(path, windows)
    assert len(progress) == 123 and progress[-1] == 1.
    assert result["provenance"]["cycle_indices"] == list(range(123))
    assert result["provenance"]["cycle_range"] == [0, 122]
    assert result["provenance"]["aggregation"] == "sum"
    assert result["provenance"]["sampled"] is False
    for label, expected in [("Al", 249), ("Ga", 123), ("empty", 0)]:
        image = result["images"][label]
        assert image["counts"].dtype == np.uint64
        assert image["stats"]["sum"] == int(image["counts"].sum()) == expected
        assert image["raw_selected_counts"] == expected
        assert image["counts_by_cycle"] == reference.counts_by_cycle[label].tolist()
        assert image["invalid_spatial_events"] == 0
    assert result["tic"]["stats"]["sum"] == int(reference.tic_by_cycle.sum()) == 372
    assert hashlib.sha256(path.read_bytes()).hexdigest() == source_hash
    json.dumps(result["provenance"], allow_nan=False)


def test_display_calibration_chain_matches_exact_source_windows(tmp_path):
    path = write_projection_raw(tmp_path / "projection.raw", cycles=2)
    calibration = compose_mass_calibration(
        {"status": "applied", "sqrt_slope": 2., "sqrt_intercept": .2},
        {"status": "applied", "sqrt_slope": .75, "sqrt_intercept": .3},
    )
    displayed = ((.75 * (2. * np.sqrt(np.array([26.5, 27.5])) + .2)) + .3) ** 2
    result = integrate_depth_images(path, [("Al", *map(float, displayed))], calibration=calibration)
    assert result["images"]["Al"]["stats"]["sum"] == 7
    assert result["provenance"]["integration"]["calibration"]["ordered_transforms"] == calibration["ordered_transforms"]
    calibration["ordered_transforms"][0]["sqrt_slope"] = 999.
    assert result["provenance"]["integration"]["calibration"]["ordered_transforms"][0]["sqrt_slope"] == 2.


def test_invalid_coordinates_are_auditable_not_wrapped_into_image(tmp_path):
    path = write_projection_raw(tmp_path / "projection.raw", cycles=2, invalid=True)
    result = integrate_depth_images(path, [("Al", 26.5, 27.5)])
    image = result["images"]["Al"]
    assert image["raw_selected_counts"] == 8
    assert image["stats"]["sum"] == 7
    assert image["invalid_spatial_events"] == 1
    assert result["tic"]["invalid_spatial_events"] == 1
    assert result["provenance"]["warnings"]


@pytest.mark.parametrize("option", ["guard", "residue"])
def test_control_record_exclusion_and_guard_promotion_share_curve_events(tmp_path, option):
    path = write_projection_raw(tmp_path / "projection.raw", cycles=2, **{option: True})
    result = integrate_depth_images(path, [("Al", 26.5, 27.5)])
    expected = 8 if option == "guard" else 7
    assert result["images"]["Al"]["stats"]["sum"] == expected
    assert result["images"]["Al"]["counts_by_cycle"] == ([2, 6] if option == "guard" else [2, 5])
    assert result["images"]["Al"]["invalid_spatial_events"] == 0


def test_tic_only_and_windows_without_tic(tmp_path):
    path = write_projection_raw(tmp_path / "projection.raw", cycles=1)
    tic = integrate_depth_images(path, [])
    assert tic["images"] == {} and tic["tic"]["stats"]["sum"] == 6
    window = integrate_depth_images(path, [("Al", 26.5, 27.5)], include_tic=False)
    assert window["tic"] is None and window["images"]["Al"]["stats"]["sum"] == 5


@pytest.mark.parametrize("windows,include_tic", [
    ([], False), ([("a", 2., 1.)], True), ([("a", 1., np.inf)], True),
    ([("a", 1., 2.), ("a", 2., 3.)], True),
    ([(str(i), 1., 2.) for i in range(9)], True),
])
def test_invalid_request_rejected_before_io(tmp_path, windows, include_tic):
    with pytest.raises(ValueError):
        integrate_depth_images(tmp_path / "missing.raw", windows, include_tic=include_tic)


@pytest.mark.parametrize("when", ["before", "during", "final"])
def test_cancel_never_returns_partial_image(tmp_path, when):
    path = write_projection_raw(tmp_path / "projection.raw", cycles=2)
    progress = []
    with pytest.raises(AnalysisCancelled):
        integrate_depth_images(path, [("Al", 26.5, 27.5)], progress_cb=progress.append,
                               should_cancel=lambda: when == "before" or bool(
                                   progress and (when == "during" or progress[-1] == 1.)))


@pytest.mark.slow
def test_real_008_full_cycle_al_image_matches_validated_depth_counts(sample_raw_large, record_property):
    before = hashlib.sha256(sample_raw_large.read_bytes()).hexdigest()
    result = integrate_depth_images(sample_raw_large, [("Al", 26.5, 27.5)])
    al = result["images"]["Al"]
    assert result["provenance"]["n_cycles"] == 410
    assert al["stats"]["sum"] == al["raw_selected_counts"] == 1_226_712
    assert al["invalid_spatial_events"] == 0
    assert result["tic"]["stats"]["sum"] == 55_243_988
    assert before == hashlib.sha256(sample_raw_large.read_bytes()).hexdigest()
    record_property("raw_sha256", before)
    record_property("projection_evidence", json.dumps(result["provenance"]))


def write_surface_raw(path):
    header = "\n".join([
        "Acquire Type=Spectrum", "Polarity=Positive", "Cycles=1", "Raster Resolution=512",
        "Start Mass (amu)=2.0", "End Mass (amu)=1850.0", "Time Per Channel (pSec)=1",
        "MassCalSlopeInUSecPerSqrtAMU=1.0", "MassCalInterceptInUSec=0.0",
    ]).encode("ascii")
    calibration = MassCalibration.from_phi(1., 0., 1.)
    events = [(27., 0, 0), (27., 256, 0), (27., 511, 511),
              (69., 0, 511), (69., 511, 0), (0., 511, 511)]
    records = b"".join(struct.pack("<II", (0x20 << 26) | int(calibration.mass_to_time_ticks(m)),
                                    (y << 11) | x) for m, x, y in events)
    path.write_bytes(header.ljust(HEADER_SIZE, b"\x00") + records)
    return path


@pytest.mark.parametrize("calibration", [
    None,
    {"status": "applied", "sqrt_slope": 2., "sqrt_intercept": .2, "method": "auto"},
    compose_mass_calibration({"status": "applied", "sqrt_slope": 2., "sqrt_intercept": .2},
                             {"status": "applied", "sqrt_slope": .75, "sqrt_intercept": .3}),
])
def test_surface_512_streams_one_plane_with_auto_or_manual_calibration(tmp_path, monkeypatch, calibration):
    import tof_sims_studio.pipeline.depth_profile as module
    path = write_surface_raw(tmp_path / "surface.raw")
    displayed = np.array([26.5, 27.5])
    if calibration:
        for step in calibration.get("ordered_transforms", [calibration]):
            displayed = (step["sqrt_slope"] * np.sqrt(displayed) + step["sqrt_intercept"]) ** 2
    reads = []
    original = module._read_record_window

    def read(*args, **kwargs):
        reads.append((args[1], args[2]))
        return original(*args, **kwargs)

    monkeypatch.setattr(module, "CHUNK_SIZE", 16)
    monkeypatch.setattr(module, "_read_record_window", read)
    progress = []
    result = integrate_depth_images(path, [("Al", *map(float, displayed))], calibration=calibration,
                                    progress_cb=progress.append)
    al = result["images"]["Al"]["counts"].reshape(512, 512)
    expected = np.zeros((512, 512), dtype=np.uint64)
    expected[0, 0] = expected[0, 256] = expected[511, 511] = 1
    np.testing.assert_array_equal(al, expected)
    assert result["images"]["Al"]["counts_by_cycle"] == [3]
    assert result["tic"]["stats"]["sum"] == 5
    assert result["provenance"]["n_cycles"] == 1
    assert result["provenance"]["is_depth_profile"] is False
    assert result["provenance"]["segmentation"]["strategy"] == "full_surface_record_range_v1"
    assert result["provenance"]["warnings"] == []
    assert reads == [(0, 2), (2, 4), (4, 6)]
    assert progress == [1 / 3, 2 / 3, 1.]


def test_surface_imaging_does_not_enable_depth_profiles_or_3d(tmp_path):
    from tof_sims_studio.pipeline.depth_profile import build_depth_ion_volume

    path = write_surface_raw(tmp_path / "surface.raw")
    with pytest.raises(ValueError, match="depth profile"):
        summarize_depth_windows(path, [("Al", 26.5, 27.5)])
    with pytest.raises(ValueError, match="depth profile"):
        build_depth_ion_volume(path, mass=27.)


def test_surface_cancel_between_bounded_chunks_never_returns_partial_image(tmp_path, monkeypatch):
    import tof_sims_studio.pipeline.depth_profile as module

    path = write_surface_raw(tmp_path / "surface.raw")
    monkeypatch.setattr(module, "CHUNK_SIZE", 16)
    progress = []
    with pytest.raises(AnalysisCancelled):
        integrate_depth_images(path, [], progress_cb=progress.append,
                               should_cancel=lambda: bool(progress))
    assert progress == [1 / 3]
