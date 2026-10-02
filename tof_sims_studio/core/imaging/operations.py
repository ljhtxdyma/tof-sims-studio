"""Ion-image operations matching the official TOF-DR Image Viewer.

* :func:`scalar_op` / :func:`image_op` — image arithmetic (Operations Viewer)
* :func:`topographic_strip` — topographic stripping to flatten morphology
* :func:`rgb_overlay` — RGB channel composite (Overlay Viewer)
* :func:`linescan` — intensity profile along a line with averaging width
* :func:`bin_image` — block-sum pixel binning for noise reduction (Bin 2/4/8)
"""
from __future__ import annotations

import numpy as np

_SCALAR_OPS = ("add", "subtract", "multiply", "divide")
_IMAGE_OPS = ("add", "subtract", "multiply", "divide")


def bin_image(image: np.ndarray, factor: int) -> np.ndarray:
    """Block-sum an image by an integer pixel factor (TOF-DR "Bin").

    Counts are conserved (summed, not averaged) so the binned image stays in
    the same units; edge pixels that do not fill a complete block are cropped.
    """
    factor = int(factor)
    if factor < 2:
        raise ValueError("bin factor must be >= 2")
    arr = np.asarray(image, dtype=np.float64)
    if arr.ndim != 2:
        raise ValueError("bin_image expects a 2D image")
    height, width = arr.shape
    cropped_h = height - height % factor
    cropped_w = width - width % factor
    if cropped_h < factor or cropped_w < factor:
        raise ValueError("image is smaller than one bin block")
    cropped = arr[:cropped_h, :cropped_w]
    return cropped.reshape(
        cropped_h // factor, factor, cropped_w // factor, factor
    ).sum(axis=(1, 3))


def scalar_op(image: np.ndarray, op: str, value: float) -> np.ndarray:
    """Apply a scalar arithmetic operation to an image.

    ``subtract`` clamps negative results to zero (matching the instrument's
    non-negative intensity constraint); ``divide`` by zero yields zeros.
    """
    if op not in _SCALAR_OPS:
        raise ValueError(f"unknown scalar op: {op!r}")
    arr = np.asarray(image, dtype=np.float64)
    value = float(value)
    if op == "add":
        return arr + value
    if op == "subtract":
        return np.clip(arr - value, 0.0, None)
    if op == "multiply":
        return arr * value
    # divide
    if value == 0.0:
        return np.zeros_like(arr)
    return arr / value


def image_op(left: np.ndarray, right: np.ndarray, op: str) -> np.ndarray:
    """Apply a pixel-wise binary operation between two images.

    ``subtract`` clamps negatives to zero; ``divide`` is ``left / right`` with
    zero-denominator pixels returning zero (both per the official viewer notes).
    """
    if op not in _IMAGE_OPS:
        raise ValueError(f"unknown image op: {op!r}")
    a = np.asarray(left, dtype=np.float64)
    b = np.asarray(right, dtype=np.float64)
    if a.shape != b.shape:
        raise ValueError("images must have the same shape")
    if op == "add":
        return a + b
    if op == "subtract":
        return np.clip(a - b, 0.0, None)
    if op == "multiply":
        return a * b
    # divide (left / right), zero-safe
    out = np.zeros_like(a)
    nonzero = b != 0.0
    out[nonzero] = a[nonzero] / b[nonzero]
    return out


def topographic_strip(
    species: np.ndarray, total: np.ndarray, *, scale: float = 100.0
) -> np.ndarray:
    """Topographic strip image (flattens morphology, keeps chemical contrast).

    Implements the official TOF-DR formula::

        (Species - 1) * (Total / Species) * X
        -------------------------------------
              (Total - Species) + 1

    Pixels with ``species <= 0`` are returned as 0 (undefined ratio).
    """
    s = np.asarray(species, dtype=np.float64)
    t = np.asarray(total, dtype=np.float64)
    if s.shape != t.shape:
        raise ValueError("species and total must have the same shape")
    out = np.zeros_like(s)
    valid = s > 0.0
    numerator = (s[valid] - 1.0) * (t[valid] / s[valid]) * float(scale)
    denominator = (t[valid] - s[valid]) + 1.0
    safe = denominator != 0.0
    idx = np.where(valid)
    rows, cols = idx[0][safe], idx[1][safe]
    out[rows, cols] = numerator[safe] / denominator[safe]
    return out


def rgb_overlay(
    red: np.ndarray,
    green: np.ndarray,
    blue: np.ndarray,
    *,
    normalize: bool = True,
) -> np.ndarray:
    """Composite three single-channel images into an ``(H, W, 3)`` uint8 RGB image.

    Each channel is independently scaled to 0-255 (when ``normalize``) so that a
    channel's brightest pixel maps to full intensity, matching the Overlay Viewer.
    """
    channels = [np.asarray(c, dtype=np.float64) for c in (red, green, blue)]
    shape = channels[0].shape
    if any(c.shape != shape for c in channels):
        raise ValueError("red, green and blue must have the same shape")
    scaled = []
    for channel in channels:
        if normalize:
            peak = float(channel.max())
            chan = channel / peak * 255.0 if peak > 0 else np.zeros_like(channel)
        else:
            chan = np.clip(channel, 0.0, 255.0)
        scaled.append(np.clip(chan, 0.0, 255.0))
    return np.stack(scaled, axis=-1).astype(np.uint8)


def linescan(
    image: np.ndarray,
    start: tuple[float, float],
    end: tuple[float, float],
    *,
    width: int = 1,
) -> tuple[np.ndarray, np.ndarray]:
    """Sample an intensity profile along a line from ``start`` to ``end``.

    ``start`` / ``end`` are ``(row, col)`` coordinates. ``width`` averages over a
    perpendicular band (pixels). Returns ``(distances, intensities)`` where
    distances are the cumulative Euclidean distance along the line.
    """
    from skimage.measure import profile_line

    arr = np.asarray(image, dtype=np.float64)
    intensities = profile_line(
        arr, tuple(start), tuple(end), linewidth=int(width), mode="constant"
    )
    span = float(np.hypot(end[0] - start[0], end[1] - start[1]))
    distances = np.linspace(0.0, span, len(intensities))
    return distances, np.asarray(intensities, dtype=np.float64)
