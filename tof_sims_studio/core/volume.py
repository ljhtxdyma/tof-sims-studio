"""3D TOF-SIMS volume data sources and display preprocessing."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np


@dataclass(frozen=True)
class VolumePeak:
    """Metadata for one 3D ion volume."""

    key: str
    index: int
    label: str
    mass: float | None
    ion_mode: str
    source_file: str
    file_path: Path
    shape: tuple[int, int, int] | None = None


@dataclass(frozen=True)
class VolumeDisplayData:
    """Prepared volume data and napari contrast limits."""

    data: np.ndarray
    contrast_limits: tuple[float, float]


class VolumeDataSource:
    """Common interface for lazy 3D TOF-SIMS peak-volume sources."""

    def __init__(self, cache_size: int = 2):
        self._cache_size = max(0, int(cache_size))
        self._cache: OrderedDict[tuple[str, float], np.ndarray] = OrderedDict()
        self.peaks: list[VolumePeak] = []
        self.skipped_files: list[Path] = []
        self.ion_mode = "unknown"
        self.source_path: Path | None = None

    @property
    def cached_peak_count(self) -> int:
        return len(self._cache)

    def get_volume(self, peak: str | int, crop_fraction: float = 1.0) -> np.ndarray:
        resolved = self._resolve_peak(peak)
        crop = _normalize_crop_fraction(crop_fraction)
        cache_key = (resolved.key, crop)
        cached = self._cache.get(cache_key)
        if cached is not None:
            self._cache.move_to_end(cache_key)
            return cached

        volume = self._read_volume(resolved, crop)
        if self._cache_size > 0:
            self._cache[cache_key] = volume
            self._cache.move_to_end(cache_key)
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return volume

    def depth_profile(self, peak: str | int, crop_fraction: float = 1.0) -> np.ndarray:
        volume = self.get_volume(peak, crop_fraction=crop_fraction)
        return np.asarray(volume.sum(axis=(1, 2)), dtype=np.float64)

    def normalized_depth_profile(
        self,
        peak: str | int,
        *,
        normalizer: str | int = "All",
        crop_fraction: float = 1.0,
    ) -> np.ndarray:
        numerator = self.depth_profile(peak, crop_fraction=crop_fraction)
        denominator = self.depth_profile(normalizer, crop_fraction=crop_fraction)
        return np.divide(
            numerator,
            denominator,
            out=np.zeros_like(numerator, dtype=np.float64),
            where=denominator != 0,
        )

    def peak_by_label(self, label: str) -> VolumePeak | None:
        try:
            return self._resolve_peak(label)
        except KeyError:
            return None

    def close(self) -> None:
        self._cache.clear()

    def _resolve_peak(self, peak: str | int) -> VolumePeak:
        if isinstance(peak, int):
            for item in self.peaks:
                if item.index == peak:
                    return item
            if 0 <= peak < len(self.peaks):
                return self.peaks[peak]
            raise KeyError(f"Peak index not found: {peak}")

        normalized = peak.casefold()
        for item in self.peaks:
            if item.key.casefold() == normalized or item.label.casefold() == normalized:
                return item
        raise KeyError(f"Peak not found: {peak}")

    def _read_volume(self, peak: VolumePeak, crop_fraction: float) -> np.ndarray:
        raise NotImplementedError


class NPZVolumeDataSource(VolumeDataSource):
    """Lazy reader for extracted ``peak_*.npz`` 3D volumes."""

    def __init__(self, path: str | Path, cache_size: int = 2):
        super().__init__(cache_size=cache_size)
        self.source_path = Path(path)
        self._files = self._discover_npz_files(self.source_path)
        self._load_metadata()

    @staticmethod
    def _discover_npz_files(path: Path) -> list[Path]:
        if path.is_file():
            return [path]
        files = sorted(path.glob("peak_*.npz"))
        return files if files else sorted(path.glob("*.npz"))

    def _load_metadata(self) -> None:
        for position, path in enumerate(self._files):
            try:
                with np.load(path, allow_pickle=False) as data:
                    label = _scalar_text(data, "peak_label", path.stem)
                    index = _scalar_int(data, "peak_index", position)
                    mass = _scalar_float_or_none(data, "peak_mass")
                    ion_mode = _scalar_text(data, "ion_mode", "unknown")
                    source_file = _scalar_text(data, "source_file", path.name)
                    shape = _shape_from_npz(data)
            except Exception:
                self.skipped_files.append(path)
            else:
                self.ion_mode = ion_mode
                self.peaks.append(
                    VolumePeak(
                        key=_unique_peak_key(label, index, existing=(p.key for p in self.peaks)),
                        index=index,
                        label=label,
                        mass=mass,
                        ion_mode=ion_mode,
                        source_file=source_file,
                        file_path=path,
                        shape=shape,
                    )
                )

    def _read_volume(self, peak: VolumePeak, crop_fraction: float) -> np.ndarray:
        with np.load(peak.file_path, allow_pickle=False) as data:
            volume = np.asarray(data["data"])
        return _center_crop_xyz(volume, crop_fraction)


class H5VolumeDataSource(VolumeDataSource):
    """Lazy reader for H5 volume cubes with PeakData/PeakTable layout."""

    def __init__(self, path: str | Path, cache_size: int = 2):
        super().__init__(cache_size=cache_size)
        self.source_path = Path(path)
        self.original_shape: tuple[int, int, int] | None = None
        self._load_metadata()

    def _load_metadata(self) -> None:
        h5py = _require_h5py()
        with h5py.File(self.source_path, "r") as h5:
            peak_data = h5["PeakData/PeakData"]
            peak_table = h5["PeakData/PeakTable"]
            n_z, n_y, n_x, n_peaks = peak_data.shape
            self.original_shape = (int(n_z), int(n_y), int(n_x))
            self.ion_mode = _decode_text(h5.attrs.get("IonMode", "unknown"))

            for idx in range(int(n_peaks)):
                row = peak_table[idx]
                label = _peak_table_value(row, "label", default=f"m/z={idx}")
                mass = _peak_table_float(row, "mass")
                self.peaks.append(
                    VolumePeak(
                        key=_unique_peak_key(label, idx, existing=(p.key for p in self.peaks)),
                        index=idx,
                        label=label,
                        mass=mass,
                        ion_mode=self.ion_mode,
                        source_file=self.source_path.name,
                        file_path=self.source_path,
                        shape=self.original_shape,
                    )
                )

    def _read_volume(self, peak: VolumePeak, crop_fraction: float) -> np.ndarray:
        h5py = _require_h5py()
        with h5py.File(peak.file_path, "r") as h5:
            dataset = h5["PeakData/PeakData"]
            y_slice, x_slice = _center_crop_slices(dataset.shape[1], dataset.shape[2], crop_fraction)
            return np.asarray(dataset[:, y_slice, x_slice, peak.index])


def open_volume_data_source(path: str | Path) -> VolumeDataSource:
    """Open a supported 3D volume source from a directory or file."""

    source = Path(path)
    if source.is_dir() or source.suffix.lower() == ".npz":
        return NPZVolumeDataSource(source)
    if source.suffix.lower() in {".h5", ".hdf5"}:
        return H5VolumeDataSource(source)
    raise ValueError(f"Unsupported 3D volume source: {source}")


def preprocess_volume_for_display(
    volume: np.ndarray,
    *,
    downsample: int = 1,
    log_scale: bool = True,
    percentile_range: tuple[float, float] = (90.0, 99.9),
) -> VolumeDisplayData:
    """Prepare one volume for 3D display without modifying the source array."""

    factor = max(1, int(downsample))
    prepared = np.asarray(volume)
    if factor > 1:
        prepared = _mean_pool_3d(prepared, factor)
    prepared = prepared.astype(np.float32, copy=False)
    if log_scale:
        prepared = np.log1p(np.clip(prepared, a_min=0, a_max=None))

    if prepared.size == 0:
        return VolumeDisplayData(prepared, (0.0, 1.0))

    low, high = percentile_range
    vmin = float(np.percentile(prepared, low))
    vmax = float(np.percentile(prepared, high))
    if not np.isfinite(vmin) or not np.isfinite(vmax) or vmin >= vmax:
        vmin = float(np.nanmin(prepared))
        vmax = float(np.nanmax(prepared))
    if vmin == vmax:
        vmax = vmin + 1.0
    return VolumeDisplayData(prepared, (vmin, vmax))


def default_iso_threshold(volume: np.ndarray, percentile: float = 60.0) -> float:
    """Suggest an iso-surface threshold as a percentile of the nonzero voxels.

    Returns 0.0 for an empty or all-zero volume. The result always lies within
    the data range, making it a safe default for napari ``rendering="iso"``.
    """
    arr = np.asarray(volume, dtype=np.float64)
    nonzero = arr[arr > 0.0]
    if nonzero.size == 0:
        return 0.0
    return float(np.percentile(nonzero, float(percentile)))


def dual_threshold_iso_model(
    volume: np.ndarray,
    lower_pct: float,
    upper_pct: float,
) -> tuple[np.ndarray, float, float]:
    """Build an iso-surface "model" from TOF-DR-style dual thresholds.

    ``lower_pct``/``upper_pct`` are percentages of the display data range
    (``min`` → ``max``). Returns ``(model_data, iso_threshold, ceiling)`` where
    ``model_data`` is the volume clipped at the upper ceiling (saturated voxels
    are flattened so they do not swallow the iso surface) and
    ``iso_threshold`` is the lower bound mapped onto the data range. Raises
    ``ValueError`` for an empty volume or ``lower >= upper``.
    """
    arr = np.asarray(volume, dtype=np.float32)
    if arr.size == 0:
        raise ValueError("empty volume")
    lo = float(np.clip(lower_pct, 0.0, 100.0))
    hi = float(np.clip(upper_pct, 0.0, 100.0))
    if not lo < hi:
        raise ValueError("lower threshold must be below the upper threshold")
    vmin = float(arr.min())
    vmax = float(arr.max())
    span = vmax - vmin
    threshold = vmin + lo / 100.0 * span
    ceiling = vmin + hi / 100.0 * span
    model = np.clip(arr, None, ceiling) if hi < 100.0 else arr
    return model, threshold, ceiling


def iso_surface_mesh(
    volume: np.ndarray, threshold: float
) -> tuple[np.ndarray, np.ndarray]:
    """Extract a triangle iso-surface mesh from a volume (marching cubes).

    Returns ``(vertices, faces)`` where vertices is ``(N, 3)`` float and faces is
    ``(M, 3)`` int (triangle vertex indices). This is the data the official
    TOF-DR ``.3DM`` model files store. Raises ``ValueError`` if ``threshold`` is
    outside the volume's data range (no surface exists).
    """
    from skimage.measure import marching_cubes

    vol = np.asarray(volume, dtype=np.float64)
    level = float(threshold)
    if not (vol.min() < level < vol.max()):
        raise ValueError(
            f"threshold {level} is outside the volume range "
            f"[{vol.min():.3g}, {vol.max():.3g}]"
        )
    verts, faces, _normals, _values = marching_cubes(vol, level=level)
    return np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int64)


def write_mesh_ply(vertices: np.ndarray, faces: np.ndarray, path: str | Path) -> Path:
    """Write a triangle mesh to an ASCII PLY file (opens in MeshLab/Blender/etc.)."""
    verts = np.asarray(vertices, dtype=np.float64)
    tris = np.asarray(faces, dtype=np.int64)
    path = Path(path)
    lines = [
        "ply",
        "format ascii 1.0",
        "comment TOF-SIMS Studio iso-surface model",
        f"element vertex {len(verts)}",
        "property float x",
        "property float y",
        "property float z",
        f"element face {len(tris)}",
        "property list uchar int vertex_indices",
        "end_header",
    ]
    lines.extend(f"{v[0]:.6f} {v[1]:.6f} {v[2]:.6f}" for v in verts)
    lines.extend(f"3 {int(f[0])} {int(f[1])} {int(f[2])}" for f in tris)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _mean_pool_3d(volume: np.ndarray, factor: int) -> np.ndarray:
    if factor <= 1 or any(size < factor for size in volume.shape[:3]):
        return volume
    z, y, x = volume.shape[:3]
    z2, y2, x2 = z // factor, y // factor, x // factor
    if min(z2, y2, x2) < 1:
        return volume
    trimmed = volume[: z2 * factor, : y2 * factor, : x2 * factor]
    return trimmed.reshape(z2, factor, y2, factor, x2, factor).mean(axis=(1, 3, 5))


def _center_crop_xyz(volume: np.ndarray, crop_fraction: float) -> np.ndarray:
    y_slice, x_slice = _center_crop_slices(volume.shape[-2], volume.shape[-1], crop_fraction)
    return volume[:, y_slice, x_slice]


def _center_crop_slices(n_y: int, n_x: int, crop_fraction: float) -> tuple[slice, slice]:
    crop = _normalize_crop_fraction(crop_fraction)
    if crop >= 1.0:
        return slice(None), slice(None)
    size_y = max(1, int(n_y * crop))
    size_x = max(1, int(n_x * crop))
    y0 = max(0, (n_y - size_y) // 2)
    x0 = max(0, (n_x - size_x) // 2)
    return slice(y0, y0 + size_y), slice(x0, x0 + size_x)


def _normalize_crop_fraction(crop_fraction: float) -> float:
    if crop_fraction <= 0:
        return 1.0
    return min(1.0, float(crop_fraction))


def _shape_from_npz(data) -> tuple[int, int, int] | None:
    for key in ("extracted_shape", "original_shape"):
        if key in data.files:
            values = np.asarray(data[key]).astype(int).ravel()
            if values.size >= 3:
                return tuple(int(value) for value in values[:3])
    return None


def _scalar_text(data, key: str, default: str) -> str:
    if key not in data.files:
        return default
    return _decode_text(np.asarray(data[key]).item())


def _scalar_int(data, key: str, default: int) -> int:
    if key not in data.files:
        return default
    return int(np.asarray(data[key]).item())


def _scalar_float_or_none(data, key: str) -> float | None:
    if key not in data.files:
        return None
    return float(np.asarray(data[key]).item())


def _decode_text(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace").strip("\x00").strip()
    return str(value).strip("\x00").strip()


def _peak_table_value(row, field: str, default: str) -> str:
    try:
        if row.dtype.fields and field in row.dtype.fields:
            return _decode_text(row[field])
    except AttributeError:
        pass
    return default


def _peak_table_float(row, field: str) -> float | None:
    try:
        if row.dtype.fields and field in row.dtype.fields:
            return float(row[field])
    except AttributeError:
        pass
    return None


def _unique_peak_key(label: str, index: int, existing: Iterable[str]) -> str:
    current = set(existing)
    if label not in current:
        return label
    return f"{label}_{index}"


def _require_h5py():
    try:
        import h5py
    except ImportError as exc:
        raise ImportError("h5py is required to open H5 TOF-SIMS volumes") from exc
    return h5py
