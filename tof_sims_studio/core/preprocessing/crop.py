"""Spatial cropping operations for TOF-SIMS datasets."""
from __future__ import annotations

import copy

import numpy as np

from tof_sims_studio.core.data_model import SpectrumDataset


def crop_rectangle(
    dataset: SpectrumDataset, *, x0: int, x1: int, y0: int, y1: int
) -> np.ndarray:
    """Create a rectangular crop mask clipped to the image extent.

    A rectangle completely outside the image or with reversed bounds is empty;
    negative coordinates are geometric bounds, never NumPy wraparound indices.
    """
    h, w = dataset.image_shape
    mask = np.zeros((h, w), dtype=bool)
    mask[max(0, min(h, y0)):max(0, min(h, y1)),
         max(0, min(w, x0)):max(0, min(w, x1))] = True
    return mask


def crop_circle(
    dataset: SpectrumDataset, *, cx: int, cy: int, radius: int
) -> np.ndarray:
    """Create a circular crop mask."""
    h, w = dataset.image_shape
    yy, xx = np.ogrid[:h, :w]
    dist_sq = (xx - cx) ** 2 + (yy - cy) ** 2
    return dist_sq <= radius ** 2


def crop_central_fraction(
    dataset: SpectrumDataset, *, fraction: float = 0.8
) -> np.ndarray:
    """Create a central fraction crop mask."""
    fraction = max(0.0, min(1.0, fraction))
    h, w = dataset.image_shape
    margin_y = int(round(h * (1.0 - fraction) / 2.0))
    margin_x = int(round(w * (1.0 - fraction) / 2.0))
    mask = np.zeros((h, w), dtype=bool)
    mask[margin_y:h - margin_y, margin_x:w - margin_x] = True
    return mask


def crop_polygon(
    dataset: SpectrumDataset, *, vertices: list[tuple[int, int]]
) -> np.ndarray:
    """Create a polygon crop mask using vectorized ray casting."""
    h, w = dataset.image_shape
    n = len(vertices)
    if n < 3:
        return np.zeros((h, w), dtype=bool)

    verts = np.array(vertices, dtype=np.float64)
    xs = verts[:, 0]
    ys = verts[:, 1]

    yy, xx = np.mgrid[:h, :w].astype(np.float64)

    mask = np.zeros((h, w), dtype=bool)
    j = n - 1
    for i in range(n):
        cond = (ys[i] > yy) != (ys[j] > yy)
        slope = (xs[j] - xs[i]) * (yy - ys[i]) / (ys[j] - ys[i] + 1e-15) + xs[i]
        mask ^= cond & (xx < slope)
        j = i

    return mask


def apply_mask_to_dataset(
    dataset: SpectrumDataset, mask: np.ndarray
) -> SpectrumDataset:
    """Apply a crop mask to a dataset, zeroing out masked pixels.
    Returns a new SpectrumDataset (does not modify the original).
    """
    if dataset.spectra_cube is None:
        raise ValueError("Dataset has no spectra data")
    new_cube = dataset.spectra_cube.copy()
    for cycle in range(new_cube.shape[0]):
        inverted = ~mask
        new_cube[cycle][inverted, :] = 0

    return SpectrumDataset(
        metadata=copy.copy(dataset.metadata),
        mass_axis=dataset.mass_axis,
        spectra_cube=new_cube,
        raw_event_compatible=False,
    )


def crop_mask_from_options(
    dataset: SpectrumDataset, options: dict[str, object]
) -> np.ndarray:
    """Build a crop mask from ROI dialog options.

    Supported modes: ``rectangle`` (x0/x1/y0/y1), ``circle`` (cx/cy/radius)
    and ``central_fraction`` (fraction).
    """
    mode = str(options.get("mode", "rectangle"))
    if mode == "rectangle":
        x0 = int(options.get("x0", 0))
        x1 = int(options.get("x1", 0))
        y0 = int(options.get("y0", 0))
        y1 = int(options.get("y1", 0))
        if x1 <= x0 or y1 <= y0:
            raise ValueError("Rectangle crop requires x1 > x0 and y1 > y0.")
        return crop_rectangle(dataset, x0=x0, x1=x1, y0=y0, y1=y1)
    if mode == "circle":
        return crop_circle(
            dataset,
            cx=int(options.get("cx", 0)),
            cy=int(options.get("cy", 0)),
            radius=int(options.get("radius", 1)),
        )
    if mode == "central_fraction":
        return crop_central_fraction(
            dataset,
            fraction=float(options.get("fraction", 0.8)),
        )
    raise ValueError(f"Unsupported crop mode: {mode}")


def crop_parameters_for_record(options: dict[str, object]) -> dict[str, object]:
    """Shape ROI crop options into auditable operation-record parameters."""
    mode = str(options.get("mode", "rectangle"))
    parameters: dict[str, object] = {"Mode": mode}
    if mode == "rectangle":
        parameters.update(
            {
                "X start (px)": int(options.get("x0", 0)),
                "X end (px)": int(options.get("x1", 0)),
                "Y start (px)": int(options.get("y0", 0)),
                "Y end (px)": int(options.get("y1", 0)),
            }
        )
    elif mode == "circle":
        parameters.update(
            {
                "Center X (px)": int(options.get("cx", 0)),
                "Center Y (px)": int(options.get("cy", 0)),
                "Radius (px)": int(options.get("radius", 0)),
            }
        )
    elif mode == "central_fraction":
        parameters["Central fraction"] = float(options.get("fraction", 0.8))
    if options.get("output_path"):
        parameters["Cropped RAW output"] = str(options["output_path"])
    return parameters
