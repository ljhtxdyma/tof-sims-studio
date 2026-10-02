import importlib
import sys

import numpy as np
import pytest


def _load_figures_module(remove_cache: bool = False):
    module_name = "tof_sims_studio.pipeline.figures"
    if remove_cache:
        sys.modules.pop(module_name, None)
        sys.modules.pop("matplotlib.pyplot", None)
    module = importlib.import_module(module_name)
    return module


def _observe_saved_axes(monkeypatch):
    from matplotlib.figure import Figure

    captured = []
    original_savefig = Figure.savefig

    def observe(figure, *args, **kwargs):
        captured.extend({
            "xlabel": ax.get_xlabel(), "ylabel": ax.get_ylabel(),
            "title": ax.get_title(), "yscale": ax.get_yscale(),
            "images": len(ax.get_images()),
            "xgrid": any(line.get_visible() for line in ax.get_xgridlines()),
            "ygrid": any(line.get_visible() for line in ax.get_ygridlines()),
        } for ax in figure.axes)
        return original_savefig(figure, *args, **kwargs)

    monkeypatch.setattr(Figure, "savefig", observe)
    return captured


def test_write_image_figure(tmp_path):
    figures = _load_figures_module()
    out = tmp_path / "nested" / "figures" / "subdir" / "tic.png"
    returned = figures.write_image_figure(np.arange(16).reshape(4, 4), out, title="TIC")

    assert returned == out
    assert out.exists()
    assert out.stat().st_size > 0
    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert returned.parent.exists()


def test_write_spectrum_figure(tmp_path):
    figures = _load_figures_module()
    out = tmp_path / "spectrum.png"
    mass_axis = np.linspace(1, 10, 10, endpoint=True)
    intensity = np.arange(10)
    returned = figures.write_spectrum_figure(
        mass_axis, intensity, out, title="Total Spectrum"
    )

    assert returned == out
    assert out.exists()
    assert out.stat().st_size > 0
    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_write_line_figure(tmp_path):
    figures = _load_figures_module()
    out = tmp_path / "depth" / "tic_by_cycle.png"
    returned = figures.write_line_figure(
        np.arange(3),
        np.array([1, 4, 2]),
        out,
        title="Depth TIC",
        xlabel="Cycle",
        ylabel="Total ion count",
    )

    assert returned == out
    assert out.exists()
    assert out.stat().st_size > 0
    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_volume_montage_labels_each_spatial_and_depth_axis(tmp_path, monkeypatch):
    figures = _load_figures_module()
    captured = _observe_saved_axes(monkeypatch)
    figures.write_volume_figure(
        np.arange(60).reshape(3, 4, 5), tmp_path / "volume.png", title="Volume",
    )
    maps = [axis for axis in captured if axis["images"]]
    assert [axis["xlabel"] for axis in maps] == ["x pixel", "x pixel", "y pixel", "x pixel"]
    assert [axis["ylabel"] for axis in maps] == [
        "y pixel", "sampled cycle index", "sampled cycle index", "y pixel",
    ]


def test_write_line_figure_supports_log_y_axis(tmp_path, monkeypatch):
    figures = _load_figures_module()
    captured = _observe_saved_axes(monkeypatch)

    out = tmp_path / "depth" / "log_tic_by_cycle.png"
    returned = figures.write_line_figure(
        np.arange(3),
        np.array([1, 4, 2]),
        out,
        title="Depth TIC",
        xlabel="Cycle",
        ylabel="Total ion count",
        yscale="log",
    )

    assert returned == out
    assert captured[0]["yscale"] == "log"
    assert out.exists()


def test_write_spectrum_figure_closes_and_writes_labels_grid(tmp_path, monkeypatch):
    import matplotlib.pyplot as plt

    figures = _load_figures_module()
    before = set(plt.get_fignums())

    captured = _observe_saved_axes(monkeypatch)
    out = tmp_path / "nested" / "spectrum" / "mass" / "spectrum.png"
    mass_axis = np.linspace(1, 10, 10, endpoint=True)
    intensity = np.arange(10)
    returned = figures.write_spectrum_figure(
        mass_axis, intensity, out, title="Total Spectrum"
    )

    assert returned == out
    assert len(captured) >= 1
    assert captured[0]["xlabel"] == "m/z (amu)"
    assert captured[0]["ylabel"] == "Intensity"
    assert captured[0]["title"] == "Total Spectrum"
    assert captured[0]["xgrid"] and captured[0]["ygrid"]

    assert out.exists()
    assert out.stat().st_size > 0
    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert out.parent.exists()

    after = set(plt.get_fignums())
    assert len(after - before) == 0


