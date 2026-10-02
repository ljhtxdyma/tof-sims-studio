"""Read continuous, uncompressed imzML + IBD into a dense spectrum cube.

The IMS CV stores binary offsets and lengths in cvParams, often through
referenceableParamGroupRef; the mzML binary element is empty. The old studio
test/export dialect (numeric binary text, zero-based pixels) remains readable.
CV definitions: https://github.com/imzML/imzML and HUPO-PSI/psi-ms-CV.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID
import xml.etree.ElementTree as ET

import numpy as np

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.io.base_reader import BaseReader
from tof_sims_studio.core.io.registry import register_reader

_NS = {"mzml": "http://psi.hupo.org/ms/mzml"}
_MAX_CUBE_BYTES = 512 * 1024 * 1024  # Same dense-reader ceiling as PHI RAW.
_TERMS = {
    "MS:1000514": "m/z array", "MS:1000515": "intensity array",
    "MS:1000521": "32-bit float", "MS:1000523": "64-bit float",
    "MS:1000519": "32-bit integer", "MS:1000522": "64-bit integer",
    "MS:1000574": "zlib compression", "MS:1000576": "no compression",
    "MS:1000129": "negative scan", "MS:1000130": "positive scan",
    "IMS:1000030": "continuous", "IMS:1000031": "processed",
    "IMS:1000050": "position x", "IMS:1000051": "position y",
    "IMS:1000052": "position z", "IMS:1000080": "universally unique identifier",
    "IMS:1000101": "external data", "IMS:1000102": "external offset",
    "IMS:1000103": "external array length", "IMS:1000104": "external encoded length",
}
_DTYPES = {"32-bit float": "<f4", "64-bit float": "<f8",
           "32-bit integer": "<i4", "64-bit integer": "<i8"}


def _cv_params(element, groups: dict[str, dict[str, str]]) -> dict[str, str]:
    """Resolve references before direct parameters; accession wins over names."""
    if element is None:
        return {}
    cv = {}
    for ref in element.findall("mzml:referenceableParamGroupRef", _NS):
        ref_id = ref.get("ref", "")
        if ref_id not in groups:
            raise ValueError(f"Unknown imzML referenceableParamGroupRef: {ref_id}")
        for key, value in groups[ref_id].items():
            if key in cv and cv[key] != value:
                raise ValueError(f"Conflicting imzML cvParam: {key}")
            cv[key] = value
    for param in element.findall("mzml:cvParam", _NS):
        key = _TERMS.get(param.get("accession", ""), param.get("name", ""))
        value = param.get("value", "")
        if key in cv and cv[key] != value:
            raise ValueError(f"Conflicting imzML cvParam: {key}")
        cv[key] = value
    return cv


def _integer(value: str | None, label: str, *, minimum: int = 0) -> int:
    try:
        number = int(value)  # Reject fractional positions rather than truncating.
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"Invalid imzML {label}: {value!r}") from exc
    if number < minimum:
        raise ValueError(f"Invalid imzML {label}: must be >= {minimum}")
    return number


@dataclass(frozen=True)
class _Array:
    offset: int
    length: int
    dtype: str
    external: bool

    @property
    def nbytes(self) -> int:
        return self.length * np.dtype(self.dtype).itemsize


def _array_info(element, cv, default_len: str, file_size: int) -> _Array:
    types = [fmt for name, fmt in _DTYPES.items() if name in cv]
    if len(types) != 1:
        raise ValueError("imzML array must declare one supported numeric data type")
    if any("compression" in name.lower() and name != "no compression" for name in cv):
        raise ValueError("Only uncompressed imzML binary arrays are supported")
    external = any(name in cv for name in (
        "external data", "external offset", "external array length", "external encoded length"))
    if external:
        offset = _integer(cv.get("external offset"), "external offset", minimum=16)
        length = _integer(cv.get("external array length"), "external array length", minimum=1)
        encoded = _integer(cv.get("external encoded length"), "external encoded length", minimum=1)
        if cv.get("external data", "true").lower() not in {"true", "1"}:
            raise ValueError("imzML external data must be true")
    else:
        binary = element.find("mzml:binary", _NS)
        offset = _integer(binary.text.strip() if binary is not None and binary.text else None,
                          "legacy binary offset")
        length = _integer(default_len, "legacy defaultArrayLength", minimum=1)
        encoded = length * np.dtype(types[0]).itemsize
    array = _Array(offset, length, types[0], external)
    if encoded != array.nbytes:
        raise ValueError("imzML external encoded length does not match array length and data type")
    if offset + array.nbytes > file_size:
        raise ValueError("Truncated imzML IBD: array extends beyond the binary file")
    return array


def _read_array(handle, array: _Array) -> np.ndarray:
    handle.seek(array.offset)
    data = handle.read(array.nbytes)
    if len(data) != array.nbytes:
        raise ValueError("Truncated imzML IBD while reading binary array")
    return np.frombuffer(data, dtype=array.dtype)


@register_reader
class ImzMLReader(BaseReader):
    """Continuous-mode imzML reader; processed spectra need an explicit resampler."""

    def read(self, path: Path, **kwargs) -> SpectrumDataset:
        path = Path(path)
        ibd_path = path.with_suffix(".ibd")
        if not ibd_path.exists():
            raise FileNotFoundError(f"Binary file not found: {ibd_path}")
        progress = kwargs.get("progress_cb")
        if progress:
            progress(0.0)
        root = ET.parse(path).getroot()
        groups = {}
        for group in root.findall("mzml:referenceableParamGroupList/mzml:referenceableParamGroup", _NS):
            group_id = group.get("id", "")
            if not group_id or group_id in groups:
                raise ValueError("Missing or duplicate imzML referenceableParamGroup id")
            groups[group_id] = _cv_params(group, {})
        file_cv = _cv_params(root.find("mzml:fileDescription/mzml:fileContent", _NS), groups)
        if "processed" in file_cv:
            raise ValueError("Only continuous-mode imzML (a shared m/z axis) is supported")
        file_size = ibd_path.stat().st_size
        pixels = []
        polarities = set()
        spectra = root.findall(".//mzml:spectrum", _NS)
        for index, spectrum in enumerate(spectra):
            scan = spectrum.find("mzml:scanList/mzml:scan", _NS)
            scan_cv = _cv_params(scan, groups)
            coords = tuple(_integer(scan_cv.get(f"position {axis}"), f"position {axis}")
                           for axis in ("x", "y"))
            z = _integer(scan_cv.get("position z", "1"), "position z")
            cv = {**file_cv, **_cv_params(spectrum, groups), **scan_cv}
            for name, polarity in (("positive scan", "Positive"), ("negative scan", "Negative")):
                if name in cv:
                    polarities.add(polarity)
            arrays = {}
            for element in spectrum.findall("mzml:binaryDataArrayList/mzml:binaryDataArray", _NS):
                array_cv = _cv_params(element, groups)
                kinds = [kind for kind in ("m/z array", "intensity array") if kind in array_cv]
                if not kinds:
                    continue
                if len(kinds) != 1 or kinds[0] in arrays:
                    raise ValueError("Duplicate or ambiguous imzML binary array kind")
                arrays[kinds[0]] = _array_info(element, array_cv,
                                               spectrum.get("defaultArrayLength", "0"), file_size)
            if set(arrays) != {"m/z array", "intensity array"}:
                raise ValueError("Each imzML spectrum requires m/z and intensity arrays")
            pixels.append((coords, z, arrays["m/z array"], arrays["intensity array"]))
            if progress:
                progress(0.2 * (index + 1) / len(spectra))
        if not pixels:
            raise ValueError("No pixel spectra found in imzML file")
        if len(polarities) > 1:
            raise ValueError("Mixed-polarity imzML cannot share a single dataset polarity")
        if len({px[1] for px in pixels}) > 1:
            raise ValueError("Multiple imzML z positions are not supported by the 2D reader")
        encodings = {array.external for px in pixels for array in px[2:]}
        if len(encodings) != 1:
            raise ValueError("Mixed standard and legacy imzML binary encodings")
        external = encodings.pop()
        origin = 1 if external else 0
        coords = [(xy[0] - origin, xy[1] - origin) for xy, *_ in pixels]
        if min(min(xy) for xy in coords) < 0:
            raise ValueError("Standard imzML pixel positions are one-based (start at 1)")
        if len(set(coords)) != len(coords):
            raise ValueError("Duplicate imzML pixel coordinates would overwrite spectra")
        width = max(x for x, _ in coords) + 1
        height = max(y for _, y in coords) + 1
        # Float32 inputs stay float32; wider or integer inputs avoid lossy downcasts.
        cube_dtype = np.result_type(*(np.dtype(px[3].dtype) for px in pixels))
        n_bins = pixels[0][2].length
        if width * height * n_bins * cube_dtype.itemsize > _MAX_CUBE_BYTES:
            raise ValueError("imzML dense cube exceeds the 512 MiB in-memory reader limit")
        for _, _, mz, intensity in pixels:
            if mz.length != n_bins or intensity.length != n_bins:
                raise ValueError("Only continuous-mode imzML with equal array lengths is supported")

        with ibd_path.open("rb") as handle:
            uuid_text = file_cv.get("universally unique identifier")
            if uuid_text is not None:
                try:
                    expected_uuid = UUID(uuid_text).bytes
                except ValueError as exc:
                    raise ValueError("Invalid imzML IBD UUID") from exc
                if handle.read(16) != expected_uuid:
                    raise ValueError("imzML and IBD UUID mismatch: binary file belongs to another dataset")
            mass_axis = _read_array(handle, pixels[0][2]).astype(np.float64)
            if not np.isfinite(mass_axis).all() or (mass_axis < 0).any() or (np.diff(mass_axis) <= 0).any():
                raise ValueError("imzML m/z axis must be finite, nonnegative and strictly increasing")
            cube = np.zeros((1, height, width, n_bins), dtype=cube_dtype)
            checked_axes = {pixels[0][2]}
            for index, ((_, _, mz, intensity), (x, y)) in enumerate(zip(pixels, coords)):
                if mz not in checked_axes:
                    if not np.array_equal(_read_array(handle, mz), mass_axis):
                        raise ValueError("Only continuous-mode imzML with one common m/z axis is supported")
                    checked_axes.add(mz)
                values = _read_array(handle, intensity)
                if not np.isfinite(values).all():
                    raise ValueError(f"Non-finite imzML intensity at pixel ({x + origin}, {y + origin})")
                cube[0, y, x, :] = values
                if progress:
                    progress(0.2 + 0.8 * (index + 1) / len(pixels))

        return SpectrumDataset(
            metadata=DatasetMetadata(
                instrument="imzML", polarity=next(iter(polarities), "Unknown"),
                image_shape=(height, width),
                mass_range_amu=(float(mass_axis[0]), float(mass_axis[-1])),
                n_cycles=1, is_depth_profile=False, ion_species="", calibration=None,
                source_path=str(path), pixel_size_um=0.0,
                raw_metadata={"imzml_coordinate_origin": origin, "imzml_mode": "continuous",
                              "imzml_z_position": pixels[0][1]},
            ), mass_axis=mass_axis, spectra_cube=cube,
        )

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() == ".imzml"

    @staticmethod
    def file_extensions() -> list[str]:
        return [".imzml"]
