"""Standards-based continuous imzML fixtures, independent of the legacy dialect.

CV accessions and reference group structure follow imzML/imzML's published
imagingMS.obo and imzML1.1.0.xsd; IBD arrays include the UUID prefix.
"""
from __future__ import annotations

from uuid import UUID
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from tof_sims_studio.core.io.imzml_reader import ImzMLReader

NS = "http://psi.hupo.org/ms/mzml"
UUID_VALUE = UUID("00112233-4455-6677-8899-aabbccddeeff")


def _element(parent, tag, **attrs):
    return ET.SubElement(parent, f"{{{NS}}}{tag}", {k: str(v) for k, v in attrs.items()})


def _cv(parent, accession, name, value=""):
    return _element(parent, "cvParam", cvRef=accession.split(":")[0], accession=accession,
                    name=name, value=value)


def write_standard_imzml(tmp_path, *, axes=None, values=None, coords=None, polarity="Negative",
                         int_dtype="<f8", mode="continuous"):
    """Return (path, XML root); callers may mutate then write the XML for bad inputs."""
    if values is None:
        values = [[0.25, 1.5, 2.75], [3.0, 4.0, 5.0]]
    if axes is None:
        axes = [np.array([10.0, 20.0, 30.0], dtype="<f8")] * len(values)
    if coords is None:
        coords = [(1, 1), (2, 2)][:len(values)]
    binary = bytearray(UUID_VALUE.bytes)
    root = ET.Element(f"{{{NS}}}mzML", version="1.1.0")
    content = _element(_element(root, "fileDescription"), "fileContent")
    _cv(content, "IMS:1000030" if mode == "continuous" else "IMS:1000031", mode)
    _cv(content, "IMS:1000080", "universally unique identifier", "{" + str(UUID_VALUE) + "}")
    groups = _element(root, "referenceableParamGroupList", count=3)
    for group_id, kind, accession, dtype in (
        ("mz", "m/z array", "MS:1000514", "<f8"),
        ("int", "intensity array", "MS:1000515", int_dtype),
    ):
        group = _element(groups, "referenceableParamGroup", id=group_id)
        _cv(group, accession, kind)
        type_accession, type_name = {"<f4": ("MS:1000521", "32-bit float"),
                                     "<f8": ("MS:1000523", "64-bit float"),
                                     "<i4": ("MS:1000519", "32-bit integer"),
                                     "<i8": ("MS:1000522", "64-bit integer")}[dtype]
        _cv(group, type_accession, type_name)
        _cv(group, "MS:1000576", "no compression")
        _cv(group, "IMS:1000101", "external data", "true")
    group = _element(groups, "referenceableParamGroup", id="spectrum")
    if polarity is not None:
        _cv(group, "MS:1000129" if polarity == "Negative" else "MS:1000130",
            "negative scan" if polarity == "Negative" else "positive scan")
    spectra = _element(_element(root, "run", id="run"), "spectrumList", count=len(values))
    offsets = {}
    for i, (axis, intensity, coord) in enumerate(zip(axes, values, coords)):
        spectrum = _element(spectra, "spectrum", id=f"spectrum={i}", index=i, defaultArrayLength=0)
        _element(spectrum, "referenceableParamGroupRef", ref="spectrum")
        scan = _element(_element(spectrum, "scanList", count=1), "scan")
        for dim, value, accession in zip(("x", "y", "z"), coord, ("IMS:1000050", "IMS:1000051", "IMS:1000052")):
            _cv(scan, accession, f"position {dim}", value)
        arrays = _element(spectrum, "binaryDataArrayList", count=2)
        for kind, data in (("mz", np.asarray(axis, dtype="<f8")),
                           ("int", np.asarray(intensity, dtype=int_dtype))):
            payload = data.tobytes()
            key = (kind, payload)
            if key not in offsets:
                offsets[key] = len(binary)
                binary.extend(payload)
            array = _element(arrays, "binaryDataArray", encodedLength=0)
            _element(array, "referenceableParamGroupRef", ref=kind)
            _cv(array, "IMS:1000102", "external offset", offsets[key])
            _cv(array, "IMS:1000103", "external array length", data.size)
            _cv(array, "IMS:1000104", "external encoded length", data.nbytes)
            _element(array, "binary")
    path = tmp_path / "standard.imzML"
    path.with_suffix(".ibd").write_bytes(binary)
    save_xml(path, root)
    return path, root


