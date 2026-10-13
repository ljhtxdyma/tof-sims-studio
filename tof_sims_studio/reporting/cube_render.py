"""Deterministic software 3D cube renderer for targeted-ion report volumes.

Why not napari: the attenuated-MIP viewer flattens the cube into a uniform
silhouette (no face shading, no edges) and needs a GL-capable platform, so
headless report jobs degrade to no figure at all. This renderer is pure
numpy + scipy + matplotlib (Agg): a glass cube with thin edges, per-ion
color, dense species as a count-proportional translucent volume (both color
depth and alpha scale with local ion density, so strong/weak layers read as
bands) with Lambert face shading, sparse species as point splats.

Camera: azimuth 45 deg (corner-on, front vertical edge centered), elevation
~28 deg, Z up. Cycle 0 (surface) is rendered at the TOP of the cube; the Z
display is stretched to cubic proportions (display only, not a physical
calibration). All figure text stays ASCII: the report's CJK font lives in
the PPTX text layer, not in matplotlib.

Every visual knob (gamma, opacity target, tint floor, clip percentile,
smoothing, camera angles, sparse splats, resolution) lives in
``CubeRenderParams`` with the accepted look as defaults, so the web tuner
and the report pipeline share one deterministic code path.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

import numpy as np

AZ_DEG = 45.0   # corner-on azimuth
EL_DEG = 28.0   # elevation above horizon
BG = (0.956, 0.969, 0.980)          # #F4F7FA, matches the light theme
EDGE = (0.23, 0.27, 0.31)           # dark slate edges
MARGIN = 14                          # px margin around the cube
SPARSE_OCCUPANCY = 0.02              # below -> point splats, above -> volume
GAMMA = 0.55        # perceptual lift on normalized density
TAU_TARGET = 8.0    # mean footprint ray reaches ~1 - exp(-8): the band's
                    # front surface dominates, so z-bands stay readable
TINT_MIX = 0.72     # density->0 color = base color mixed this far to white


@dataclass(frozen=True)
class CubeRenderParams:
    """User-tunable rendering knobs (napari-style); defaults = accepted look.

    ``smooth_xy=None`` keeps the adaptive occupancy-based smoothing;
    ``supersample`` scales output resolution (preview < 1, export > 1).
    """

    gamma: float = GAMMA
    tau_target: float = TAU_TARGET
    tint_mix: float = TINT_MIX
    clip_hi_pct: float = 98.0        # density normalization percentile
    floor: float = 0.0               # normalized density below -> dropped
    smooth_xy: float | None = None   # per-cycle-plane Gaussian sigma
    azimuth: float = AZ_DEG
    elevation: float = EL_DEG
    sparse_point_size: float = 0.8   # marker area pt^2 in points mode
    sparse_alpha: float = 1.0        # alpha multiplier in points mode
    supersample: float = 1.0


PARAM_RANGES = {
    "gamma": (0.2, 2.0),
    "tau_target": (0.5, 20.0),
    "tint_mix": (0.0, 0.95),
    "clip_hi_pct": (50.0, 99.9),
    "floor": (0.0, 0.5),
    "smooth_xy": (0.0, 3.0),
    "azimuth": (-180.0, 180.0),
    "elevation": (5.0, 85.0),
    "sparse_point_size": (0.2, 3.0),
    "sparse_alpha": (0.05, 1.0),
    "supersample": (0.3, 2.0),
}


def validate_render_params(raw) -> CubeRenderParams:
    """Dict -> CubeRenderParams with per-field bounds; rejects unknown keys."""
    if raw is None:
        return CubeRenderParams()
    if not isinstance(raw, Mapping):
        raise ValueError("render params must be a mapping of field -> value")
    unknown = set(raw) - set(PARAM_RANGES)
    if unknown:
        raise ValueError(f"unknown render param(s): {sorted(unknown)}")
    values = {}
    for name, (lo, hi) in PARAM_RANGES.items():
        if name not in raw:
            continue
        value = raw[name]
        if name == "smooth_xy" and value is None:
            values[name] = None
            continue
        try:
            value = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"render param {name} must be a number") from exc
        if not (math.isfinite(value) and lo <= value <= hi):
            raise ValueError(f"render param {name} must be within {lo}..{hi}")
        values[name] = value
    return CubeRenderParams(**values)


def _basis(az_deg: float = AZ_DEG, el_deg: float = EL_DEG):
    """Screen basis vectors in world (x, y, z): c=cube->camera, r=right, u=up."""
    az, el = math.radians(az_deg), math.radians(el_deg)
    c = np.array([math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)])
    f = -c  # camera forward (into the scene)
    up = np.array([0.0, 0.0, 1.0])
    r = np.cross(f, up)
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    u /= np.linalg.norm(u)  # screen up (has +z component)
    return c, f, r, u


def _grid_geometry(vol_shape, sigma=1.0, azimuth=AZ_DEG, elevation=EL_DEG):
    """Pixel grid (D, H, W) covering the rotated cube, plus affine params.

    World cube: x, y in [0, nx-1] / [0, ny-1], z in [0, (nz-1)*zs] with zs
    stretching cycles to cubic proportions; world z = 0 is the BOTTOM
    (deepest cycle), world z max is the surface (cycle 0 at top).
    """
    nz, ny, nx = vol_shape
    zs = (ny - 1) / max(nz - 1, 1)
    side = np.array([nx - 1, ny - 1, (nz - 1) * zs], dtype=float)
    c, f, r, u = _basis(azimuth, elevation)
    corners = np.array([[i, j, k] for i in (0, side[0]) for j in (0, side[1])
                        for k in (0, side[2])])
    center = side / 2.0
    rel = corners - center
    cols = rel @ r
    rows = -(rel @ u)       # screen down
    deps = rel @ f          # away from camera
    (d0, d1), (r0, r1), (c0, c1) = [(v.min(), v.max()) for v in (deps, rows, cols)]
    D = int(math.ceil((d1 - d0) * sigma)) + 2 * MARGIN
    H = int(math.ceil((r1 - r0) * sigma)) + 2 * MARGIN
    W = int(math.ceil((c1 - c0) * sigma)) + 2 * MARGIN
    return dict(zs=zs, side=side, center=center, basis=(c, f, r, u),
                origin=(d0, r0, c0), shape=(D, H, W), sigma=sigma)


def world_to_screen(p, geo):
    """World (x, y, z) point(s) -> (col, row) pixels and depth (away)."""
    c, f, r, u = geo["basis"]
    center = geo["center"]
    d0, r0, c0 = geo["origin"]
    sigma = geo["sigma"]
    rel = np.atleast_2d(p) - center
    col = (rel @ r - c0) * sigma + MARGIN
    row = (-(rel @ u) - r0) * sigma + MARGIN
    dep = (rel @ f - d0) * sigma + MARGIN
    return col, row, dep


def _cube_edges(geo):
    """12 cube edges as world-space endpoint pairs; flags hidden ones."""
    s = geo["side"]
    corners = {(i, j, k): np.array([i * s[0], j * s[1], k * s[2]])
               for i in (0, 1) for j in (0, 1) for k in (0, 1)}
    edges = []
    for a, b in [((0, 0, 0), (1, 0, 0)), ((0, 0, 0), (0, 1, 0)), ((0, 0, 0), (0, 0, 1)),
                 ((1, 1, 0), (0, 1, 0)), ((1, 1, 0), (1, 0, 0)), ((1, 1, 0), (1, 1, 1)),
                 ((1, 0, 1), (0, 0, 1)), ((1, 0, 1), (1, 0, 0)), ((1, 0, 1), (1, 1, 1)),
                 ((0, 1, 1), (0, 0, 1)), ((0, 1, 1), (0, 1, 0)), ((0, 1, 1), (1, 1, 1))]:
        # hidden = edges touching the far-bottom-back corner region (0,0,0) only
        hidden = a == (0, 0, 0) or b == (0, 0, 0)
        edges.append((corners[a], corners[b], hidden))
    return edges


def _visible_faces(geo):
    """The 3 camera-facing faces, each as 4 world corners (for glass tint)."""
    s = geo["side"]
    X, Y, Z = s
    return [
        [np.array(p) for p in [(0, 0, Z), (X, 0, Z), (X, Y, Z), (0, Y, Z)]],   # top
        [np.array(p) for p in [(X, 0, 0), (X, Y, 0), (X, Y, Z), (X, 0, Z)]],   # +x side
        [np.array(p) for p in [(0, Y, 0), (X, Y, 0), (X, Y, Z), (0, Y, Z)]],   # +y side
    ]


def _silhouette_mask(geo, H, W) -> np.ndarray:
    """Exact convex silhouette of the projected cube (display clip)."""
    from matplotlib.path import Path as MplPath

    s = geo["side"]
    corners = np.array([[i * s[0], j * s[1], k * s[2]]
                        for i in (0, 1) for j in (0, 1) for k in (0, 1)])
    cols, rows, _ = world_to_screen(corners, geo)
    pts = np.column_stack([cols, rows])
    order = np.lexsort((pts[:, 1], pts[:, 0]))
    p = pts[order]

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for pt in p:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], pt) <= 0:
            lower.pop()
        lower.append(pt)
    for pt in p[::-1]:
        while len(upper) >= 2 and cross(upper[-2], upper[-1], pt) <= 0:
            upper.pop()
        upper.append(pt)
    hull = np.array(lower[:-1] + upper[:-1])
    yy, xx = np.mgrid[0:H, 0:W]
    return MplPath(hull).contains_points(
        np.column_stack([xx.ravel(), yy.ravel()])).reshape(H, W)


def _render_volume(vol: np.ndarray, color_rgb, geo, params: CubeRenderParams | None = None):
    """Count-proportional emission-absorption compositing -> (RGBA, meta).

    Both the alpha AND the color of a voxel scale with its smoothed local
    density: C(w) = tint + (color - tint) * w with w = (density / p98) **
    GAMMA and a(w) = 1 - exp(-tau * w). Sparse voxels render pale and
    translucent, dense ones deep and opaque, so bright/dim layers (e.g.
    quantum wells) read as alternating bands instead of one saturated blob.

    Voxel counts are ~binary (0/1): the meaningful "amount" is the LOCAL hit
    density, so the field is normalized by the p98 of the smoothed density.
    Smoothing is per-cycle-plane only (z sigma = 0) and edge-replicating, so
    layer boundaries along the cycle axis stay sharp.
    """
    from scipy import ndimage

    params = params or CubeRenderParams()
    nz, ny, nx = vol.shape
    zs = geo["zs"]
    c, f, r, u = geo["basis"]
    D, H, W = geo["shape"]
    sigma = geo["sigma"]
    d0, r0, c0 = geo["origin"]
    cd = MARGIN - sigma * d0
    cr = MARGIN - sigma * r0
    cc = MARGIN - sigma * c0

    # affine: input (c, y, x) <- output (d, row, col)
    M = np.array([
        [-f[2] / (zs * sigma), u[2] / (zs * sigma), -r[2] / (zs * sigma)],
        [f[1] / sigma, -u[1] / sigma, r[1] / sigma],
        [f[0] / sigma, -u[0] / sigma, r[0] / sigma],
    ])
    center = geo["center"]
    w0 = center + (-cd * f + cr * u - cc * r) / sigma   # world at grid (0, 0, 0)
    offset = np.array([(nz - 1) - w0[2] / zs, w0[1], w0[0]])

    src = vol.astype(np.float32)
    if not np.any(src):
        empty = np.zeros((H, W, 4), dtype=np.float32)
        return empty, {"p98": 0.0, "gamma": params.gamma, "tau": 0.0}
    occ = float(np.count_nonzero(src)) / float(src.size)
    if params.smooth_xy is not None:
        sxy = params.smooth_xy
    else:
        sxy = 1.0 + 1.0 * float(np.clip((0.08 - occ) / 0.08, 0.0, 1.0))
    src = ndimage.gaussian_filter(src, sigma=(0.0, sxy, sxy), mode="nearest")
    nz_sm = src[src > 1e-12]
    ref = float(np.percentile(nz_sm, params.clip_hi_pct)) if nz_sm.size else 1.0
    ref = max(ref, 1e-9)
    np.clip(src / ref, 0.0, 1.0, out=src)
    view = ndimage.affine_transform(src, M, offset=offset, output_shape=(D, H, W),
                                    order=1, mode="constant", cval=0.0)
    del src
    np.power(view, params.gamma, out=view)               # w in [0, 1]
    if params.floor > 0.0:
        view[view < params.floor] = 0.0                  # contrast low cutoff

    # adaptive extinction: the mean footprint ray reaches ~99.97% opacity
    ray_sum = view.sum(axis=0)
    fp = ray_sum[ray_sum > 1e-6]
    mean_ray = float(fp.mean()) if fp.size else 1.0
    tau = float(np.clip(params.tau_target / max(mean_ray, 1e-6), 0.05, 1.0))

    # front-to-back compositing along the ray (d = away from camera).
    # Transmittance telescopes: prod(1 - a_k) = exp(-tau * cumsum(w)), so two
    # accumulators suffice because C_d = tint + (color - tint) * w_d.
    A1 = np.zeros((H, W), dtype=np.float32)              # sum of weights
    A2 = np.zeros((H, W), dtype=np.float32)              # sum of w * weight
    S = np.zeros((H, W), dtype=np.float32)               # cumsum of w (excl.)
    half = math.log(2.0) / tau
    Dhalf = np.full((H, W), np.nan, dtype=np.float32)
    hit = np.zeros((H, W), dtype=bool)
    for d in range(D):
        w_d = view[d]
        a_d = -np.expm1(-tau * w_d)
        T = np.exp(-tau * S)
        wgt = a_d * T
        A1 += wgt
        A2 += w_d * wgt
        S += w_d
        new = (~hit) & (S >= half)
        if new.any():
            Dhalf[new] = float(d)
            hit |= new
        if (d & 15) == 15 and float((tau * S).min()) > 6.0:
            # every ray saturated: remaining slabs add < 0.25% transmittance
            S += view[d + 1:].sum(axis=0, dtype=np.float32)
            break
    del view

    A_total = -np.expm1(-tau * S)                        # 1 - exp(-tau * S)
    base = np.asarray(color_rgb, dtype=np.float32)
    tint = base + (1.0 - base) * params.tint_mix
    rgb = (tint[None, None, :] * A1[..., None]
           + (base - tint)[None, None, :] * A2[..., None])
    rgb /= np.clip(A_total, 1e-3, 1.0)[..., None]

    # half-opacity depth map -> Lambert shading
    hit_mask = A_total >= 0.35
    filled = Dhalf.copy()
    if np.isnan(filled).any():
        med = np.nanmedian(filled)
        filled[np.isnan(filled)] = med if np.isfinite(med) else D / 2
    smooth = ndimage.gaussian_filter(filled, sigma=3.0)
    gy, gx = np.gradient(smooth)
    # surface normal in screen space (col, row, depth-away)
    n = np.stack([-gx, -gy, np.ones_like(gx)], axis=-1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True) + 1e-9
    light = np.array([-0.35, -0.60, 0.72])
    light /= np.linalg.norm(light)
    lam = np.clip((n * light).sum(-1), 0.0, 1.0)
    shade = 0.70 + 0.30 * lam
    shade = np.where(hit_mask, shade, 1.0)
    rgb *= shade[..., None]

    sil = _silhouette_mask(geo, H, W)
    out = np.zeros((H, W, 4), dtype=np.float32)
    out[..., :3] = np.clip(rgb, 0.0, 1.0)
    out[..., 3] = np.clip(A_total, 0.0, 1.0) * sil
    return out, {"p98": ref, "gamma": params.gamma, "tau": tau}


def _draw_cube_furniture(ax, geo, W, H):
    """Glass face tint + 12 edges (hidden ones faint). Drawn over the image."""
    from matplotlib.patches import Polygon

    for face in _visible_faces(geo):
        cols, rows, _ = world_to_screen(np.array(face), geo)
        ax.add_patch(Polygon(np.column_stack([cols, rows]), closed=True,
                             facecolor=(1, 1, 1, 0.10), edgecolor="none", zorder=2))
    for a, b, hidden in _cube_edges(geo):
        cols, rows, _ = world_to_screen(np.array([a, b]), geo)
        ax.plot(cols, rows, color=EDGE, lw=0.9 if not hidden else 0.7,
                alpha=0.85 if not hidden else 0.18, solid_capstyle="round",
                solid_joinstyle="round", zorder=4)
    ax.set_xlim(0, W)
    ax.set_ylim(H, 0)
    ax.axis("off")


def _new_canvas(W, H, dpi=200):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    fig = Figure(figsize=(W / dpi, H / dpi), dpi=dpi)
    FigureCanvasAgg(fig)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_facecolor(BG)
    fig.patch.set_facecolor(BG)
    return fig, ax


def _finish(fig, out_png: Path):
    from PIL import Image

    fig.savefig(out_png, dpi=fig.dpi, facecolor=fig.get_facecolor())
    # crop to content bbox + margin
    img = Image.open(out_png).convert("RGB")
    arr = np.asarray(img).astype(np.int16)
    bg = np.array([int(c * 255) for c in BG], dtype=np.int16)
    nonbg = np.abs(arr - bg).max(axis=2) > 10
    ys, xs = np.where(nonbg)
    if xs.size > 100:
        m = 10
        img.crop((max(0, xs.min() - m), max(0, ys.min() - m),
                  min(img.width, xs.max() + m), min(img.height, ys.max() + m))).save(out_png)


def render_ion_cube(vol: np.ndarray, out_png: Path, color, label: str = "",
                    params: CubeRenderParams | None = None) -> dict:
    """Render one ion volume (nz, ny, nx; cycle 0 = surface) to a cube PNG."""
    import matplotlib.colors as mc

    params = params or CubeRenderParams()
    vol = np.asarray(vol)
    color_rgb = mc.to_rgb(color)
    geo = _grid_geometry(vol.shape, sigma=params.supersample,
                         azimuth=params.azimuth, elevation=params.elevation)
    D, H, W = geo["shape"]
    occupancy = float((vol > 0).mean())
    total = int(vol.sum())
    mode = "volume" if occupancy >= SPARSE_OCCUPANCY else "points"

    fig, ax = _new_canvas(W, H)
    info = {"mode": mode, "occupancy": occupancy, "total_counts": total,
            "png": str(out_png), "label": label,
            "params": {k: getattr(params, k) for k in PARAM_RANGES}}
    if mode == "volume":
        rgba, meta = _render_volume(vol, color_rgb, geo, params)
        ax.imshow(rgba, interpolation="nearest", zorder=3)
        info.update(meta)
    elif total:
        zs = geo["zs"]
        nz = vol.shape[0]
        cc, yy, xx = np.nonzero(vol)
        wz = (nz - 1 - cc) * zs
        pts = np.column_stack([xx, yy, wz]).astype(float)
        cols, rows, dep = world_to_screen(pts, geo)
        order = np.argsort(dep)          # far first (painter)
        dmin, dmax = float(dep.min()), float(dep.max())
        span = max(dmax - dmin, 1e-6)
        near = 1.0 - (dep[order] - dmin) / span    # 1 = nearest
        base = np.asarray(color_rgb, dtype=float)
        rgba = np.zeros((len(order), 4))
        rgba[:, :3] = base * (0.72 + 0.28 * near[:, None])
        rgba[:, 3] = np.clip((0.30 + 0.40 * near) * params.sparse_alpha, 0.0, 1.0)
        s = params.sparse_point_size    # marker area pt^2 (~2.1 px at dpi 200)
        ax.scatter(cols[order], rows[order], s=s, c=rgba, marker="s",
                   linewidths=0, zorder=3)
    _draw_cube_furniture(ax, geo, W, H)
    _finish(fig, out_png)
    return info


def make_axis_icon(out_png: Path, size=(360, 220)) -> None:
    """Axis trihedron consistent with the cube projection: X left, Y right, Z up."""
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    c, f, r, u = _basis()
    L = 62.0
    origin = np.array([150.0, 118.0])
    axes = [("X (px)", np.array([1.0, 0, 0])), ("Y (px)", np.array([0.0, 1.0, 0])),
            ("Z (cycle)", np.array([0.0, 0, 1.0]))]
    W, H = size
    fig = Figure(figsize=(W / 100, H / 100), dpi=100)
    FigureCanvasAgg(fig)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, W)
    ax.set_ylim(H, 0)
    ax.axis("off")
    fig.patch.set_alpha(0.0)
    for name, vec in axes:
        d = np.array([r @ vec, -(u @ vec)]) * L
        tip = origin + d
        ax.annotate("", xy=tip, xytext=origin,
                    arrowprops=dict(arrowstyle="-|>", lw=2.6, color="0.15",
                                    mutation_scale=18))
        off = np.array([r @ vec, -(u @ vec)]) * 34.0
        ax.text(*(origin + d + off), name, ha="center", va="center",
                fontsize=17, color="0.10", weight="bold")
    fig.savefig(out_png, dpi=100, transparent=True)
    from PIL import Image
    img = Image.open(out_png)
    bbox = img.getbbox()
    if bbox:
        img.crop(bbox).save(out_png)
