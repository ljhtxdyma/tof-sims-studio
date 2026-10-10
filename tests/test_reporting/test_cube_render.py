"""Deterministic cube renderer contracts (reporting/cube_render.py)."""
from __future__ import annotations

import numpy as np

from tof_sims_studio.reporting import cube_render


def _png_array(path):
    from PIL import Image

    return np.asarray(Image.open(path).convert("RGB"))


def test_sparse_volume_uses_points_mode(tmp_path):
    vol = np.zeros((4, 16, 16), dtype=np.uint32)
    vol[1, 2, 3] = 1
    vol[2, 12, 11] = 1
    info = cube_render.render_ion_cube(vol, tmp_path / "cube.png", "#1f77b4", "X")
    assert info["mode"] == "points"
    assert info["total_counts"] == 2
    arr = _png_array(tmp_path / "cube.png")
    bg = np.array([int(c * 255) for c in cube_render.BG])
    assert np.abs(arr.astype(int) - bg).max(axis=2).max() > 10  # not blank


def test_empty_volume_renders_transparent(tmp_path):
    vol = np.zeros((4, 16, 16), dtype=np.uint32)
    geo = cube_render._grid_geometry(vol.shape)
    rgba, meta = cube_render._render_volume(vol, (0.5, 0.1, 0.1), geo)
    assert meta["p98"] == 0.0
    assert float(rgba[..., 3].max()) == 0.0
    info = cube_render.render_ion_cube(vol, tmp_path / "empty.png", "#1f77b4")
    assert info["total_counts"] == 0


def test_density_scales_alpha_and_color_saturation():
    """Lower local ion density must render more translucent and paler.

    Scenario mirrors the accepted QW-band look: a dense block plus two
    thin off-diagonal layers at ~50% and ~11% occupancy. Camera rays
    through the layers must not cross the block, so the layers sit off
    the x == y diagonal (ray direction decreases x and y together).
    """
    vol = np.zeros((8, 24, 24), dtype=np.float32)
    vol[:, 4:12, 4:12] = 1.0                       # dense slab block
    lo = np.zeros((2, 6, 6), dtype=np.float32)
    lo[:, ::3, ::3] = 1.0                          # ~11% density layer
    hi = np.zeros((2, 6, 6), dtype=np.float32)
    hi[:, ::2, :] = 1.0                            # 50% density layer
    vol[0:2, 2:8, 16:22] = lo
    vol[0:2, 16:22, 2:8] = hi
    base = (0.8, 0.1, 0.1)
    geo = cube_render._grid_geometry(vol.shape)
    rgba, meta = cube_render._render_volume(vol, base, geo)
    assert meta["p98"] > 0 and meta["tau"] > 0

    zs = geo["zs"]

    def probe(x, y, wz):
        col, row, _ = cube_render.world_to_screen(np.array([x, y, wz]), geo)
        return int(row[0]), int(col[0])

    row_d, col_d = probe(8.0, 8.0, (vol.shape[0] - 1 - 3) * zs)
    row_lo, col_lo = probe(19.0, 5.0, (vol.shape[0] - 1) * zs)
    row_hi, col_hi = probe(5.0, 19.0, (vol.shape[0] - 1) * zs)
    a_dense = float(rgba[row_d, col_d, 3])
    a_lo = float(rgba[row_lo, col_lo, 3])
    a_hi = float(rgba[row_hi, col_hi, 3])
    assert a_dense > 0.95
    assert a_lo < 0.85                             # sparsest layer stays translucent
    assert a_lo < a_hi < a_dense                   # opacity grows with density

    rgb_dense = rgba[row_d, col_d, :3]
    rgb_sparse = rgba[row_lo, col_lo, :3]
    dist_dense = float(np.linalg.norm(rgb_dense - np.asarray(base)))
    dist_sparse = float(np.linalg.norm(rgb_sparse - np.asarray(base)))
    assert dist_dense < dist_sparse  # dense pixel keeps the saturated ion color


def test_render_is_deterministic(tmp_path):
    rng = np.random.default_rng(7)
    vol = (rng.random((5, 12, 12)) > 0.6).astype(np.uint32)
    first, second = tmp_path / "a.png", tmp_path / "b.png"
    cube_render.render_ion_cube(vol, first, "#2ca02c")
    cube_render.render_ion_cube(vol, second, "#2ca02c")
    assert np.array_equal(_png_array(first), _png_array(second))


def test_axis_icon_written(tmp_path):
    out = tmp_path / "axis.png"
    cube_render.make_axis_icon(out)
    from PIL import Image

    img = Image.open(out)
    assert img.mode == "RGBA" and img.width > 50