def save_xml(path, root):
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def test_standard_external_arrays_reference_groups_and_negative_polarity(tmp_path):
    path, _ = write_standard_imzml(tmp_path)
    result = ImzMLReader().read(path)
    np.testing.assert_array_equal(result.mass_axis, [10, 20, 30])
    assert result.metadata.image_shape == (2, 2)
    assert result.metadata.polarity == "Negative"
    assert result.metadata.raw_metadata["imzml_coordinate_origin"] == 1
    assert result.spectra_cube.dtype == np.float64
    np.testing.assert_array_equal(result.spectra_cube[0, 0, 0], [0.25, 1.5, 2.75])
    np.testing.assert_array_equal(result.spectra_cube[0, 1, 1], [3, 4, 5])
    np.testing.assert_array_equal(result.spectra_cube[0, 0, 1], [0, 0, 0])
    assert result.spectra_cube.sum() == pytest.approx(16.5)


def test_accessions_are_authoritative_over_display_names(tmp_path):
    path, root = write_standard_imzml(tmp_path)
    for param in root.iter(f"{{{NS}}}cvParam"):
        param.set("name", "exporter display spelling")
    save_xml(path, root)
    assert ImzMLReader().read(path).metadata.polarity == "Negative"


@pytest.mark.parametrize("dtype,values", [("<f4", [0.25, 1.5, 2.75]),
                                         ("<i4", [1, 2, 3]), ("<i8", [2**54 + 1, 2, 3])])
def test_supported_source_types_preserve_precision(tmp_path, dtype, values):
    path, _ = write_standard_imzml(tmp_path, values=[values], int_dtype=dtype)
    cube = ImzMLReader().read(path).spectra_cube
    assert cube.dtype == np.dtype(dtype)
    np.testing.assert_array_equal(cube[0, 0, 0], np.array(values, dtype=dtype))


def test_undeclared_polarity_is_unknown_not_positive(tmp_path):
    path, _ = write_standard_imzml(tmp_path, polarity=None)
    assert ImzMLReader().read(path).metadata.polarity == "Unknown"


@pytest.mark.parametrize("coords,error", [([(1, 1), (1, 1)], "Duplicate"),
                                         ([(0, 1), (1, 2)], "one-based"),
                                         ([(1.5, 1), (2, 2)], "position x"),
                                         ([(1, 1, 1), (1, 1, 2)], "z positions"),
                                         ([(1, 1), (100000000, 2)], "512 MiB")])
def test_bad_or_unsupported_coordinates_fail_without_overwrite_or_huge_allocation(tmp_path, coords, error):
    path, _ = write_standard_imzml(tmp_path, coords=coords)
    with pytest.raises(ValueError, match=error):
        ImzMLReader().read(path)


@pytest.mark.parametrize("mode", ["processed", "continuous"])
def test_processed_or_different_same_length_axes_never_share_first_axis(tmp_path, mode):
    path, _ = write_standard_imzml(tmp_path, axes=[[10, 20, 30], [11, 21, 31]], mode=mode)
    with pytest.raises(ValueError, match="continuous-mode"):
        ImzMLReader().read(path)


@pytest.mark.parametrize("accession,value,error", [
    ("IMS:1000102", "999999999", "Truncated"),
    ("IMS:1000102", "0", "external offset"),
    ("IMS:1000103", "0", "external array length"),
    ("IMS:1000104", "3", "encoded length"),
    ("IMS:1000080", "11112233-4455-6677-8899-aabbccddeeff", "UUID mismatch"),
])
def test_corrupt_binary_metadata_fails_explicitly(tmp_path, accession, value, error):
    path, root = write_standard_imzml(tmp_path)
    next(p for p in root.iter(f"{{{NS}}}cvParam") if p.get("accession") == accession).set("value", value)
    save_xml(path, root)
    with pytest.raises(ValueError, match=error):
        ImzMLReader().read(path)


