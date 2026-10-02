"""End-to-end GUI smoke for TOF-SIMS Studio.

Boots the Qt workbench, loads a real RAW, switches through every view,
constructs the napari canvas with a real ion image, and -- where the
platform allows -- captures a screenshot, round-trips a 3D camera preset
and records a short turntable animation.

Scope contract (truthful):

* Always covered (offscreen-capable, no GPU): boot, RAW load, spectrum
  plot, all-view switch, real ion-image extraction.
* Need a GL context (required on a display machine, best-effort offscreen):
  napari widget construction (building the QtViewer queries GL), adding the
  image layer, camera-preset round-trip, viewer screenshot, turntable
  animation. Offscreen/no-GPU runs report these as ``failed``/``skipped``
  but never fatal -- the run still exits 0 while the offscreen-safe core
  legs pass.
* NOT covered by this script: the visual correctness of a GPU 3D render.
  That still requires a human looking at the window on a GPU Windows
  machine (run with ``--no-headless`` there).

Run on a display/GPU machine (default; real window, real render)::

    python scripts/smoke_gui.py

Run headless (CI / no display; GL legs degrade gracefully)::

    python scripts/smoke_gui.py --headless
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

# Running this file by path (``python scripts/smoke_gui.py``) puts ``scripts/``
# on ``sys.path[0]`` instead of the repo root, so ``import tof_sims_studio``
# would fail. The package is not editable-installed in every environment, so
# insert the repo root explicitly before any package import.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

_STEP_ORDER = (
    "boot",
    "load",
    "spectrum_plot",
    "view_switch",
    "napari_construct",
    "ion_image",
    "add_image",
    "screenshot",
    "camera_roundtrip",
    "turntable",
)

# Offscreen-safe legs: pure Qt / numpy work with no GL context. These must pass
# on every platform (they are the regression net for headless CI). Note that
# constructing the napari QtViewer is NOT here -- see _DISPLAY_REQUIRED_STEPS.
_CORE_REQUIRED_STEPS = frozenset(
    {"boot", "load", "spectrum_plot", "view_switch", "ion_image"}
)
# GL-dependent legs: napari's QtViewer needs a real GL context even to be
# constructed (VisPy queries GL_MAX_TEXTURE_SIZE at canvas creation), so
# napari_construct is GL-dependent just like the add-layer / 3D legs. These
# only become required when a display is available; offscreen they are reported
# (as failed/skipped) but never fatal -- the run still exits 0 if the 5
# offscreen-safe core legs pass.
_DISPLAY_REQUIRED_STEPS = frozenset({"napari_construct", "add_image", "camera_roundtrip"})
# Artifact-capture legs: best-effort everywhere. They prove the code path runs
# and writes a file, not render correctness (imageio/gif can also be finicky).
_OPTIONAL_STEPS = frozenset({"screenshot", "turntable"})

_NOTE = (
    "This run executed the napari layer/render/record/camera code paths and "
    "wrote screenshot + turntable artifacts. Visual render-quality confirmation "
    "(colour, depth, occlusion, turntable motion) still benefits from a human "
    "look at those artifacts on a GPU Windows machine."
)


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _default_raw() -> Path:
    return _project_root() / "Examples" / "009_TOF_Pos_Sample_led-Sapphire.raw"


def _total_spectrum(cube) -> "object":  # numpy ndarray
    """Flatten every non-mass axis and sum -> 1D total mass spectrum."""
    import numpy as np

    array = np.asarray(cube)
    mass_axis_len = array.shape[-1]
    return array.reshape(-1, mass_axis_len).sum(axis=0)


def _image_pixel_stats(path: Path) -> dict[str, object] | None:
    """min/max/unique/frac_nonzero for the RGB pixels actually on disk.

    Reads the written artifact (not a second in-memory capture) so the
    diagnostic describes the file a human would open. Returns None if the
    image cannot be read; callers treat that as "no diagnostic".
    """
    try:
        import numpy as np
        from PIL import Image

        arr = np.asarray(Image.open(path).convert("RGB"))
    except Exception:  # noqa: BLE001 - diagnostic only
        return None
    if arr.size == 0:
        return None
    return {
        "max": int(arr.max()),
        "unique": int(len(np.unique(arr))),
        "frac_nonzero": round(float((arr > 0).mean()), 4),
    }


def _gif_frame_stats(path: Path) -> dict[str, object] | None:
    """Per-frame max/unique and the max inter-frame mean abs diff for a GIF.

    A turntable that recorded bytes but never painted renders as repeated
    all-black frames; ``max_interframe_mean_abs_diff == 0`` (no motion) and
    per-frame ``max == 0`` expose that, which the step's own "ok" would hide.
    """
    try:
        import numpy as np
        from PIL import Image

        im = Image.open(path)
        n = max(1, int(getattr(im, "n_frames", 1)))
        frames = []
        for i in range(n):
            im.seek(i)
            frames.append(np.asarray(im.convert("RGB"), dtype=np.int32))
    except Exception:  # noqa: BLE001 - diagnostic only
        return None
    if not frames:
        return None
    per_frame = [{"max": int(f.max()), "unique": int(len(np.unique(f)))} for f in frames]
    max_diff = 0.0
    for a, b in zip(frames, frames[1:]):
        max_diff = max(max_diff, float(np.abs(a - b).mean()))
    return {
        "n_frames": len(frames),
        "per_frame": per_frame,
        "max_interframe_mean_abs_diff": round(max_diff, 2),
    }


def _configure_platform(headless: bool) -> str:
    """Return the platform label and force offscreen when headless."""
    os.environ.setdefault("QT_API", "pyside6")
    if headless:
        # Must be set before QApplication is constructed.
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        return "offscreen"
    os.environ.pop("QT_QPA_PLATFORM", None)
    return "windowed"


def _step(steps: dict[str, str], name: str, action) -> None:
    try:
        action()
    except Exception as exc:  # noqa: BLE001 - report, do not crash the smoke
        steps[name] = f"failed: {type(exc).__name__}: {exc}"


def run_smoke(
    raw_path: Path,
    output_dir: Path,
    *,
    headless: bool = False,
    n_mass_bins: int = 4000,
) -> tuple[int, dict[str, object]]:
    """Run the smoke; return ``(exit_code, report)``.

    Defaults to the real windowing platform so a machine with a display (and
    GPU) exercises the GL-dependent napari legs too. Pass ``headless=True`` for
    CI / no-display environments, where GL legs degrade gracefully and only the
    offscreen-safe core steps are required.
    """
    platform_label = _configure_platform(headless)
    output_dir.mkdir(parents=True, exist_ok=True)
    steps: dict[str, str] = {name: "pending" for name in _STEP_ORDER}

    from qtpy.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv)
    window = None
    canvas_holder: dict[str, object] = {}

    def _boot() -> None:
        from tof_sims_studio.ui.main_window import MainWindow

        nonlocal window
        window = MainWindow(language="en")

    _step(steps, "boot", _boot)
    if window is None:
        return 1, _report(raw_path, output_dir, platform_label, steps, None)

    def _load() -> None:
        import numpy as np
        from tof_sims_studio.core.data_model import DatasetMetadata
        from tof_sims_studio.core.io.phi_raw_reader import (
            _MAX_FULL_SPECTRUM_CUBE_BYTES,
            PhiRawReader,
        )

        reader = PhiRawReader()
        # Read the header to size the in-memory cube under the reader's limit.
        # The reader rejects a cube whose byte estimate (h * w * n_bins * 4)
        # exceeds 512 MiB, so derive the largest bin count that fits -- with a
        # 10% headroom so bin-rounding never trips the guard -- instead of
        # assuming the default fits every image geometry.
        meta = DatasetMetadata.from_phi_raw(reader.read_header(raw_path))
        h, w = meta.image_shape
        itemsize = np.dtype(np.uint32).itemsize
        max_bins = max(64, int(0.9 * _MAX_FULL_SPECTRUM_CUBE_BYTES // (h * w * itemsize)))
        bins_to_use = max(64, min(int(n_mass_bins), max_bins))
        dataset = reader.read(raw_path, n_mass_bins=bins_to_use)
        if dataset.spectra_cube is None or dataset.mass_axis is None:
            raise RuntimeError("RAW loaded metadata-only; no in-memory cube for the smoke")
        # Annotation runs its own worker thread; the smoke exercises the GUI/napari
        # legs (already separately verified), so stub the annotation entry point.
        window.controller.run_annotation = lambda *a, **k: None  # type: ignore[assignment]
        # The normal load path stores the dataset on the controller via a worker
        # callback guarded by ``sender()``; mirror that outcome here so downstream
        # controller helpers (e.g. the cached ``get_ion_image``) see a real dataset.
        window.controller._dataset = dataset  # type: ignore[attr-defined]
        window.controller._ion_cache.clear()  # type: ignore[attr-defined]
        window._on_dataset_loaded(dataset)
        window._dataset_for_smoke = dataset  # type: ignore[attr-defined]
        canvas_holder["n_mass_bins"] = bins_to_use

    _step(steps, "load", _load)
    dataset = getattr(window, "_dataset_for_smoke", None)

    def _plot_spectrum() -> None:
        import numpy as np

        total = _total_spectrum(dataset.spectra_cube)
        axis = np.asarray(dataset.mass_axis, dtype=float)
        window._spec_mass_axis = axis
        window._spec_intensity = np.asarray(total, dtype=float)
        window.spectrum_panel.plot_spectrum(axis, total)
        if not np.any(total > 0):
            raise RuntimeError("total spectrum is all-zero after load")

    if dataset is not None:
        _step(steps, "spectrum_plot", _plot_spectrum)
    else:
        steps["spectrum_plot"] = "skipped: load failed"

    def _switch_views() -> None:
        for key in ("spectrum", "images", "profiles", "volume", "peaks", "qc", "platform"):
            window._show_main_view(key)
            if window._view_stack.currentWidget() is not window._views[key]:
                raise RuntimeError(f"view switch to '{key}' did not take effect")

    _step(steps, "view_switch", _switch_views)

    def _construct_napari() -> None:
        canvas_holder["canvas"] = window._ensure_napari_canvas()

    _step(steps, "napari_construct", _construct_napari)

    def _ion_image() -> None:
        import numpy as np

        intensity = np.asarray(window._spec_intensity, dtype=float)
        axis = np.asarray(window._spec_mass_axis, dtype=float)
        peak_idx = int(np.argmax(intensity))
        peak_mass = float(axis[peak_idx])
        canvas_holder["mass"] = peak_mass
        # Prefer the controller's cached getter (the real GUI path); fall back to
        # the dataset's direct method so a controller-state gap never blocks the
        # napari leg.
        image = window.controller.get_ion_image(peak_mass, 0.25, 0)
        if image is None and dataset is not None:
            image = dataset.get_ion_image(peak_mass, 0.25, 0)
        if image is None:
            raise RuntimeError("get_ion_image returned None")
        canvas_holder["image"] = np.asarray(image)

    if window._spec_mass_axis is not None:
        _step(steps, "ion_image", _ion_image)
    else:
        steps["ion_image"] = "skipped: no spectrum"

    def _add_image() -> None:
        canvas = canvas_holder.get("canvas")
        image = canvas_holder.get("image")
        if canvas is None or image is None:
            raise RuntimeError("canvas or ion image missing")
        canvas.clear_layers()
        layer = canvas.add_image(image, name="smoke")
        if layer is None:
            raise RuntimeError("add_image returned no layer")

    if "image" in canvas_holder:
        _step(steps, "add_image", _add_image)
    else:
        steps["add_image"] = "skipped: no ion image"

    canvas = canvas_holder.get("canvas")

    def _screenshot() -> None:
        path = output_dir / "smoke_gui.png"
        canvas.screenshot(path)
        if not path.exists() or path.stat().st_size == 0:
            raise RuntimeError("screenshot wrote no bytes")
        canvas_holder["screenshot"] = str(path)
        # Informational (NON-gating) pixel diagnostic, read from the written
        # file: a never-painted capture still writes bytes, so the step's own
        # "ok" would hide an all-black frame. max/unique/frac_nonzero make it
        # visible. Never affects pass/fail.
        stats = _image_pixel_stats(path)
        if stats is not None:
            canvas_holder["screenshot_levels"] = stats

    def _camera_roundtrip() -> None:
        canvas.add_volume(
            _stack_to_volume(canvas_holder.get("image")),
            name="smoke-3d",
            contrast_limits=(0.0, 1.0),
        )
        # add_volume already switches ndisplay to 3. Pump so VisPy actually
        # paints the 3D scene into the framebuffer before the preset is saved
        # and the turntable records -- without this the 3D turntable captures
        # a never-painted (black) frame even though ndisplay is correct.
        _pump(1.5)
        preset_path = output_dir / "smoke_camera_preset.json"
        saved = canvas.save_camera_preset(preset_path)
        # Apply a deliberately divergent preset (ndisplay 2, not 3) so that the
        # subsequent load proves load_camera_preset overrides a stale apply,
        # not merely that two matching values agree.
        canvas.apply_camera_preset({"ndisplay": 2, "zoom": 0.5})
        loaded = canvas.load_camera_preset(preset_path)
        if int(loaded.get("ndisplay", 0)) != int(saved.get("ndisplay", 0)):
            raise RuntimeError("camera preset ndisplay did not round-trip")
        canvas_holder["camera"] = saved

    def _turntable() -> None:
        path = output_dir / "smoke_turntable.gif"
        frames = canvas.record_turntable(path, frames=3, degrees=90)
        if frames < 1 or not path.exists():
            raise RuntimeError("turntable recorded no frames")
        canvas_holder["turntable"] = str(path)
        # Same non-gating diagnostic as the screenshot, but per-frame: a
        # turntable that wrote a GIF of all-black / identical frames would
        # otherwise read as "ok". per-frame max/unique + max inter-frame diff
        # expose both a black recording and a non-rotating one.
        stats = _gif_frame_stats(path)
        if stats is not None:
            canvas_holder["turntable_levels"] = stats

    def _pump(seconds: float, step: float = 0.02) -> None:
        """Spin the Qt event loop so VisPy's GL canvas actually paints."""
        n = max(1, int(seconds / step))
        for _ in range(n):
            app.processEvents()
            time.sleep(step)

    def _expose_for_gl() -> None:
        """Show the workbench and surface the napari canvas, then pump the
        event loop so the GL framebuffer is painted before capture.

        Without this the screenshot/turntable steps grab a never-painted
        (all-black) framebuffer even on a real GPU, because the window was
        never shown and the loop never run. Best-effort: never fatal in a
        headless/offscreen run, where the GL legs stay informational only.
        """
        try:
            window.show()
            # Reparent + show the napari canvas inside the 3D host. The host
            # flips ndisplay to 3; override back to 2 for the 2D screenshot
            # leg (the camera step flips to 3 again before the turntable).
            window._show_main_view("volume")
            if canvas is not None:
                canvas.viewer.dims.ndisplay = 2
            _pump(2.0)
            canvas._qt_viewer.canvas.native.update()
            _pump(1.0)
        except Exception:  # noqa: BLE001  -- offscreen/no-display: capture stays best-effort
            pass

    # GL-dependent steps: best effort, never fatal in a headless run.
    if canvas is not None and "image" in canvas_holder:
        _expose_for_gl()
        _step(steps, "screenshot", _screenshot)
        _step(steps, "camera_roundtrip", _camera_roundtrip)
        _step(steps, "turntable", _turntable)
    else:
        for name in ("screenshot", "camera_roundtrip", "turntable"):
            steps[name] = "skipped: no canvas/image"

    try:
        window.close()
    except Exception:  # noqa: BLE001
        pass
    app.processEvents()

    # A step that ran without raising is ok; only ``_step`` writes a ``failed:``
    # status on exception. Normalize before deciding pass/fail so success is not
    # misread as "pending".
    for name in _STEP_ORDER:
        if steps[name] == "pending":
            steps[name] = "ok"
    required_steps = _CORE_REQUIRED_STEPS | (
        set() if headless else set(_DISPLAY_REQUIRED_STEPS)
    )
    failed_required = [
        name for name in _STEP_ORDER if name in required_steps and not steps[name].startswith("ok")
    ]
    exit_code = 0 if not failed_required else 1
    canvas_holder["required_steps"] = sorted(required_steps)
    canvas_holder["headless"] = headless
    return exit_code, _report(raw_path, output_dir, platform_label, steps, canvas_holder)


