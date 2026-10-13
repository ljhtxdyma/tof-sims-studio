"""Deterministic cube renderer contracts (reporting/cube_render.py)."""
from __future__ import annotations

import numpy as np
import pytest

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


def _three_density_volume():
    """Dense block + two off-diagonal layers at ~50% / ~11% occupancy."""
    vol = np.zeros((8, 24, 24), dtype=np.float32)
    vol[:, 4:12, 4:12] = 1.0
    lo = np.zeros((2, 6, 6), dtype=np.float32)
    lo[:, ::3, ::3] = 1.0
    hi = np.zeros((2, 6, 6), dtype=np.float32)
    hi[:, ::2, :] = 1.0
    vol[0:2, 2:8, 16:22] = lo
    vol[0:2, 16:22, 2:8] = hi
    return vol


def _alpha_at(rgba, geo, x, y, wz):
    col, row, _ = cube_render.world_to_screen(np.array([x, y, wz]), geo)
    return float(rgba[int(row[0]), int(col[0]), 3])


def test_validate_render_params_bounds():
    defaults = cube_render.validate_render_params(None)
    assert defaults == cube_render.CubeRenderParams()
    tuned = cube_render.validate_render_params({"gamma": 1.2, "smooth_xy": None})
    assert tuned.gamma == pytest.approx(1.2)
    assert tuned.smooth_xy is None
    assert tuned.tau_target == cube_render.TAU_TARGET
    for bad in ({"gamma": 99.0}, {"gamma": float("nan")}, {"gamma": "high"},
                {"brightness": 1.0}, {"floor": 0.9}):
        try:
            cube_render.validate_render_params(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted invalid params: {bad}")


def test_gamma_and_floor_control_sparse_opacity():
    vol = _three_density_volume()
    geo = cube_render._grid_geometry(vol.shape)
    wz = (vol.shape[0] - 1) * geo["zs"]

    low_gamma = cube_render.CubeRenderParams(gamma=0.3)
    high_gamma = cube_render.CubeRenderParams(gamma=1.5)
    rgba_lo, _ = cube_render._render_volume(vol, (0.8, 0.1, 0.1), geo, low_gamma)
    rgba_hi, _ = cube_render._render_volume(vol, (0.8, 0.1, 0.1), geo, high_gamma)
    a_lo = _alpha_at(rgba_lo, geo, 19.0, 5.0, wz)
    a_hi = _alpha_at(rgba_hi, geo, 19.0, 5.0, wz)
    assert a_lo > a_hi                       # higher gamma dims sparse layers
    assert _alpha_at(rgba_hi, geo, 8.0, 8.0, (vol.shape[0] - 1 - 3) * geo["zs"]) > 0.95

    floored = cube_render.CubeRenderParams(floor=0.4)
    rgba_fl, _ = cube_render._render_volume(vol, (0.8, 0.1, 0.1), geo, floored)
    assert _alpha_at(rgba_fl, geo, 19.0, 5.0, wz) == 0.0    # sparse layer dropped
    assert _alpha_at(rgba_fl, geo, 8.0, 8.0, (vol.shape[0] - 1 - 3) * geo["zs"]) > 0.95


def test_camera_and_resolution_params():
    vol = _three_density_volume()
    front = cube_render._grid_geometry(vol.shape, azimuth=0.0, elevation=28.0)
    corner = cube_render._grid_geometry(vol.shape, azimuth=45.0, elevation=28.0)
    cols_a, _, _ = cube_render.world_to_screen(np.array([[0.0, 0.0, 0.0]]), front)
    cols_b, _, _ = cube_render.world_to_screen(np.array([[0.0, 0.0, 0.0]]), corner)
    assert abs(float(cols_a[0]) - float(cols_b[0])) > 1.0   # camera actually moved

    base = cube_render._grid_geometry(vol.shape, sigma=1.0)
    doubled = cube_render._grid_geometry(vol.shape, sigma=2.0)
    assert doubled["shape"][1] > int(1.5 * base["shape"][1])  # supersample scales grid


def test_render_records_params(tmp_path):
    vol = _three_density_volume()
    params = cube_render.CubeRenderParams(gamma=1.1, azimuth=30.0)
    info = cube_render.render_ion_cube(vol, tmp_path / "p.png", "#1f77b4", "X",
                                       params=params)
    assert info["params"]["gamma"] == pytest.approx(1.1)
    assert info["params"]["azimuth"] == pytest.approx(30.0)
    assert info["gamma"] == pytest.approx(1.1)