def test_truncated_ibd_does_not_return_partial_image(tmp_path):
    path, _ = write_standard_imzml(tmp_path)
    binary = path.with_suffix(".ibd")
    binary.write_bytes(binary.read_bytes()[:-1])
    with pytest.raises(ValueError, match="Truncated"):
        ImzMLReader().read(path)


@pytest.mark.parametrize("values,axes,error", [([[1, np.nan, 2]], None, "Non-finite"),
                                            (None, [[10, 9, 30]] * 2, "strictly increasing"),
                                            (None, [[10, np.inf, 30]] * 2, "finite")])
def test_invalid_scientific_arrays_do_not_propagate(tmp_path, values, axes, error):
    path, _ = write_standard_imzml(tmp_path, values=values, axes=axes)
    with pytest.raises(ValueError, match=error):
        ImzMLReader().read(path)


def test_unsupported_compression_is_not_read_as_float_bytes(tmp_path):
    path, root = write_standard_imzml(tmp_path)
    param = next(p for p in root.iter(f"{{{NS}}}cvParam") if p.get("accession") == "MS:1000576")
    param.set("accession", "MS:1000574")
    param.set("name", "zlib compression")
    save_xml(path, root)
    with pytest.raises(ValueError, match="uncompressed"):
        ImzMLReader().read(path)


def test_unknown_reference_group_fails_instead_of_guessing(tmp_path):
    path, root = write_standard_imzml(tmp_path)
    next(root.iter(f"{{{NS}}}referenceableParamGroupRef")).set("ref", "missing")
    save_xml(path, root)
    with pytest.raises(ValueError, match="Unknown.*referenceableParamGroupRef"):
        ImzMLReader().read(path)


@pytest.mark.parametrize("kind", ["coordinate", "offset"])
@pytest.mark.parametrize("conflict", [True, False])
def test_multiple_reference_groups_reject_conflicting_values_but_allow_identical(tmp_path, kind, conflict):
    path, root = write_standard_imzml(tmp_path)
    groups = next(root.iter(f"{{{NS}}}referenceableParamGroupList"))
    if kind == "coordinate":
        target = next(root.iter(f"{{{NS}}}scan"))
        accession, name = "IMS:1000050", "position x"
    else:
        target = list(root.iter(f"{{{NS}}}binaryDataArray"))[1]
        accession, name = "IMS:1000102", "external offset"
    param = next(p for p in target if p.get("accession") == accession)
    good = param.get("value")
    target.remove(param)
    for index, value in enumerate(("2" if kind == "coordinate" else "16", good)):
        group = _element(groups, "referenceableParamGroup", id=f"shared-{index}")
        _cv(group, accession, name, value if conflict else good)
        ref = ET.Element(f"{{{NS}}}referenceableParamGroupRef", ref=f"shared-{index}")
        target.insert(index, ref)
    save_xml(path, root)
    if conflict:
        with pytest.raises(ValueError, match=f"Conflicting imzML cvParam: {name}"):
            ImzMLReader().read(path)
    else:
        assert ImzMLReader().read(path).spectra_cube.sum() == pytest.approx(16.5)


def test_progress_is_monotonic_and_can_cancel_before_binary_publication(tmp_path):
    path, _ = write_standard_imzml(tmp_path)
    progress = []
    ImzMLReader().read(path, progress_cb=progress.append)
    assert progress == sorted(progress)
    assert progress[0] == 0 and progress[-1] == 1

    def cancel(fraction):
        if fraction > .2:
            raise InterruptedError("cancelled")

    with pytest.raises(InterruptedError, match="cancelled"):
        ImzMLReader().read(path, progress_cb=cancel)