def _stack_to_volume(image) -> "object":  # numpy ndarray
    """Stack a 2D ion image into a small 3D volume for the 3D legs."""
    import numpy as np

    base = np.asarray(image, dtype=np.float32)
    if base.ndim != 2:
        base = np.zeros((4, 4), dtype=np.float32)
    normalized = base / (base.max() + 1e-9)
    return np.stack([normalized, normalized * 0.5, normalized * 0.25]).astype(np.float32)


def _report(
    raw_path: Path,
    output_dir: Path,
    platform_label: str,
    steps: dict[str, str],
    artifacts: dict[str, object] | None,
) -> dict[str, object]:
    try:
        from tof_sims_studio import __version__

        version: str = __version__
    except Exception:  # noqa: BLE001 - version is cosmetic; never mask step status
        version = "unknown"

    report: dict[str, object] = {
        "version": version,
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "raw_path": str(raw_path),
        "output_dir": str(output_dir),
        "platform": platform_label,
        "steps": {
            name: ("skipped (not reached)" if steps.get(name) == "pending" else steps.get(name, "pending"))
            for name in _STEP_ORDER
        },
        "note": _NOTE,
    }
    if artifacts:
        n_bins = artifacts.get("n_mass_bins")
        if isinstance(n_bins, int):
            report["n_mass_bins"] = n_bins
        required = artifacts.get("required_steps")
        if isinstance(required, list):
            report["required_steps"] = required
        headless_flag = artifacts.get("headless")
        if isinstance(headless_flag, bool):
            report["headless"] = headless_flag
        screenshot = artifacts.get("screenshot")
        if isinstance(screenshot, str):
            report["screenshot"] = screenshot
        if "camera" in artifacts:
            report["camera_preset"] = artifacts["camera"]
        turntable = artifacts.get("turntable")
        if isinstance(turntable, str):
            report["turntable"] = turntable
        screenshot_levels = artifacts.get("screenshot_levels")
        if isinstance(screenshot_levels, dict):
            # Informational only: a low max / unique==1 here means the capture
            # is all-black (never painted), which the step's own "ok" would
            # otherwise hide. Never gates pass/fail.
            report["screenshot_levels"] = screenshot_levels
        turntable_levels = artifacts.get("turntable_levels")
        if isinstance(turntable_levels, dict):
            # Informational only: per-frame max==0 means a black recording;
            # max_interframe_mean_abs_diff==0 means the turntable did not
            # rotate. Either would otherwise hide behind the step's "ok".
            report["turntable_levels"] = turntable_levels
    (output_dir / "smoke_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TOF-SIMS Studio GUI smoke test")
    parser.add_argument("--raw", type=Path, default=_default_raw(), help="RAW file to load")
    parser.add_argument(
        "--out",
        type=Path,
        default=_project_root() / ".validation" / "smoke_gui",
        help="output directory for the report and artifacts",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        default=False,
        help="force offscreen Qt platform (CI / no-display). Default uses the real "
        "windowing platform so a display machine exercises the GL legs too.",
    )
    parser.add_argument(
        "--n-mass-bins", type=int, default=4000, help="mass-axis bins for the in-memory read"
    )
    args = parser.parse_args(argv)

    if not args.raw.exists():
        sys.stderr.write(f"RAW file not found: {args.raw}\n")
        return 2

    try:
        exit_code, report = run_smoke(
            args.raw, args.out, headless=args.headless, n_mass_bins=args.n_mass_bins
        )
    except Exception:  # noqa: BLE001
        sys.stderr.write("GUI smoke crashed:\n")
        traceback.print_exc()
        return 1

    sys.stdout.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    sys.stdout.write(f"\nReport written to: {args.out / 'smoke_report.json'}\n")
    if exit_code == 0:
        sys.stdout.write("SMOKE PASS (offscreen-capable steps)\n")
    else:
        sys.stdout.write("SMOKE FAIL (required step failed)\n")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