def test_write_image_figure_closes_on_save_error(tmp_path, monkeypatch):
    import matplotlib.figure
    import matplotlib.pyplot as plt

    figures = _load_figures_module(remove_cache=True)
    before = set(plt.get_fignums())

    monkeypatch.setattr(matplotlib.figure.Figure, "savefig", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("boom")))

    with pytest.raises(RuntimeError, match="boom"):
        figures.write_image_figure(
            np.arange(16).reshape(4, 4), tmp_path / "broken.png", title="Broken"
        )

    after = set(plt.get_fignums())
    assert len(after - before) == 0


def test_write_spectrum_figure_closes_on_save_error(tmp_path, monkeypatch):
    import matplotlib.figure
    import matplotlib.pyplot as plt

    figures = _load_figures_module(remove_cache=True)
    before = set(plt.get_fignums())

    monkeypatch.setattr(matplotlib.figure.Figure, "savefig", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("boom")))

    with pytest.raises(RuntimeError, match="boom"):
        figures.write_spectrum_figure(
            np.linspace(1, 10, 10), np.arange(10), tmp_path / "broken_spectrum.png", title="Broken Spectrum"
        )

    after = set(plt.get_fignums())
    assert len(after - before) == 0


def test_write_line_figure_closes_on_save_error(tmp_path, monkeypatch):
    import matplotlib.figure
    import matplotlib.pyplot as plt

    figures = _load_figures_module(remove_cache=True)
    before = set(plt.get_fignums())

    monkeypatch.setattr(matplotlib.figure.Figure, "savefig", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("boom")))

    with pytest.raises(RuntimeError, match="boom"):
        figures.write_line_figure(
            np.arange(3),
            np.array([1, 4, 2]),
            tmp_path / "broken_depth.png",
            title="Broken Depth",
            xlabel="Cycle",
            ylabel="Intensity",
        )

    after = set(plt.get_fignums())
    assert len(after - before) == 0


def test_write_image_figure_closes_figure_and_writes_labels_and_colorbar(tmp_path, monkeypatch):
    import matplotlib.pyplot as plt

    figures = _load_figures_module()
    before = set(plt.get_fignums())

    captured = _observe_saved_axes(monkeypatch)
    out = tmp_path / "tic_nested" / "a" / "b" / "tic.png"
    returned = figures.write_image_figure(np.arange(16).reshape(4, 4), out, title="TIC")

    assert returned == out
    assert len(captured) >= 2
    image_axes = [ax for ax in captured if ax["images"]]
    assert len(image_axes) == 1
    image_ax = image_axes[0]
    assert image_ax["xlabel"] == "x pixel"
    assert image_ax["ylabel"] == "y pixel"
    assert image_ax["title"] == "TIC"

    after = set(plt.get_fignums())
    assert len(after - before) == 0


@pytest.mark.usefixtures("tmp_path")
def test_write_image_figure_does_not_import_pyplot_or_switch_backend(monkeypatch, tmp_path):
    import matplotlib

    backend = matplotlib.get_backend()
    module_name = "tof_sims_studio.pipeline.figures"
    monkeypatch.delenv("MPLBACKEND", raising=False)
    monkeypatch.delitem(sys.modules, "matplotlib.pyplot", raising=False)
    monkeypatch.delitem(sys.modules, module_name, raising=False)

    figures = importlib.import_module(module_name)
    assert "matplotlib.pyplot" not in sys.modules

    out = tmp_path / "lazy" / "tic.png"
    returned = figures.write_image_figure(np.arange(16).reshape(4, 4), out, title="Lazy TIC")
    assert returned == out
    assert out.exists()
    assert out.stat().st_size > 0

    assert matplotlib.get_backend() == backend
    assert "matplotlib.pyplot" not in sys.modules
